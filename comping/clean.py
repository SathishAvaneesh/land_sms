"""
Loading and cleaning the candidate set.

The method doc is blunt about this: "This is where the number is actually won
or lost." Four things happen here, in the order the brief specifies, and each
one either keeps a row or records exactly why it didn't.

  1. collapse bulk sales      — four lots at one price on one day is ONE trade
  2. months-since-sale        — computed per row; export windows lie
  3. floor class              — the $3k-$10k Duval unbuildable trade: pulled out
                                of the median, but reported, because it is the
                                answer to "what does wet land go for?"
  4. probable non-land        — a $1M/acre "land sale" is a building

Nothing here applies the acreage band or the radius; those belong to the
widening ladder in filters.py and get re-applied at every rung.
"""

from __future__ import annotations

import csv
import re
from datetime import date, datetime
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from .models import Comp, Subject

DAYS_PER_MONTH = 30.44  # mean Gregorian month

# Header aliases. Real exports never agree on names.
COLUMNS = {
    "address": ("address", "street", "street address", "property address", "site address", "addr"),
    "city": ("city", "town", "municipality"),
    "state": ("state", "st"),
    "zip": ("zip", "zipcode", "zip code", "postal", "postal code", "zipcd"),
    "price": ("price", "sale price", "sold price", "sales price", "close price", "amount", "sale_prc"),
    "acres": ("acres", "acreage", "lot size (acres)", "lot acres", "land acres", "size (acres)"),
    "sqft": ("sqft", "square feet", "lot size (sqft)", "lot sqft", "land sqft", "lnd_sqfoot"),
    "sold_date": ("sold_date", "sold date", "sale date", "date sold", "close date", "closing date", "date"),
    "lat": ("lat", "latitude", "y"),
    "lon": ("lon", "lng", "long", "longitude", "x"),
    "property_type": ("type", "property type", "prop type", "land use", "use", "description"),
    "parcel_id": ("parcel", "parcel id", "parcel_id", "apn", "re", "folio", "strap"),
}

SQFT_PER_ACRE = 43560.0

_MONEY = re.compile(r"[^\d.\-]")
_NONLAND_WORDS = (
    "single family", "sfr", "house", "home", "duplex", "condo", "townhouse",
    "mobile home", "manufactured", "improved", "commercial", "retail", "office",
    "warehouse", "industrial", "apartment", "multi",
)
_DATE_FORMATS = (
    "%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%Y/%m/%d", "%d-%b-%Y",
    "%b %d, %Y", "%B %d, %Y", "%m-%d-%Y", "%Y%m%d",
)


class CompDataError(ValueError):
    pass


# ------------------------------------------------------------------ parsing

def _norm_header(h: str) -> str:
    return re.sub(r"\s+", " ", (h or "").strip().lower())


def map_headers(fieldnames: Sequence[str]) -> Dict[str, str]:
    """{canonical_name: actual_header}. Exact alias match, then substring."""
    found: Dict[str, str] = {}
    normed = {_norm_header(f): f for f in fieldnames if f}
    for canon, aliases in COLUMNS.items():
        for a in aliases:
            if a in normed:
                found[canon] = normed[a]
                break
        else:
            for n, actual in normed.items():
                if any(n == a or n.startswith(a + " ") or a in n.split() for a in aliases):
                    found[canon] = actual
                    break
    return found


def parse_money(v: Any) -> Optional[float]:
    if v is None:
        return None
    s = _MONEY.sub("", str(v))
    if not s or s in ("-", "."):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def parse_date(v: Any) -> Optional[date]:
    s = str(v or "").strip()
    if not s:
        return None
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    m = re.match(r"^(\d{4})-(\d{1,2})$", s)  # '2026-06'
    if m:
        return date(int(m.group(1)), int(m.group(2)), 1)
    return None


def months_between(sold: date, as_of: date) -> float:
    return (as_of - sold).days / DAYS_PER_MONTH


# ------------------------------------------------------------------- load

