"""
GoHighLevel API v2 client (Private Integration Token auth).

Required PIT scopes:
  conversations.readonly, conversations/message.readonly,
  conversations/message.write, contacts.readonly, contacts.write,
  opportunities.write, calendars/events.write
"""

import os
from typing import Any

import httpx

BASE = "https://services.leadconnectorhq.com"
PIT = os.environ["GHL_PIT"]
LOCATION_ID = os.environ["GHL_LOCATION_ID"]

HEADERS = {
    "Authorization": f"Bearer {PIT}",
    "Version": "2021-07-28",
    "Accept": "application/json",
    "Content-Type": "application/json",
    # httpx's default User-Agent ("python-httpx/x.y.z") is exactly the kind of
    # known-library signature Cloudflare (fronting leadconnectorhq.com) blocks
    # with a 403 before the request reaches GHL's own auth check -- confirmed
    # live via the identical bug in triage/ghl_read.py (urllib's default UA).
    # That looks indistinguishable from a bad token/scope unless you know to
    # check the response body for "cloudflare"/"error 1010".
    "User-Agent": "delta-wholesaling-sms/1.0",
}


class GHL:
    def __init__(self, timeout: float = 20.0):
        self._c = httpx.Client(base_url=BASE, headers=HEADERS, timeout=timeout)

    # ---- reads

    def find_conversation(self, contact_id: str) -> str | None:
        r = self._c.get(
            "/conversations/search",
            params={"locationId": LOCATION_ID, "contactId": contact_id},
        )
        r.raise_for_status()
        convos = r.json().get("conversations", [])
        return convos[0]["id"] if convos else None

    def get_messages(self, conversation_id: str, limit: int = 40) -> list[dict[str, Any]]:
        """Newest-first from GHL; we return oldest-first for prompt readability."""
        r = self._c.get(
            f"/conversations/{conversation_id}/messages", params={"limit": limit}
        )
        r.raise_for_status()
        msgs = r.json().get("messages", {}).get("messages", [])
        return list(reversed(msgs))

    def get_contact(self, contact_id: str) -> dict[str, Any]:
        r = self._c.get(f"/contacts/{contact_id}")
        r.raise_for_status()
        return r.json().get("contact", {})

    # ---- writes

    def send_sms(self, contact_id: str, message: str) -> dict[str, Any]:
        r = self._c.post(
            "/conversations/messages",
            json={"type": "SMS", "contactId": contact_id, "message": message},
        )
        r.raise_for_status()
        return r.json()

    def update_custom_fields(self, contact_id: str, fields: dict[str, Any]) -> None:
        """fields: {custom_field_key: value}. Nulls are skipped."""
        payload = [
            {"key": k, "field_value": v} for k, v in fields.items() if v is not None
        ]
        if not payload:
            return
        r = self._c.put(f"/contacts/{contact_id}", json={"customFields": payload})
        r.raise_for_status()

    def add_tags(self, contact_id: str, tags: list[str]) -> None:
        if not tags:
            return
        r = self._c.post(f"/contacts/{contact_id}/tags", json={"tags": tags})
        r.raise_for_status()

    def add_note(self, contact_id: str, body: str) -> None:
        r = self._c.post(f"/contacts/{contact_id}/notes", json={"body": body})
        r.raise_for_status()


def transcript_for_prompt(messages: list[dict[str, Any]], contact: dict[str, Any]) -> str:
    """Render the thread the way the model should read it."""
    name = contact.get("firstName") or "Unknown"
    lines = [
        f"CONTACT: {name}",
        f"PROPERTY ON FILE: {contact.get('address1') or 'unknown'}",
        "",
        "CONVERSATION SO FAR (oldest first):",
    ]
    for m in messages:
        # direction: "inbound" = from the seller, "outbound" = from us
        who = "SELLER" if m.get("direction") == "inbound" else "ME"
        body = (m.get("body") or "").strip()
        if body:
            lines.append(f"{who}: {body}")
    lines.append("")
    lines.append("Produce the next turn.")
    return "\n".join(lines)
