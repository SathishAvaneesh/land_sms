"""
Assemble the call list.

For every seller who replied: find their parcels at the county, comp each vacant
one against the pool, and sort so the top of the list is the call worth making
first.

The sort is deterministic and computed here, not by a model — same reasoning as
`sms/scoring.deal_priority`, which this deliberately does not reuse or replace.
That one scores a conversation; this one scores "is there a deal on this dirt."
"""

from __future__ import annotations

from datetime import date
from typing import Any, Dict, List, Optional

from comping import Subject, run as run_comping
from comping.models import Comp


def comp_parcel(
    parcel: Dict[str, Any],
    pool: List[Comp],
    as_of: Optional[date] = None,
    geocoder=None,
) -> Optional[Dict[str, Any]]:
    """
    Value one parcel against the shared comp pool.

    The pool is passed in whole; the comping module does the per-subject
    filtering (acreage band, radius, recency). Comps carry mutable state once
    filtered, so each parcel gets its own copies.
    """
    acres = parcel.get("acres") or 0
    if acres <= 0 or parcel.get("lat") is None or parcel.get("lon") is None:
        return None

    import copy

    subject = Subject(
        address=parcel.get("address") or parcel.get("parcel_id") or "unknown",
        acres=float(acres),
        lat=parcel["lat"],
        lon=parcel["lon"],
        city=parcel.get("city") or "Jacksonville",
        zip=parcel.get("zip") or None,
        parcel_id=parcel.get("parcel_id"),
    )
    # keep_unplaced=False: this pool is county-wide and shared across every
    # parcel in the run, so "it came out of a bounded search around this
    # subject" is not true here and an unplaceable comp cannot be assumed near.
    result = run_comping(
        subject, copy.deepcopy(pool), as_of=as_of, geocoder=geocoder, keep_unplaced=False
    )
    if not result.headline:
        return None
    lo, hi = result.headline.offer_band()
    return {
        "value": result.headline.value,
        "method": result.headline.method,
        "offer_low": lo,
        "offer_high": hi,
        "comps": len(result.kept),
        "confidence": result.confidence,
        "median_per_acre": result.median_per_acre,
        "widened": result.widened,
        "result": result,
    }


def priority(lead: Dict[str, Any]) -> int:
    """
    1-5, 5 = call first.

    Weighted toward "there is a real, buildable parcel here and it is worth
    money", because that is what survives the handoff to Luke. A hot seller with
    marsh is still marsh.
    """
    score = 0.0

    best = lead.get("best")
    if best and best.get("value"):
        v = best["value"]
        score += 0.40 * (1.0 if v >= 60000 else 0.75 if v >= 35000 else 0.5 if v >= 15000 else 0.25)
        conf = best.get("confidence")
        score += 0.15 * (1.0 if conf == "good" else 0.6 if conf == "fair" else 0.25)
    else:
        score += 0.10  # no valuation yet — not necessarily a bad lead

    parcels = lead.get("parcels") or []
    if parcels:
        score += 0.20 * max(p.get("quality", 0.0) for p in parcels)
    vacant = [p for p in parcels if p.get("is_vacant")]
    if len(vacant) > 1:
        score += 0.10  # owns several vacant lots: one conversation, several deals

    if lead.get("route") == "address":
        score += 0.15
    elif lead.get("route") == "name":
        score += 0.05

    return max(1, min(5, int(round(score * 5)) or 1))


def build_lead(
    convo: Dict[str, Any],
    contact: Dict[str, Any],
    messages: List[Dict[str, Any]],
    enrichment: Dict[str, Any],
    pool: List[Comp],
    as_of: Optional[date] = None,
    geocoder=None,
) -> Dict[str, Any]:
    from .flags import do_not_call, scan
    from .ghl_read import contact_address, contact_name, is_inbound, last_inbound_text, thread_text

    inbound = [(m.get("body") or "") for m in messages if is_inbound(m)]
    flags = scan(inbound)

    parcels = enrichment.get("parcels") or []
    comped = []
    for p in parcels:
        if not p.get("is_vacant"):
            continue
        c = comp_parcel(p, pool, as_of=as_of, geocoder=geocoder) if pool else None
        if c:
            p["comp"] = c
            comped.append((p, c))

    best_parcel, best = (None, None)
    if comped:
        best_parcel, best = max(comped, key=lambda pc: pc[1]["value"])

    lead = {
        "contact_id": contact.get("id") or convo.get("contactId"),
        "conversation_id": convo.get("id"),
        "name": contact_name(contact),
        "phone": contact.get("phone") or convo.get("phone") or "",
        "address_on_file": contact_address(contact),
        "last_reply": last_inbound_text(messages),
        "last_message_at": convo.get("lastMessageDate") or "",
        "thread": thread_text(messages),
        "route": enrichment.get("route"),
        "owner": enrichment.get("owner"),
        "enrich_error": enrichment.get("error"),
        "parcels": parcels,
        "best_parcel": best_parcel,
        "best": best,
        "flags": flags,
        "do_not_call": do_not_call(flags),
    }
    lead["priority"] = 0 if lead["do_not_call"] else priority(lead)
    return lead


def sort_leads(leads: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Callable leads, best first. Do-not-call threads are not in here."""
    return sorted(
        [l for l in leads if not l.get("do_not_call")],
        key=lambda l: (
            -l.get("priority", 0),
            -((l.get("best") or {}).get("value") or 0),
            str(l.get("last_message_at") or ""),
        ),
    )


def held_leads(leads: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Threads pulled off the call list — newest first, they are time-sensitive."""
    return sorted(
        [l for l in leads if l.get("do_not_call")],
        key=lambda l: str(l.get("last_message_at") or ""),
        reverse=True,
    )
