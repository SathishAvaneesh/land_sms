"""
City of Jacksonville parcel layer.

    https://maps.coj.net/coj/rest/services/CityBiz/Parcels/MapServer/0

Verified: `Query` exposed, 74 fields, pagination supported, MaxRecordCount 2000.
The service root advertises an empty `layers` list, which is a quirk — layer 0
answers normally. Service SR is Web Mercator (102113/3785), but you never need
to reproject: LAT/LONG are WGS84 attributes on every row, and the query accepts
`inSR=4326` for the search envelope.

What it's for here:

  * verify_address()   — the acreage sanity check the brief insists stays a
                         manual gate. We surface the discrepancy; a human still
                         makes the call.
  * locate_by_address()— geocoding fallback for `0 STREET` rows the Census
                         geocoder refuses. It has the polygon, so it knows.
  * parcels_by_owner() — stage 2: every parcel one owner holds.

There is NO sale price in this layer (only SALESLDD/MM/YY, the date). Prices
come from the CSV, or from fdor.py with its staleness caveat.
"""

from __future__ import annotations

import re
from typing import Any, Optional

from ..distance import haversine_mi
from ._arcgis import ArcGISError, bbox, features, query, sql_quote

# A street-centroid fallback is only meaningful if the matched parcels sit
# together. Jacksonville has N/S/E/W 1st Street scattered across the county, and
# averaging those gives a confident-looking point in the middle of nowhere. If
# the matches spread wider than this, we return "unknown" instead — an honest
# blank beats a precise wrong answer, and the pipeline keeps unplaceable comps
# anyway.
MAX_STREET_SPREAD_MI = 0.5

URL = "https://maps.coj.net/coj/rest/services/CityBiz/Parcels/MapServer/0/query"

FIELDS = (
    "RE,LNAMEOWNER,LNAME2,ACRES,PUSE,DESCPU,ZON_LABEL,LND_LABEL,FLD_ZONE,"
    "LAT,LONG,STREET_NO,ST_DIR,ST_NAME,ST_TYPE,ADDRCITY,ZIPCODE,"
    "SALESLDD,SALESLMM,SALESLYY,CAMA_VAL,TOT_LND_VA,TOT_IMPR_V,"
    "MAILADDR1,MAILCITY,MAILSTATE,MAILZIP,LEGAL1"
)

# PUSE codes that mean "vacant land" in the Duval roll.
VACANT_PUSE = {"0000", "0001", "1000", "4000", "7000", "9900", "9909"}

_SUFFIXES = {
    "ST", "STREET", "RD", "ROAD", "AVE", "AVENUE", "DR", "DRIVE", "LN", "LANE",
    "CT", "COURT", "PL", "PLACE", "BLVD", "TER", "TERRACE", "CIR", "CIRCLE",
    "WAY", "TRL", "TRAIL", "PKWY", "HWY", "LOOP", "RUN", "PT", "POINT",
}
_DIRS = {"N", "S", "E", "W", "NE", "NW", "SE", "SW"}


def parse_address(address: str) -> dict[str, str]:
    """
    Split a US street address into the pieces COJ indexes separately.

    '0 W DUVAL PL' -> number '0', dir 'W', name 'DUVAL', type 'PL'
    '224 NEW BERLIN RD' -> number '224', name 'NEW BERLIN', type 'RD'
    '104-1 KIRK RD' -> number '104', sub '1', name 'KIRK', type 'RD'

    `sub` matters: '104-1' is a sub-parcel of 104, and COJ indexes only the base
    number. Matching on 104 therefore finds a DIFFERENT parcel, so callers must
    not treat that match as a verification of '104-1'.
    """
    a = re.sub(r"[.,]", " ", (address or "").upper()).split()
    out = {"number": "", "dir": "", "name": "", "type": "", "sub": ""}
    if not a:
        return out
    if re.fullmatch(r"\d+[A-Z]?(-\d+)?", a[0]):
        head = a[0].split("-")
        out["number"] = head[0]
        out["sub"] = head[1] if len(head) > 1 else ""
        a = a[1:]
    if a and a[0] in _DIRS:
        out["dir"] = a[0]
        a = a[1:]
    if len(a) > 1 and a[-1] in _SUFFIXES:
        out["type"] = a[-1]
        a = a[:-1]
    out["name"] = " ".join(a)
    return out


def _where_for(parts: dict[str, str], with_number: bool) -> Optional[str]:
    if not parts["name"]:
        return None
    clauses = [f"ST_NAME={sql_quote(parts['name'])}"]
    if with_number and parts["number"]:
        clauses.append(f"STREET_NO={sql_quote(parts['number'])}")
    if parts["dir"]:
        clauses.append(f"ST_DIR={sql_quote(parts['dir'])}")
    if parts["type"]:
        clauses.append(f"ST_TYPE={sql_quote(parts['type'])}")
    return " AND ".join(clauses)


