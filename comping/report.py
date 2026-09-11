"""
Output.

Three shapes, one content: text for the terminal, markdown for a Notion card or
the call brief, JSON for the app to consume when stage 4 wires this in.

The discarded table is not an appendix. The method doc spends as much space on
the rows it threw out as on the ones it kept, because "$8,500 for a quarter acre
on Robena" is the answer to "what is my swampy subject actually worth."
"""

from __future__ import annotations

import json
from dataclasses import asdict
from typing import Any, Dict, List, Optional, Sequence

from .models import Comp, Result
from .value import offer_band

# Flags that just restate a table column. Everything else is worth a line.
ROUTINE_FLAGS = {"distance_unknown", "distance_approximate"}

FLAG_LABEL = {
    "recency_stretch": "past the 12-month rule, inside the stretch",
    "acreage_mismatch": "ACREAGE DISAGREES WITH THE COUNTY",
    "price_outlier": "per-acre price far above the pack",
    "bulk_sale_representative": "stands in for a multi-parcel package — price carries a bulk discount",
    "multi_parcel_sale": "state roll flags this as a multi-parcel sale",
    "floor_class": "unbuildable/wet floor class",
    "dor_waste_land": "state use code says waste land / marsh / swamp",
    "from_fdor_roll": "from the state annual roll — check its age",
    "unverified_subparcel": "sub-parcel address; the county indexes only the base "
                            "number, so it could not be verified — check by hand",
}


def describe_flag(flag: str) -> str:
    if flag in FLAG_LABEL:
        return FLAG_LABEL[flag]
    if flag.startswith("county_use_"):
        return "county use code says {}".format(flag[len("county_use_"):].replace("_", " "))
    if flag.startswith("flood_"):
        return "FEMA flood zone {}".format(flag[len("flood_"):].replace("_", " "))
    if flag.startswith("unqualified_sale_"):
        return "state roll marks the sale unqualified (code {})".format(flag.rsplit("_", 1)[1])
    return flag.replace("_", " ")


REASON_LABEL = {
    "bulk_sale_member": "bulk sale",
    "not_vacant_land": "not vacant land",
    "floor_class": "floor class",
    "out_of_acreage_band": "acreage band",
    "out_of_radius": "too far",
    "too_old": "too old",
    "bad_row": "unusable row",
}


def _money(v: Optional[float]) -> str:
    return "-" if v is None else "${:,.0f}".format(v)


def _dist(c: Comp) -> str:
    if c.distance_mi is None:
        return "?"
    return "{:.2f}{}".format(c.distance_mi, "~" if c.distance_approx else "")


def _comp_rows(comps: Sequence[Comp]) -> List[List[str]]:
    return [
        [
            (c.address or "?")[:30],
            c.sold.isoformat(),
            "{:.1f}".format(c.months_old) if c.months_old is not None else "?",
            "{:.3f}".format(c.acres),
            _money(c.price),
            _money(c.price_per_acre),
            _dist(c),
        ]
        for c in comps
    ]


def _table(headers: Sequence[str], rows: Sequence[Sequence[str]], right: Sequence[int] = ()) -> str:
    if not rows:
        return "  (none)"
    widths = [len(h) for h in headers]
    for r in rows:
        for i, cell in enumerate(r):
            widths[i] = max(widths[i], len(str(cell)))

    def fmt(cells: Sequence[str]) -> str:
        out = []
        for i, cell in enumerate(cells):
            out.append(str(cell).rjust(widths[i]) if i in right else str(cell).ljust(widths[i]))
        return "  " + "  ".join(out).rstrip()

    sep = "  " + "  ".join("-" * w for w in widths)
    return "\n".join([fmt(headers), sep] + [fmt(r) for r in rows])


