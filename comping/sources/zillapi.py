"""
Zillapi — sold vacant-land comps, as a CSV generator.

    https://api.zillapi.com/v1/listings

Zillapi is an independent third party that resells Zillow-sourced data; Zillow
itself has had no public property API since 2021. The operator evaluated it and
chose to use it (see CLAUDE.md "Open work" item 1) — that decision and its
terms-of-service exposure are his, not this module's.

WHY THIS IS A CSV GENERATOR AND NOT A LIVE SOURCE

Credits are metered and scarce: 1 credit per listing returned, and the free tier
is 100 credits *once*. `triage` runs over dozens of leads and gets re-run all
day; wiring a metered call into that hot path would burn a month of credits in
an afternoon and make every run non-deterministic. So this module is run
deliberately:

    python3 -m comping.sources.zillapi --probe          # 1 credit, dumps raw JSON
    python3 -m comping.sources.zillapi --out data/comps/duval-sold-land.csv

and everything downstream — clean.py's bulk-sale collapse, the floor class, the
four rules — consumes the CSV exactly as it does a hand-pasted one. Nothing in
the tested pipeline changes.

WHAT IT UNIQUELY GIVES YOU over a hand-built CSV: `home_types=lot` filters to
vacant land at the source, `days_on_zillow` enforces recency before you spend a
credit, and every row comes back with latitude/longitude already on it — so
comps arrive pre-geocoded and skip the Census round-trip entirely. The hand
-pasted CSV that motivated this had 99 of 119 rows unusable for missing acreage
or sale date; these fields are typed here.

UNVERIFIED AGAINST THE LIVE API. Written from the published docs (endpoint,
filters and credit costs confirmed at zillapi.com/api/listings/ and /pricing).
The *response* field names are not confirmed — the docs only show a full
property record, not a listings row. `--probe` exists for exactly this: it asks
for one listing, costs one credit, and prints the raw JSON so the mapping below
can be corrected against reality before spending the rest. Failed calls (4xx/5xx)
are free, so a wrong request costs nothing but time.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, Iterable, List, Optional

BASE = "https://api.zillapi.com/v1/listings"

# Duval County, FL. Slightly generous so the county line isn't clipped; the
# comping filters re-cut by distance from the subject anyway.
DUVAL_BBOX = (-82.05, 30.10, -81.32, 30.58)  # west, south, east, north

SQFT_PER_ACRE = 43560.0

# Anything larger than this is almost certainly reported in sqft, not acres.
# Zillow mixes the two and doesn't always send a unit.
ACRES_PLAUSIBLE_MAX = 1000.0


class ZillapiError(RuntimeError):
    pass


def load_key(env_path: str = ".env") -> str:
    """
    ZILLAPI_KEY from the environment, falling back to .env.

    Deliberately a local reader rather than importing triage.ghl_read.load_env:
    comping/ must not depend on triage/ (triage imports comping, never the
    reverse) and comping/ must keep running with nothing installed.
    """
    key = os.environ.get("ZILLAPI_KEY", "").strip()
    if key:
        return key
    try:
        with open(env_path, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.split("#", 1)[0].strip()
                if line.startswith("ZILLAPI_KEY=") and "=" in line:
                    return line.split("=", 1)[1].strip()
    except OSError:
        pass
    raise ZillapiError(
        "No ZILLAPI_KEY. Create a key at zillapi.com (dashboard -> API keys), "
        "then add it to .env as ZILLAPI_KEY=zk_... — it is shown once."
    )


def _get(params: Dict[str, Any], key: str, timeout: float = 30.0) -> Dict[str, Any]:
    url = BASE + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": "Bearer {}".format(key),
            "Accept": "application/json",
            # Not optional. leadconnectorhq.com taught us this the hard way:
            # a default "Python-urllib/x.y" UA gets 403'd by bot filters and
            # the error is indistinguishable from a bad token.
            "User-Agent": "delta-wholesaling-comps/1.0",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ssl.create_default_context()) as resp:
            return json.loads(resp.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        body = ""
        try:
            body = e.read().decode("utf-8", "replace")[:400]
        except Exception:
            pass
        if e.code in (401, 403):
            raise ZillapiError(
                "Zillapi rejected the key ({}). Check ZILLAPI_KEY is the "
                "plaintext zk_... value. {}".format(e.code, body)
            )
        if e.code == 402:
            raise ZillapiError("Out of Zillapi credits (402). {}".format(body))
        if e.code == 429:
            raise ZillapiError("Rate limited (429) — free tier is 20 req/min. {}".format(body))
        raise ZillapiError("GET listings failed: {} {}".format(e.code, body))
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise ZillapiError("GET listings failed: {}".format(e))


def _listings(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    Dig the rows out of the response.

    The docs show `{"data": {...}}` for a single property but never spell out
    the listings shape, so accept the plausible ones and fail loudly — with the
    keys we actually got — rather than silently returning zero comps.
    """
    if isinstance(payload, list):
        return payload
    data = payload.get("data", payload) if isinstance(payload, dict) else payload
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for k in ("results", "listings", "items", "props", "properties"):
            v = data.get(k)
            if isinstance(v, list):
                return v
    seen = sorted(payload.keys()) if isinstance(payload, dict) else type(payload).__name__
    raise ZillapiError(
        "Could not find the listings array in the response. Saw: {}. "
        "Re-run with --probe and fix _listings()/_row() against the real shape."
        .format(seen)
    )