def lookup_address(address: str, *, timeout: float = 30.0, limit: int = 25) -> list[dict[str, Any]]:
    """Rows matching an address, most specific query first."""
    parts = parse_address(address)
    for with_number in (True, False):
        where = _where_for(parts, with_number)
        if not where:
            return []
        try:
            rows = features(query(URL, where=where, out_fields=FIELDS, limit=limit, timeout=timeout))
        except ArcGISError:
            return []
        if rows:
            return [r["attributes"] for r in rows]
        if not parts["number"]:
            break
    return []


def locate_by_address(
    address: str, *, timeout: float = 30.0
) -> tuple[Optional[float], Optional[float], bool]:
    """
    (lat, lon, approximate). Exact when one parcel matches; when only the street
    matches — the `0 STREET` case — returns the mean of the street's parcels and
    marks it approximate.
    """
    rows = lookup_address(address, timeout=timeout)
    pts = [(r["LAT"], r["LONG"]) for r in rows if r.get("LAT") and r.get("LONG")]
    if not pts:
        return None, None, False
    if len(pts) == 1:
        return pts[0][0], pts[0][1], False
    lat = sum(p[0] for p in pts) / len(pts)
    lon = sum(p[1] for p in pts) / len(pts)
    spread = max(haversine_mi(lat, lon, p[0], p[1]) for p in pts)
    if spread > MAX_STREET_SPREAD_MI:
        return None, None, False
    return lat, lon, True


def verify_address(address: str, *, timeout: float = 30.0) -> Optional[dict[str, Any]]:
    """
    County record for a single address, normalized. Returns None when the
    address is ambiguous or unknown — an ambiguous match must not be presented
    as a verification.

    A sub-parcel address ('104-1 Kirk Rd') comes back with `exact` False: the
    county indexes only the base number, so the matched row describes a
    NEIGHBOURING parcel, and its acreage must not be reported as a
    contradiction of the one you asked about.
    """
    rows = lookup_address(address, timeout=timeout)
    if len(rows) != 1:
        return None
    r = rows[0]
    is_sub = bool(parse_address(address).get("sub"))
    puse = (r.get("PUSE") or "").strip()
    return {
        "exact": not is_sub,
        "parcel_id": (r.get("RE") or "").strip(),
        "owner": (r.get("LNAMEOWNER") or "").strip(),
        "acres": r.get("ACRES"),
        "use_code": puse,
        "use_desc": (r.get("DESCPU") or "").strip(),
        "is_vacant": puse in VACANT_PUSE,
        "zoning": (r.get("ZON_LABEL") or "").strip(),
        "flood_zone": (r.get("FLD_ZONE") or "").strip(),
        "lat": r.get("LAT"),
        "lon": r.get("LONG"),
        "last_sale_year": r.get("SALESLYY"),
        "last_sale_month": r.get("SALESLMM"),
        "land_value": r.get("TOT_LND_VA"),
        "cama_value": r.get("CAMA_VAL"),
        "mail_city": (r.get("MAILCITY") or "").strip(),
        "mail_state": (r.get("MAILSTATE") or "").strip(),
        "absentee": bool(
            (r.get("MAILCITY") or "").strip()
            and (r.get("MAILCITY") or "").strip().upper() != "JACKSONVILLE"
        ),
    }


def parcels_by_owner(
    owner_name: str, *, vacant_only: bool = False, timeout: float = 60.0, limit: int = 200
) -> list[dict[str, Any]]:
    """
    Stage 2: every parcel an owner holds. LNAMEOWNER is 'LAST FIRST' style, so
    this is a LIKE match — expect false positives on common names and confirm
    against the mailing address before acting.
    """
    name = (owner_name or "").strip().upper()
    if len(name) < 4:
        raise ValueError("owner name too short to search safely")
    where = f"UPPER(LNAMEOWNER) LIKE {sql_quote('%' + name + '%')}"
    if vacant_only:
        codes = ",".join(sql_quote(c) for c in sorted(VACANT_PUSE))
        where += f" AND PUSE IN ({codes})"
    rows = features(query(URL, where=where, out_fields=FIELDS, limit=limit, timeout=timeout))
    return [r["attributes"] for r in rows]


def vacant_parcels_near(
    lat: float, lon: float, radius_mi: float = 3.0, *, timeout: float = 60.0, limit: int = 1000
) -> list[dict[str, Any]]:
    """Vacant parcels in a box around a point (stage 2 candidate generation)."""
    codes = ",".join(sql_quote(c) for c in sorted(VACANT_PUSE))
    rows = features(
        query(
            URL,
            where=f"PUSE IN ({codes})",
            out_fields=FIELDS,
            geometry=bbox(lat, lon, radius_mi),
            limit=limit,
            timeout=timeout,
        )
    )
    return [r["attributes"] for r in rows]