def render_text(result: Result, include_review: bool = True) -> str:
    s, d = result.subject, result.diagnostics
    L: List[str] = []
    add = L.append

    add("=" * 78)
    add("COMP ANALYSIS  ·  {}".format(s.address))
    add("{:.3f} acres · {}{} · as of {}".format(
        s.acres, s.city or "?", ", " + s.zip if s.zip else "", result.as_of.isoformat()
    ))
    if s.lat is not None and s.lon is not None:
        add("subject at {:.6f}, {:.6f}".format(s.lat, s.lon))
    if s.notes:
        add("note: {}".format(s.notes))
    add("=" * 78)
    add("")
    lo, hi = result.stage.acre_pct, result.stage
    add("SEARCH   {}   (rung {} of {})".format(
        result.stage.label, result.stage_index + 1, 5))
    band_lo = s.acres * (1 - result.stage.acre_pct)
    band_hi = s.acres * (1 + result.stage.acre_pct)
    add("         acreage band {:.3f} - {:.3f} ac".format(band_lo, band_hi))
    add("")

    add("COMPS IN BAND ({})".format(len(result.kept)))
    add(_table(
        ["Address", "Sold", "Mo", "Acres", "Price", "$/acre", "Dist"],
        _comp_rows(result.kept),
        right={2, 3, 4, 5, 6},
    ))
    add("")

    noted = [
        (c, [f for f in c.flags if f not in ROUTINE_FLAGS])
        for c in result.kept
    ]
    noted = [(c, fs) for c, fs in noted if fs]
    if noted:
        add("FLAGS ON KEPT COMPS")
        for c, fs in noted:
            add("  {} — {}".format(c.address or "?", "; ".join(describe_flag(f) for f in fs)))
            if c.discard_note:
                add("      {}".format(c.discard_note))
        add("")

    if result.median_per_acre:
        add("MEDIAN  {} / acre".format(_money(result.median_per_acre)))
        add("")

    if result.valuations:
        rows = []
        for v in result.valuations:
            olo, ohi = offer_band(v.value)
            rows.append([
                ("* " if v is result.headline else "  ") + v.method,
                _money(v.per_acre) if v.per_acre else "-",
                _money(v.value),
                "{} - {}".format(_money(olo), _money(ohi)),
            ])
        add("VALUATION")
        add(_table(["Method", "$/acre", "Value", "Offer 40-60%"], rows, right={1, 2, 3}))
        add("")

    if result.headline:
        olo, ohi = offer_band(result.headline.value)
        add("-" * 78)
        add("READ     {}  market value".format(_money(result.headline.value)))
        add("OFFER    {} - {}".format(_money(olo), _money(ohi)))
        add("         via {} ({})".format(result.headline.method, result.headline.basis))
        add("-" * 78)
        add("")

    add("INTERPRETATION")
    stats = []
    if d.size_r2 is not None:
        stats.append("size r2 {:.2f}".format(d.size_r2))
    if d.recency_r2 is not None:
        stats.append("date r2 {:.2f}".format(d.recency_r2))
    if d.spread_ratio:
        stats.append("spread {:.2f}x".format(d.spread_ratio))
    if d.price_trend_pct is not None:
        stats.append("trend {:+.0f}%".format(d.price_trend_pct))
    if stats:
        add("  [{}]".format("  ·  ".join(stats)))
    for n in d.notes:
        add("  - {}".format(n))
    if not d.notes:
        add("  (too few comps to say anything about the shape of this market)")
    add("")

    add("CONFIDENCE  {}".format(result.confidence.upper()))
    for n in result.confidence_notes:
        add("  - {}".format(n))
    add("")

    if result.floor_class:
        add("FLOOR CLASS — excluded from the median, reported because it matters ({})".format(
            len(result.floor_class)))
        add("  This is what unbuildable, landlocked or wet Duval land actually trades for.")
        add("  If the subject is swampy, this is the comp set, not the noise.")
        add(_table(
            ["Address", "Sold", "Mo", "Acres", "Price", "$/acre", "Dist"],
            _comp_rows(result.floor_class),
            right={2, 3, 4, 5, 6},
        ))
        add("")

    if result.discarded:
        add("DISCARDED ({})".format(len(result.discarded)))
        rows = []
        for c in result.discarded:
            rows.append([
                (c.address or "?")[:30],
                REASON_LABEL.get(c.discard_reason or "", c.discard_reason or "?"),
                _money(c.price_per_acre) if c.price_per_acre else "-",
                c.discard_note,
            ])
        add(_table(["Address", "Reason", "$/acre", "Why it matters"], rows, right={2}))
        add("")

    if include_review and result.review:
        add("REVIEW")
        for para in result.review.split("\n"):
            add("  " + para if para.strip() else "")
        add("")

    add("Sanity-check acreage and sale price against the Duval County Property")
    add("Appraiser before making any offer. This tool does not replace that gate.")
    return "\n".join(L)


