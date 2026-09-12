"""
Contact -> county parcels (stage 2).

**Address first, name second, and the difference matters.**

An address resolves to exactly one parcel. An owner name does not: the county
stores `LNAMEOWNER` as "LAST FIRST" with no delimiter guarantee, so a name search
is a substring match that will happily return four unrelated Johnsons. So:

    1. contact has an address  -> exact parcel lookup, then read the OWNER NAME
                                  off that parcel and use it to find the rest of
                                  their portfolio. High confidence throughout,
                                  because the name came from the county record
                                  rather than from whatever the skip trace said.
    2. contact has no address  -> last-name search, every hit marked UNCONFIRMED.
                                  These are leads to check by hand, not facts.

Nothing here is presented as verified unless it came from route 1.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from comping.sources import coj
from comping.sources._arcgis import ArcGISError

# Zoning prefixes that read as residential in the Duval code (RLD/RMD/RR/PUD...).
_RESIDENTIAL_ZONE = re.compile(r"^(R|PUD)", re.IGNORECASE)


def _parcel_from_row(r: Dict[str, Any], confirmed: bool) -> Dict[str, Any]:
    """One COJ row -> the flat shape the call list renders."""
    puse = (r.get("PUSE") or "").strip()
    desc = (r.get("DESCPU") or "").strip()
    flood = (r.get("FLD_ZONE") or "").strip()
    number = str(r.get("STREET_NO") or "").strip()
    street = " ".join(
        p for p in (
            (r.get("ST_DIR") or "").strip(),
            (r.get("ST_NAME") or "").strip(),
            (r.get("ST_TYPE") or "").strip(),
        ) if p
    )
    return {
        "parcel_id": (r.get("RE") or "").strip(),
        "address": (number + " " + street).strip(),
        "city": (r.get("ADDRCITY") or "").strip(),
        "zip": str(r.get("ZIPCODE") or "").strip(),
        "acres": r.get("ACRES"),
        "use_code": puse,
        "use_desc": desc,
        "is_vacant": puse in coj.VACANT_PUSE,
        "zoning": (r.get("ZON_LABEL") or "").strip(),
        "land_use": (r.get("LND_LABEL") or "").strip(),
        "flood_zone": flood,
        "in_flood_zone": bool(flood) and "NOT IN" not in flood.upper(),
        "lat": r.get("LAT"),
        "lon": r.get("LONG"),
        "land_value": r.get("TOT_LND_VA"),
        "cama_value": r.get("CAMA_VAL"),
        "owner": (r.get("LNAMEOWNER") or "").strip(),
        "mail_city": (r.get("MAILCITY") or "").strip(),
        "mail_state": (r.get("MAILSTATE") or "").strip(),
        "confirmed": confirmed,
    }


def parcel_quality(p: Dict[str, Any]) -> Dict[str, Any]:
    """
    A deterministic read on whether a parcel is worth a call.

    The brief's rule: "a lukewarm seller with 4 buildable residential acres
    outranks a hot seller with marsh." So this scores buildability, not
    enthusiasm. It is a triage sort — it is NOT `sms/scoring.deal_priority`,
    which scores the conversation and stays where it is.
    """
    notes: List[str] = []
    score = 0.5

    if not p.get("is_vacant"):
        notes.append("county says this is improved ({}) — confirm before comping".format(
            p.get("use_desc") or "?"))
        score -= 0.25

    if p.get("in_flood_zone"):
        notes.append("FEMA flood zone {}".format(p.get("flood_zone")))
        score -= 0.20
    elif p.get("flood_zone"):
        score += 0.10

    zoning = p.get("zoning") or ""
    if zoning and _RESIDENTIAL_ZONE.match(zoning):
        score += 0.15
    elif zoning:
        notes.append("zoning {} is not residential".format(zoning))

    acres = p.get("acres") or 0
    if acres >= 1.0:
        score += 0.15
    elif acres >= 0.2:
        score += 0.05
    elif acres > 0:
        notes.append("{:.3f} ac — small".format(acres))
        score -= 0.10

    if p.get("mail_city") and p["mail_city"].upper() != "JACKSONVILLE":
        notes.append("absentee owner (mail to {}, {})".format(p["mail_city"], p.get("mail_state") or "?"))
        score += 0.10

    if not p.get("confirmed"):
        notes.append("UNCONFIRMED name match — verify this is the same person")
        score -= 0.15

    p["quality"] = max(0.0, min(1.0, score))
    p["quality_notes"] = notes
    return p


def by_address(address: str, timeout: float = 30.0) -> Optional[Dict[str, Any]]:
    """
    Exact parcel for a STREET LINE ('14216 Hollings St'), or None if unknown or
    ambiguous.

    Street line only. The county indexes STREET_NO / ST_NAME / ST_TYPE as
    separate columns, so handing it a full postal address makes the parser read
    "Hollings St Jacksonville FL 32218" as the street name and match nothing.
    """
    if not address.strip():
        return None
    try:
        rows = coj.lookup_address(address, timeout=timeout)
    except (ArcGISError, ValueError):
        return None
    if len(rows) != 1:
        return None
    sub = coj.parse_address(address).get("sub")
    # A '104-1' address matches parcel 104 — a different parcel. Not a match.
    return None if sub else parcel_quality(_parcel_from_row(rows[0], confirmed=True))


def portfolio(
    owner_name: str, confirmed: bool, timeout: float = 60.0, vacant_only: bool = False
) -> List[Dict[str, Any]]:
    """Every parcel the county attributes to this owner string."""
    try:
        rows = coj.parcels_by_owner(owner_name, vacant_only=vacant_only, timeout=timeout)
    except (ArcGISError, ValueError):
        return []
    return [parcel_quality(_parcel_from_row(r, confirmed)) for r in rows]


def by_person(first: str, last: str, timeout: float = 60.0) -> List[Dict[str, Any]]:
    """
    Fallback when there is no address: search the last name, then rank by
    whether the first name also appears in the county's owner string.

    Everything returned is UNCONFIRMED. `LNAMEOWNER` is "LAST FIRST"-ish, so a
    first-name hit raises confidence but never settles it — two people share a
    name more often than you would like.
    """
    last = (last or "").strip().upper()
    first = (first or "").strip().upper()
    if len(last) < 4:
        # Three letters matches half the county. Not worth the noise.
        return []
    # Vacant land only: this is a land-buying business, and an unconfirmed name
    # match that returns nine houses is pure noise on a call list.
    rows = portfolio(last, confirmed=False, timeout=timeout, vacant_only=True)
    for p in rows:
        owner = (p.get("owner") or "").upper()
        if first and first in owner:
            p["quality"] = min(1.0, p["quality"] + 0.15)
            p["name_match"] = "first+last"
        else:
            p["name_match"] = "last only"
    rows.sort(key=lambda p: (p.get("name_match") != "first+last", -(p.get("quality") or 0)))

    # If only the surname matched and it matched widely, this is not a lead —
    # it is a list of strangers. Say so instead of printing twenty parcels.
    strong = [p for p in rows if p.get("name_match") == "first+last"]
    if not strong and len(rows) > 3:
        return []
    return strong or rows


def enrich_contact(
    name: str, first: str, last: str, street: str, max_portfolio: int = 25
) -> Dict[str, Any]:
    """
    Resolve one contact to parcels. `street` is the street line only
    (GHL `address1`), never a full postal address — see by_address().

    Returns the route taken so the report can say how much to trust it.
    """
    result = {"route": "none", "subject": None, "parcels": [], "owner": None, "error": None}

    address = (street or "").strip()
    if address:
        subject = by_address(address)
        if subject:
            result["route"] = "address"
            result["subject"] = subject
            result["owner"] = subject.get("owner")
            others = [
                p for p in portfolio(subject["owner"], confirmed=True)
                if p["parcel_id"] != subject["parcel_id"]
            ] if subject.get("owner") else []
            result["parcels"] = [subject] + others[:max_portfolio]
            return result
        result["error"] = (
            "'{}' did not resolve to a single county parcel (unknown, or the street "
            "matches more than one)".format(address)
        )

    hits = by_person(first, last)
    if hits:
        result["route"] = "name"
        result["parcels"] = hits[:max_portfolio]
        result["owner"] = hits[0].get("owner")
    return result