def _first(d: Dict[str, Any], *paths: str) -> Any:
    """First non-empty value among dotted paths."""
    for path in paths:
        cur: Any = d
        for part in path.split("."):
            if not isinstance(cur, dict):
                cur = None
                break
            cur = cur.get(part)
        if cur not in (None, "", []):
            return cur
    return None


def _acres(row: Dict[str, Any]) -> Optional[float]:
    """
    Acreage, normalizing Zillow's mixed units.

    lotAreaValue+lotAreaUnit is authoritative when present. A bare lotSize is
    sqft in Zillow's data often enough that treating a large number as acres
    would put a quarter-acre lot at 10,000 acres and wreck the median — so
    anything implausibly large is converted.
    """
    value = _first(row, "lotArea.value", "lotAreaValue", "lotSize", "lotSizeSqFt", "resoFacts.lotSize")
    if value is None:
        return None
    try:
        num = float(str(value).replace(",", "").split()[0])
    except (TypeError, ValueError):
        return None
    if num <= 0:
        return None
    # Live records carry both the nested lotArea object and flat aliases, but
    # don't rely on the flat ones being there -- a row with only the nested
    # form would otherwise lose its acreage and be discarded downstream.
    unit = str(_first(row, "lotArea.unit", "lotAreaUnit", "lotAreaUnits") or "").lower()
    if unit.startswith("acre"):
        return round(num, 4)
    if "sqft" in unit or "square" in unit:
        return round(num / SQFT_PER_ACRE, 4)
    return round(num / SQFT_PER_ACRE, 4) if num > ACRES_PLAUSIBLE_MAX else round(num, 4)


def _date_only(v: Any) -> Optional[str]:
    """
    '2026-09-15T07:00:00.000Z' -> '2026-09-15'.

    Confirmed live: dateSold comes back as an ISO-8601 instant, and
    clean.parse_date accepts none of the formats with a time on them — so
    without this every single row is discarded as "no usable sale date".
    """
    if v is None:
        return None
    s = str(v).strip()
    return s.split("T", 1)[0] if "T" in s else s or None


def _row(listing: Dict[str, Any]) -> Dict[str, Any]:
    """
    One listing -> the normalized dict shape clean.load_rows()/the CSV want.

    Field names confirmed against a live --probe. The API helpfully returns
    both nested and flattened aliases for most things; the nested ones are
    tried first, but note `address` is a *string* here (the full one-line
    address), not an object, so `address.streetAddress` correctly falls
    through to the flat `streetAddress`.
    """
    return {
        "address": _first(listing, "listingAddress.street", "streetAddress", "addressStreet") or "",
        "city": _first(listing, "listingAddress.city", "city", "addressCity") or "",
        "state": _first(listing, "listingAddress.state", "state", "addressState") or "FL",
        "zip": _first(listing, "listingAddress.zipCode", "zipcode", "addressZipcode") or "",
        # listingSoldPrice.amount is a clean int; `price` is "$999,000".
        "price": _first(
            listing, "listingSoldPrice.amount", "unformattedPrice", "listingPrice.amount", "price"
        ),
        "acres": _acres(listing),
        "sold_date": _date_only(_first(listing, "dateSold", "soldDate", "lastSold.date")),
        "type": "Lot",
        "lat": _first(listing, "coordinates.latitude", "latitude"),
        "lon": _first(listing, "coordinates.longitude", "longitude"),
        "parcel_id": _first(listing, "parcelId", "zpid"),
        "source": "zillapi",
    }


