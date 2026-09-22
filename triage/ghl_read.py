"""
GoHighLevel API v2 — READ ONLY.

This is deliberately a separate client from `sms/ghl.py`, for two reasons:

1. `sms/ghl.py` needs Python 3.10+ and httpx. This one is stdlib and 3.9, so
   triage runs on the same bare Python the comping CLI does.
2. **It has no send method, and it must never get one.** Triage reads the inbox
   and builds a call list; nothing here puts a message on the wire. Anything
   that sends belongs behind `guardrails.can_send()` in `sms/`, which is the
   single chokepoint by design. Adding a write path here would route around it.

Requires a Private Integration Token with, at minimum:
    conversations.readonly, conversations/message.readonly, contacts.readonly
"""

from __future__ import annotations

import json
import os
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, Iterator, List, Optional

BASE = "https://services.leadconnectorhq.com"
API_VERSION = "2021-07-28"


class GHLError(RuntimeError):
    pass


class GHLAuthError(GHLError):
    pass


def load_env(path: str = ".env") -> Dict[str, str]:
    """
    Minimal .env reader. Real environment variables win, so you can override
    without editing the file.
    """
    out: Dict[str, str] = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                v = v.split("#")[0].strip().strip('"').strip("'")
                out[k.strip()] = v
    for k in ("GHL_PIT", "GHL_LOCATION_ID"):
        if os.environ.get(k):
            out[k] = os.environ[k]
    return out