def render_markdown(result: Result) -> str:
    s, d = result.subject, result.diagnostics
    L: List[str] = []
    add = L.append

    add("# Comp analysis — {}".format(s.address))
    add("")
    add("**Subject:** {:.3f} acres · {}{}".format(
        s.acres, s.city or "?", " " + s.zip if s.zip else ""))
    if s.lat is not None and s.lon is not None:
        add("· `{:.6f}, {:.6f}`".format(s.lat, s.lon))
    add("")
    add("**Search:** vacant land · {} · as of {}".format(result.stage.label, result.as_of.isoformat()))
    add("")

    if result.headline:
        olo, ohi = offer_band(result.headline.value)
        add("> **Market value {}** — offer **{} – {}**".format(
            _money(result.headline.value), _money(olo), _money(ohi)))
        add("> via {} · confidence **{}**".format(result.headline.method, result.confidence))
        add("")

    add("## Comp set ({})".format(len(result.kept)))
    add("")
    add("| Comp | Sold | Age | Acres | Price | $/acre | Dist |")
    add("|---|---|---:|---:|---:|---:|---:|")
    for c in result.kept:
        add("| {} | {} | {} mo | {:.3f} | {} | {} | {} |".format(
            c.address or "?", c.sold.isoformat(),
            "{:.1f}".format(c.months_old) if c.months_old is not None else "?",
            c.acres, _money(c.price), _money(c.price_per_acre), _dist(c)))
    add("")

    noted = [(c, [f for f in c.flags if f not in ROUTINE_FLAGS]) for c in result.kept]
    noted = [(c, fs) for c, fs in noted if fs]
    if noted:
        add("### Flags on kept comps")
        add("")
        for c, fs in noted:
            add("- **{}** — {}{}".format(
                c.address or "?", "; ".join(describe_flag(f) for f in fs),
                " ({})".format(c.discard_note) if c.discard_note else ""))
        add("")

    if result.valuations:
        add("## Valuation")
        add("")
        add("| Method | $/acre | Value | Offer 40–60% |")
        add("|---|---:|---:|---:|")
        for v in result.valuations:
            olo, ohi = offer_band(v.value)
            mark = "**" if v is result.headline else ""
            add("| {}{}{} | {} | {}{}{} | {} – {} |".format(
                mark, v.method, mark, _money(v.per_acre) if v.per_acre else "—",
                mark, _money(v.value), mark, _money(olo), _money(ohi)))
        add("")

    add("## Interpretation")
    add("")
    for n in d.notes:
        add("- {}".format(n))
    add("")
    add("## Confidence — {}".format(result.confidence))
    add("")
    for n in result.confidence_notes:
        add("- {}".format(n))
    add("")

    if result.floor_class:
        add("## Floor class — excluded from the median, reported anyway")
        add("")
        add("What unbuildable, landlocked or wet Duval land actually trades for.")
        add("")
        add("| Comp | Sold | Acres | Price | $/acre |")
        add("|---|---|---:|---:|---:|")
        for c in result.floor_class:
            add("| {} | {} | {:.3f} | {} | {} |".format(
                c.address or "?", c.sold.isoformat(), c.acres,
                _money(c.price), _money(c.price_per_acre)))
        add("")

    if result.discarded:
        add("## Discarded, and why")
        add("")
        for c in result.discarded:
            add("- **{}** — {} ({}){}".format(
                c.address or "?", c.discard_note or REASON_LABEL.get(c.discard_reason or "", "?"),
                _money(c.price_per_acre) if c.price_per_acre else "no $/acre",
                ""))
        add("")

    if result.review:
        add("## Review")
        add("")
        add(result.review)
        add("")

    add("---")
    add("*Sanity-check acreage and sale price against the Duval County Property "
        "Appraiser before making any offer.*")
    return "\n".join(L)


def _comp_dict(c: Comp) -> Dict[str, Any]:
    d = asdict(c)
    d["sold"] = c.sold.isoformat()
    d["price_per_acre"] = c.price_per_acre
    return d


def render_json(result: Result) -> str:
    payload = {
        "subject": asdict(result.subject),
        "as_of": result.as_of.isoformat(),
        "search": {
            "acre_pct": result.stage.acre_pct,
            "radius_mi": result.stage.radius_mi,
            "months": result.stage.months,
            "rung": result.stage_index + 1,
            "widened": result.widened,
        },
        "median_per_acre": result.median_per_acre,
        "headline": (
            {
                "method": result.headline.method,
                "value": result.headline.value,
                "offer_low": offer_band(result.headline.value)[0],
                "offer_high": offer_band(result.headline.value)[1],
            }
            if result.headline
            else None
        ),
        "valuations": [
            dict(asdict(v), offer_low=offer_band(v.value)[0], offer_high=offer_band(v.value)[1])
            for v in result.valuations
        ],
        "diagnostics": asdict(result.diagnostics),
        "confidence": result.confidence,
        "confidence_notes": result.confidence_notes,
        "comps": [_comp_dict(c) for c in result.kept],
        "floor_class": [_comp_dict(c) for c in result.floor_class],
        "discarded": [_comp_dict(c) for c in result.discarded],
        "review": result.review,
    }
    return json.dumps(payload, indent=2)