def sold_land(
    key: str,
    box: Iterable[float] = DUVAL_BBOX,
    days_on_zillow: str = "12m",
    max_items: int = 50,
    home_types: str = "lot",
) -> List[Dict[str, Any]]:
    """
    Recently-sold vacant land in the box, as normalized rows.

    days_on_zillow: 1|7|14|30|90|6m|12m|24m|36m. 12m matches the comping
    method's 12-month recency rule, so stale rows aren't paid for.
    max_items caps at 50 per sync call — and every returned row costs 1 credit.
    """
    w, s, e, n = box
    params = {
        "status": "sold",
        "bbox": "{},{},{},{}".format(w, s, e, n),
        "home_types": home_types,
        "days_on_zillow": days_on_zillow,
        "max_items": max_items,
    }
    payload = _get(params, key)
    return [_row(x) for x in _listings(payload)]


def write_csv(rows: List[Dict[str, Any]], path: str) -> int:
    """Write the comps CSV the rest of the pipeline already reads."""
    cols = ["address", "city", "state", "zip", "price", "acres", "sold_date", "type"]
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)
    return len(rows)


def main(argv: Optional[List[str]] = None) -> int:
    p = argparse.ArgumentParser(
        prog="python3 -m comping.sources.zillapi",
        description="Pull sold vacant-land comps from Zillapi into a comps CSV. "
                    "Every listing returned costs 1 credit.",
    )
    p.add_argument("--out", default=None,
                   help="write the comps CSV here (e.g. data/comps/duval-sold-land.csv)")
    p.add_argument("--probe", action="store_true",
                   help="ask for ONE listing (1 credit) and dump the raw JSON, to "
                        "confirm the response shape before spending the rest")
    p.add_argument("--max-items", type=int, default=50, help="up to 50 per call (default 50)")
    p.add_argument("--days", default="12m",
                   choices=("1", "7", "14", "30", "90", "6m", "12m", "24m", "36m"),
                   help="recency window (default 12m, matching the comping method)")
    p.add_argument("--home-types", default="lot",
                   help="comma-separated: house,condo,townhouse,multi_family,"
                        "manufactured,lot,apartment (default: lot)")
    p.add_argument("--bbox", default=None,
                   help="west,south,east,north (default: Duval County)")
    p.add_argument("--env", default=".env", help="path to the .env holding ZILLAPI_KEY")
    p.add_argument("--dry-run", action="store_true",
                   help="print the request that would be made and exit, spending nothing")
    args = p.parse_args(argv)

    box = DUVAL_BBOX
    if args.bbox:
        try:
            box = tuple(float(x) for x in args.bbox.split(","))  # type: ignore[assignment]
            if len(box) != 4:
                raise ValueError
        except ValueError:
            print("--bbox wants four numbers: west,south,east,north", file=sys.stderr)
            return 2

    if args.dry_run:
        w, s, e, n = box
        print("GET {}?status=sold&bbox={},{},{},{}&home_types={}&days_on_zillow={}&max_items={}"
              .format(BASE, w, s, e, n, args.home_types, args.days, args.max_items))
        print("would cost up to {} credit(s) (1 per listing returned)".format(args.max_items))
        return 0

    try:
        key = load_key(args.env)
    except ZillapiError as e:
        print(str(e), file=sys.stderr)
        return 2

    try:
        if args.probe:
            w, s, e, n = box
            payload = _get(
                {
                    "status": "sold",
                    "bbox": "{},{},{},{}".format(w, s, e, n),
                    "home_types": args.home_types,
                    "days_on_zillow": args.days,
                    "max_items": 1,
                },
                key,
            )
            print(json.dumps(payload, indent=2)[:4000])
            return 0

        rows = sold_land(
            key,
            box=box,
            days_on_zillow=args.days,
            max_items=args.max_items,
            home_types=args.home_types,
        )
    except ZillapiError as e:
        print(str(e), file=sys.stderr)
        return 1

    usable = [r for r in rows if r.get("price") and r.get("acres") and r.get("sold_date")]
    print("{} listing(s) returned, {} usable (price + acreage + sale date)."
          .format(len(rows), len(usable)), file=sys.stderr)
    if len(usable) < len(rows):
        print("  {} row(s) missing a required field — check the mapping with --probe."
              .format(len(rows) - len(usable)), file=sys.stderr)

    if args.out:
        n_written = write_csv(rows, args.out)
        print("wrote {} row(s) to {}".format(n_written, args.out), file=sys.stderr)
    else:
        json.dump(rows, sys.stdout, indent=2, default=str)
        print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
