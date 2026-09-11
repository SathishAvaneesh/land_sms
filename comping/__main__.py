"""
CLI:  python -m comping subject.json comps.csv

The subject JSON needs `address` and `acres`; `lat`/`lon` are used if present
and geocoded if not. Everything else is optional.

    {"address": "13752 Woodland Ave", "acres": 0.253,
     "city": "Jacksonville", "zip": "32218",
     "lat": 30.486885, "lon": -81.626695}
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime
from typing import List, Optional

from . import clean, filters, value
from .geo import DEFAULT_CACHE, Geocoder
from .models import Comp, Subject
from .pipeline import run
from .report import render_json, render_markdown, render_text


def _date(s: str) -> date:
    try:
        return datetime.strptime(s, "%Y-%m-%d").date()
    except ValueError:
        raise argparse.ArgumentTypeError("dates must be YYYY-MM-DD, got {!r}".format(s))


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m comping",
        description="Comp a Duval County vacant-land parcel from a CSV of sales.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    p.add_argument("subject", help="subject parcel JSON")
    p.add_argument("comps", help="comps CSV (address, price, acres, sold_date, ...)")
    p.add_argument("--as-of", type=_date, default=None,
                   help="valuation date (default: today) — sets every comp's age")
    p.add_argument("-f", "--format", choices=("text", "markdown", "json"), default="text")
    p.add_argument("-o", "--out", help="write to a file instead of stdout")
    p.add_argument("--offline", action="store_true",
                   help="no network: use cached geocodes only, keep unplaceable rows")
    p.add_argument("--no-coj", action="store_true",
                   help="skip the county parcel-layer geocoding fallback")
    p.add_argument("--cache", default=str(DEFAULT_CACHE), help="geocode cache path")
    p.add_argument("--min-comps", type=int, default=filters.MIN_COMPS,
                   help="minimum comps before widening stops (default 3)")
    p.add_argument("--drop-bulk", action="store_true",
                   help="drop bulk packages entirely instead of keeping one representative")
    p.add_argument("--offer", default="40,60", metavar="LO,HI",
                   help="offer band as percentages of value (default 40,60)")
    p.add_argument("--fdor", action="store_true",
                   help="supplement the CSV with free county sale records from the Florida "
                        "cadastral layer (see docs/arcgis-findings.md — that source lags a "
                        "year or more, and every added row is flagged)")
    p.add_argument("--fdor-radius", type=float, default=3.0, metavar="MI",
                   help="search radius for --fdor (default 3)")
    p.add_argument("--verify", action="store_true",
                   help="check each comp's acreage and use code against the county layer")
    p.add_argument("--review", action="store_true",
                   help="run the optional model interpretation pass (needs LLM_BACKEND)")
    return p


def _load_subject(path: str) -> Subject:
    with open(path, encoding="utf-8") as fh:
        return Subject.from_dict(json.load(fh))


def _locate_subject(subject: Subject, geocoder: Optional[Geocoder]) -> None:
    if subject.lat is not None and subject.lon is not None or geocoder is None:
        return
    lat, lon, src, approx = geocoder.locate(subject.address, subject.city, subject.state, subject.zip or "")
    if lat is None:
        print("warning: could not geocode the subject; every distance will be unknown.",
              file=sys.stderr)
        return
    subject.lat, subject.lon = lat, lon
    if approx:
        print("warning: subject placed on a street centroid ({}); distances approximate.".format(src),
              file=sys.stderr)


def _fdor_comps(subject: Subject, radius_mi: float, as_of: date, have: int) -> List[Comp]:
    """
    Pull free sale records from the statewide cadastral layer.

    Qualified (arm's-length) sales only, deliberately. The unqualified rows —
    bulk packages, family transfers, tax deeds — are not market trades, and
    letting a few hundred of them into the candidate pool does real damage: they
    drag the reference median around badly enough that the outlier and
    floor-class tests stop working on the CSV comps. In the Woodland box that is
    243 rows down to 28.

    Every surviving row is tagged `source=fdor` and flagged, because this source
    is an annual roll: it is normally a year or more behind, which is past the
    12-month rule.
    """
    from .clean import load_rows
    from .sources import fdor
    from .sources._arcgis import ArcGISError

    if subject.lat is None or subject.lon is None:
        print("--fdor needs subject coordinates; skipping.", file=sys.stderr)
        return []
    try:
        rows = fdor.vacant_sales_near(
            subject.lat, subject.lon, radius_mi=radius_mi, qualified_only=True
        )
    except ArcGISError as e:
        print("--fdor lookup failed ({}); continuing with the CSV alone.".format(e), file=sys.stderr)
        return []

    comps = load_rows(rows, as_of=as_of)
    for c in comps:
        c.flag("from_fdor_roll")
    newest = max((c.sold for c in comps), default=None)
    print("--fdor added {} qualified sale(s) within {:g} mi; newest is {}. "
          "That source is an annual roll - check the age before trusting it.".format(
              len(comps), radius_mi, newest.isoformat() if newest else "n/a"),
          file=sys.stderr)
    return comps


def _verify(comps: List[Comp]) -> None:
    """Cross-check each comp against the county parcel layer."""
    from .sources import coj
    from .sources._arcgis import ArcGISError

    for c in comps:
        try:
            rec = coj.verify_address(c.address)
        except (ArcGISError, ValueError):
            continue
        if not rec:
            continue
        if not rec.get("exact"):
            # A sub-parcel address ('104-1'): the county matched the base number,
            # which is a different parcel. Say so; do not report a discrepancy
            # that is really an address-matching artifact.
            c.flag("unverified_subparcel")
            continue
        county_acres = rec.get("acres")
        if county_acres and c.acres:
            drift = abs(county_acres - c.acres) / c.acres
            if drift > 0.10:
                c.flag("acreage_mismatch")
                c.discard_note = (c.discard_note + " ").strip() + (
                    "county says {:.3f} ac, CSV says {:.3f} ac ({:.0%} off)".format(
                        county_acres, c.acres, drift)
                )
        # Surface the county's use description whenever it is not plain vacant
        # residential. "Mobile Home" means the comp is improved; "Vacant Comm"
        # means it is vacant but commercial — still a land trade, but not
        # necessarily a comp for a residential lot. Both are the operator's call.
        desc = (rec.get("use_desc") or "").strip()
        if not rec.get("is_vacant") or "VACANT RES" not in desc.upper():
            c.flag("county_use_{}".format((desc or "?").replace(" ", "_")[:24]))
        fz = (rec.get("flood_zone") or "").upper()
        if fz and "NOT IN" not in fz:
            c.flag("flood_{}".format(fz.replace(" ", "_")[:20]))


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)

    try:
        lo_s, hi_s = args.offer.split(",")
        offer_lo, offer_hi = float(lo_s) / 100.0, float(hi_s) / 100.0
    except ValueError:
        print("--offer wants two percentages, e.g. 40,60", file=sys.stderr)
        return 2

    try:
        subject = _load_subject(args.subject)
    except (OSError, ValueError, json.JSONDecodeError) as e:
        print("subject: {}".format(e), file=sys.stderr)
        return 2

    as_of = args.as_of or date.today()
    try:
        comps, bad = clean.load_csv(args.comps, as_of=as_of)
    except (OSError, clean.CompDataError) as e:
        print("comps: {}".format(e), file=sys.stderr)
        return 2

    if not comps:
        print("no usable comps in {} ({} unusable row(s))".format(args.comps, len(bad)),
              file=sys.stderr)
        return 1

    geocoder = Geocoder(
        cache_path=args.cache,
        allow_network=not args.offline,
        use_coj=not args.no_coj,
    )
    _locate_subject(subject, geocoder)

    if args.fdor and not args.offline:
        comps.extend(_fdor_comps(subject, args.fdor_radius, as_of, len(comps)))

    if args.verify and not args.offline:
        _verify(comps)

    result = run(
        subject, comps,
        as_of=as_of,
        geocoder=geocoder,
        min_comps=args.min_comps,
        drop_bulk=args.drop_bulk,
        offer_lo=offer_lo,
        offer_hi=offer_hi,
        extra_discarded=bad,
    )

    if args.review:
        from .review import model_review
        try:
            result.review = model_review(result)
        except Exception as e:  # a failed review must not lose the analysis
            print("review pass failed ({}); reporting without it.".format(e), file=sys.stderr)
        if result.review is None:
            print("no LLM backend configured (set LLM_BACKEND + key); "
                  "reporting the deterministic interpretation only.", file=sys.stderr)

    text = {"text": render_text, "markdown": render_markdown, "json": render_json}[args.format](result)

    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
        print("wrote {}".format(args.out), file=sys.stderr)
    else:
        print(text)

    return 0 if len(result.kept) >= args.min_comps else 1


if __name__ == "__main__":
    sys.exit(main())