def load_csv(path: str, as_of: Optional[date] = None) -> Tuple[List[Comp], List[Comp]]:
    """
    Read a comps CSV. Returns (parsed, rejected) — rejected rows are unusable
    (no price, no acreage, no date) and carry `bad_row` with the reason.
    """
    as_of = as_of or date.today()
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        if not reader.fieldnames:
            raise CompDataError("{}: no header row".format(path))
        cols = map_headers(reader.fieldnames)
        missing = [c for c in ("address", "price") if c not in cols]
        if missing:
            raise CompDataError(
                "{}: missing required column(s) {}. Saw: {}".format(
                    path, ", ".join(missing), ", ".join(reader.fieldnames)
                )
            )
        rows = list(reader)

    good: List[Comp] = []
    bad: List[Comp] = []
    for i, row in enumerate(rows, start=2):  # header is line 1
        def g(key: str) -> str:
            return (row.get(cols[key]) or "").strip() if key in cols else ""

        address = g("address")
        if not address and not g("parcel_id"):
            continue  # genuinely blank line, not an error

        price = parse_money(g("price"))
        acres = parse_money(g("acres"))
        if acres is None and g("sqft"):
            sq = parse_money(g("sqft"))
            acres = round(sq / SQFT_PER_ACRE, 4) if sq else None
        sold = parse_date(g("sold_date"))

        c = Comp(
            address=address,
            price=price or 0.0,
            acres=acres or 0.0,
            sold=sold or date(1970, 1, 1),
            city=g("city"),
            state=g("state") or "FL",
            zip=g("zip"),
            property_type=g("property_type") or None,
            parcel_id=g("parcel_id") or None,
        )
        lat, lon = parse_money(g("lat")), parse_money(g("lon"))
        if lat and lon:
            c.lat, c.lon, c.geocode_source = lat, lon, "csv"

        problems = []
        if not price or price <= 0:
            problems.append("no usable price")
        if not acres or acres <= 0:
            problems.append("no usable acreage")
        if not sold:
            problems.append("no usable sale date")
        if problems:
            c.discard("bad_row", "line {}: {}".format(i, "; ".join(problems)))
            bad.append(c)
            continue

        c.months_old = round(months_between(c.sold, as_of), 2)
        good.append(c)

    return good, bad


def load_rows(rows: Iterable[Dict[str, Any]], as_of: Optional[date] = None) -> List[Comp]:
    """Same as load_csv but for already-normalized dicts (e.g. from fdor)."""
    as_of = as_of or date.today()
    out: List[Comp] = []
    for r in rows:
        sold = parse_date(r.get("sold_date"))
        price = parse_money(r.get("price"))
        acres = parse_money(r.get("acres"))
        if not (sold and price and acres):
            continue
        c = Comp(
            address=r.get("address") or "",
            price=price,
            acres=acres,
            sold=sold,
            city=r.get("city") or "",
            state=r.get("state") or "FL",
            zip=str(r.get("zip") or ""),
            parcel_id=r.get("parcel_id"),
            source=r.get("source") or "fdor",
            lat=r.get("lat"),
            lon=r.get("lon"),
        )
        if c.lat and c.lon:
            c.geocode_source = c.source
        c.months_old = round(months_between(sold, as_of), 2)
        if r.get("multi_parcel_sale"):
            c.flag("multi_parcel_sale")
        if r.get("sale_qual_code") and not r.get("sale_qualified"):
            c.flag("unqualified_sale_{}".format(r["sale_qual_code"]))
        if r.get("waste_land"):
            c.flag("dor_waste_land")
        out.append(c)
    return out


# ------------------------------------------------------------- clean steps

def _street_key(address: str) -> str:
    """Street identity, ignoring the house number — for bulk-sale grouping."""
    a = re.sub(r"[.,]", " ", (address or "").upper())
    a = re.sub(r"^\s*\d+[A-Z]?(-\d+)?\s+", "", a)
    return re.sub(r"\s+", " ", a).strip()


def collapse_bulk_sales(comps: List[Comp], subject: Subject, drop_all: bool = False) -> int:
    """
    Same price + same date + same street = one transaction.

    Keeps a single representative (the one nearest the subject's acreage, so the
    survivor is the most informative), flags it `bulk_sale` because its per-acre
    price carries a package discount, and discards its siblings. `drop_all`
    removes the package entirely.

    Returns the number of rows collapsed away.
    """
    groups: Dict[Tuple[float, date, str], List[Comp]] = {}
    for c in comps:
        if not c.kept:
            continue
        groups.setdefault((c.price, c.sold, _street_key(c.address)), []).append(c)

    collapsed = 0
    for key, members in groups.items():
        if len(members) < 2:
            continue
        label = "{} on {} @ ${:,.0f}".format(key[2] or "?", key[1].isoformat(), key[0])
        members.sort(key=lambda m: (abs(m.acres - subject.acres), m.address))
        keeper = members[0]
        for m in members:
            m.bulk_group = label
            m.bulk_members = len(members)
        if drop_all:
            for m in members:
                m.discard("bulk_sale_member", "bulk package ({} parcels): {}".format(len(members), label))
                collapsed += 1
            continue
        keeper.flag("bulk_sale_representative")
        for m in members[1:]:
            m.discard(
                "bulk_sale_member",
                "one of {} parcels in a single transaction ({}); kept as {}".format(
                    len(members), label, keeper.address or "the nearest-acreage sibling"
                ),
            )
            collapsed += 1
    return collapsed