class GHLReader:
    def __init__(
        self,
        pit: Optional[str] = None,
        location_id: Optional[str] = None,
        env_path: str = ".env",
        timeout: float = 30.0,
    ):
        env = load_env(env_path)
        self.pit = pit or env.get("GHL_PIT", "")
        self.location_id = location_id or env.get("GHL_LOCATION_ID", "")
        self.timeout = timeout
        if not self.pit or self.pit.startswith("pit-xxx"):
            raise GHLAuthError(
                "No GoHighLevel token. Copy .env.example to .env and set GHL_PIT to a "
                "Private Integration Token with the conversations.readonly, "
                "conversations/message.readonly and contacts.readonly scopes."
            )
        if not self.location_id:
            raise GHLAuthError("No GHL_LOCATION_ID in .env.")

    # ---- transport

    def _get(self, path: str, params: Optional[Dict[str, Any]] = None, retries: int = 2) -> Dict[str, Any]:
        url = BASE + path
        if params:
            url += "?" + urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
        req = urllib.request.Request(
            url,
            headers={
                "Authorization": "Bearer {}".format(self.pit),
                "Version": API_VERSION,
                "Accept": "application/json",
                # Without an explicit User-Agent, urllib sends "Python-urllib/x.y",
                # a known bot signature Cloudflare (fronting leadconnectorhq.com)
                # blocks with a 403 before the request ever reaches GHL's own
                # auth check. That looked identical to a bad token/scope.
                "User-Agent": "delta-wholesaling-triage/1.0",
            },
        )
        ctx = ssl.create_default_context()
        last = None
        for attempt in range(retries + 1):
            try:
                with urllib.request.urlopen(req, timeout=self.timeout, context=ctx) as resp:
                    return json.loads(resp.read().decode("utf-8", "replace"))
            except urllib.error.HTTPError as e:
                body = ""
                try:
                    body = e.read().decode("utf-8", "replace")[:300]
                except Exception:
                    pass
                if e.code in (401, 403):
                    if "cloudflare" in body.lower() or "error 1010" in body.lower():
                        raise GHLAuthError(
                            "Blocked by Cloudflare before reaching GoHighLevel ({}), not "
                            "necessarily a bad token -- this is what a missing/blocked "
                            "User-Agent looks like. {}".format(e.code, body)
                        )
                    raise GHLAuthError(
                        "GoHighLevel rejected the token ({}). Check GHL_PIT is valid and has "
                        "the read scopes: conversations.readonly, "
                        "conversations/message.readonly, contacts.readonly. {}".format(e.code, body)
                    )
                if e.code == 429:
                    last = e
                    time.sleep(2.0 * (attempt + 1))
                    continue
                if e.code < 500:
                    raise GHLError("GET {} failed: {} {}".format(path, e.code, body))
                last = e
            except (urllib.error.URLError, OSError, ValueError) as e:
                last = e
            if attempt < retries:
                time.sleep(1.5 * (attempt + 1))
        raise GHLError("GET {} failed after {} attempts: {}".format(path, retries + 1, last))

    # ---- reads

    def conversations(
        self,
        limit: int = 100,
        max_total: int = 2000,
        status: Optional[str] = None,
        last_message_type: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """
        Conversations in the location matching the filters, paged.

        GHL's v3 /conversations/search does NOT support a numeric offset --
        passing one is silently ignored and the API returns the exact same
        first page every time, no matter what offset you send (confirmed
        live: total=1081 in a real location, offset=100 returned the same
        100 rows as offset=0). Real pagination is cursor-based per the docs:
        startAfterDate must be set to the `sort` value of the last
        conversation in the previous page.

        status: "unread" | "read" | "starred" | "all" (GHL's own inbox
        filter -- "unread" matches what the dashboard's unread badge counts).
        last_message_type: e.g. "TYPE_SMS" to filter by channel.
        """
        out: List[Dict[str, Any]] = []
        seen = set()
        start_after_date = None
        while len(out) < max_total:
            params: Dict[str, Any] = {"locationId": self.location_id, "limit": limit}
            if status:
                params["status"] = status
            if last_message_type:
                params["lastMessageType"] = last_message_type
            if start_after_date is not None:
                params["startAfterDate"] = start_after_date
            data = self._get("/conversations/search", params)
            page = data.get("conversations") or []
            if not page:
                break
            fresh = [c for c in page if c.get("id") not in seen]
            if not fresh:
                break
            for c in fresh:
                seen.add(c.get("id"))
            out.extend(fresh)
            if len(page) < limit:
                break
            last_sort = page[-1].get("sort")
            if not last_sort:
                break  # no cursor to advance with -- stop rather than loop forever
            start_after_date = last_sort[0]
        return out

    def messages(self, conversation_id: str, limit: int = 50) -> List[Dict[str, Any]]:
        """Oldest-first. GHL returns newest-first."""
        data = self._get("/conversations/{}/messages".format(conversation_id), {"limit": limit})
        msgs = data.get("messages")
        if isinstance(msgs, dict):
            msgs = msgs.get("messages") or []
        return list(reversed(msgs or []))

    def contact(self, contact_id: str) -> Dict[str, Any]:
        return self._get("/contacts/{}".format(contact_id)).get("contact", {}) or {}


# ---- shaping

def is_inbound(msg: Dict[str, Any]) -> bool:
    return (msg.get("direction") or "").lower() == "inbound"


def replied_conversations(convos: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Conversations where the seller actually said something.

    Uses the summary fields when present so we don't fetch every thread just to
    find out it was a one-way blast. Conversations with no direction recorded are
    kept and resolved later by reading the thread — better a wasted fetch than a
    dropped lead.

    Was checking a field named "inboundMessageCount" that does not exist in
    GHL's actual response (confirmed live) -- that branch was always dead
    code. Real field is "unreadCount".
    """
    out = []
    for c in convos:
        direction = (c.get("lastMessageDirection") or "").lower()
        unread_count = c.get("unreadCount")
        if direction == "inbound":
            out.append(c)
        elif isinstance(unread_count, int) and unread_count > 0:
            out.append(c)
        elif not direction and unread_count is None:
            out.append(c)  # unknown — check the thread rather than assume
    return out


def contact_address(contact: Dict[str, Any]) -> str:
    """The property address on file, as a one-line string."""
    parts = [
        (contact.get("address1") or "").strip(),
        (contact.get("city") or "").strip(),
        (contact.get("state") or "").strip(),
        str(contact.get("postalCode") or "").strip(),
    ]
    return ", ".join(p for p in parts if p)


def contact_name(contact: Dict[str, Any]) -> str:
    name = " ".join(
        p for p in ((contact.get("firstName") or "").strip(),
                    (contact.get("lastName") or "").strip()) if p
    )
    return name or (contact.get("name") or "").strip() or "(no name)"


def last_inbound_text(msgs: List[Dict[str, Any]]) -> str:
    for m in reversed(msgs):
        if is_inbound(m) and (m.get("body") or "").strip():
            return (m.get("body") or "").strip()
    return ""


def thread_text(msgs: List[Dict[str, Any]], limit: int = 12) -> List[str]:
    lines = []
    for m in msgs[-limit:]:
        body = (m.get("body") or "").strip()
        if body:
            lines.append("{}: {}".format("THEM" if is_inbound(m) else "ME", body))
    return lines