def median(values: Sequence[float]) -> Optional[float]:
    """Median. Not mean — one weird sale skews a small land set badly."""
    vals = sorted(v for v in values if v is not None)
    if not vals:
        return None
    n = len(vals)
    mid = n // 2
    return vals[mid] if n % 2 else (vals[mid - 1] + vals[mid]) / 2.0


def provisional_median_per_acre(
    comps: Sequence[Comp], subject: Optional[Subject] = None, band_pct: float = 0.5
) -> Optional[float]:
    """
    A reference $/acre for the outlier and floor-class tests.

    Restricted to size-comparable parcels when a subject is given. This matters:
    $/acre falls steeply as lots get bigger — the Woodland writeup notes exactly
    that — so a median taken across quarter-acre infill lots AND 30-acre rural
    tracts is not a number anything can be compared against. Pull in a few
    hundred county rows of mixed sizes and an unrestricted median moves enough
    to stop flagging a $1M/acre house as a non-land sale.

    Falls back to the whole set when the band is too thin to have a median.
    """
    live = [c for c in comps if c.kept and c.price_per_acre]
    if subject and subject.acres > 0:
        lo, hi = subject.acres * (1 - band_pct), subject.acres * (1 + band_pct)
        banded = [c for c in live if lo <= c.acres <= hi]
        if len(banded) >= 3:
            live = banded
    return median([c.price_per_acre for c in live])


def flag_floor_class(
    comps: List[Comp],
    price_band: Tuple[float, float] = (3000.0, 10000.0),
    per_acre_band: Tuple[float, float] = (3000.0, 10000.0),
    relative_ratio: float = 0.35,
    subject: Optional[Subject] = None,
) -> List[Comp]:
    """
    Pull out the Duval unbuildable floor: landlocked, wet, or tax-deed parcels
    that trade at a fraction of everything around them.

    Three tests, any of which fires. The docs disagree on the units — the brief
    says "~$3k-$10k/acre", the Woodland writeup's own example (0 Robena Rd,
    $8,500 total, $31,481/acre) is an absolute price — so both bands are checked,
    plus a relative test that needs no threshold at all: a sale under 35% of the
    provisional median is the floor whatever the absolute number says.

    These are excluded from the median and reported separately. For a swampy
    subject they are not noise; they are the comp set.
    """
    prov = provisional_median_per_acre(comps, subject)
    floor: List[Comp] = []
    for c in comps:
        if not c.kept:
            continue
        ppa = c.price_per_acre
        if ppa is None:
            continue
        why = None
        if price_band[0] <= c.price <= price_band[1]:
            why = "sale price ${:,.0f} sits in the ${:,.0f}-${:,.0f} Duval floor band".format(
                c.price, price_band[0], price_band[1]
            )
        elif per_acre_band[0] <= ppa <= per_acre_band[1]:
            why = "${:,.0f}/acre sits in the ${:,.0f}-${:,.0f}/acre floor band".format(
                ppa, per_acre_band[0], per_acre_band[1]
            )
        elif prov and ppa < prov * relative_ratio:
            why = "${:,.0f}/acre is {:.0%} of the {:,.0f}/acre provisional median".format(
                ppa, ppa / prov, prov
            )
        if why:
            c.flag("floor_class")
            c.discard("floor_class", why)
            floor.append(c)
    return floor


def flag_non_land(
    comps: List[Comp], outlier_mult: float = 4.0, subject: Optional[Subject] = None
) -> List[Comp]:
    """
    Rows that are almost certainly not vacant-land trades.

    Two signals: an explicit property type that names a structure, and a
    per-acre price far above the pack — the Woodland set caught 1516 Norman Ave
    at $1.03M/acre and 15713 S Northside Dr at $1.56M/acre that way, both
    improved or commercial.

    The price test flags for verification; it does not claim certainty. A
    genuinely tiny infill lot can price like this.
    """
    prov = provisional_median_per_acre(comps, subject)
    out: List[Comp] = []
    for c in comps:
        if not c.kept:
            continue
        t = (c.property_type or "").lower()
        if t and any(w in t for w in _NONLAND_WORDS):
            c.discard("not_vacant_land", "property type reads '{}'".format(c.property_type))
            out.append(c)
            continue
        ppa = c.price_per_acre
        if prov and ppa and ppa > prov * outlier_mult:
            c.flag("price_outlier")
            c.discard(
                "not_vacant_land",
                "${:,.0f}/acre is {:.1f}x the provisional median - probably improved or "
                "commercial; verify before reinstating".format(ppa, ppa / prov),
            )
            out.append(c)
    return out
