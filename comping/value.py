"""
Comps -> a number -> an offer band.

The headline method is the doc's: median $/acre x subject acreage, offer at
40-60%. But the Woodland analysis found something the median can't express —
in the quarter-acre band, Duval buyers pay for *a lot*, not for acreage. Two
sales at $45,000 flat, 0.25 and 0.29 acres, sixteen percent apart in size and
zero apart in price. Dividing by acres there injects noise that isn't in the
market, and averaging a year of a rising market understates today.

So this module computes several reads and lets the report show them side by
side. Three independent reads landing on the same number is the actual signal,
and it's what the Woodland writeup used to justify $45,000 over the $39,259 the
median alone produced.

Which read becomes the headline is chosen by `pick_headline` on evidence, not
by preference.
"""

from __future__ import annotations

from typing import List, Optional, Sequence

from .clean import median
from .models import Comp, Diagnostics, Subject, Valuation

OFFER_LO = 0.40
OFFER_HI = 0.60


def median_per_acre(comps: Sequence[Comp]) -> Optional[float]:
    return median([c.price_per_acre for c in comps if c.price_per_acre])


def _by_date_desc(comps: Sequence[Comp]) -> List[Comp]:
    return sorted(comps, key=lambda c: (c.sold, c.address), reverse=True)


def valuations(comps: Sequence[Comp], subject: Subject, diag: Diagnostics) -> List[Valuation]:
    """Every defensible read of this comp set, best-supported first."""
    out: List[Valuation] = []
    if not comps:
        return out

    med = median_per_acre(comps)
    if med:
        out.append(
            Valuation(
                "Median $/acre, all {}".format(len(comps)),
                med,
                med * subject.acres,
                "{} comps".format(len(comps)),
            )
        )

    newest = _by_date_desc(comps)
    if len(newest) >= 2:
        pair = newest[:2]
        ppa = [c.price_per_acre for c in pair if c.price_per_acre]
        if ppa:
            m2 = sum(ppa) / len(ppa)
            out.append(
                Valuation(
                    "Two freshest ($/acre)",
                    m2,
                    m2 * subject.acres,
                    "{} and {}".format(pair[0].sold.isoformat(), pair[1].sold.isoformat()),
                )
            )
        # The flat-lot read. Only meaningful where size doesn't explain price;
        # pick_headline is what decides whether it leads.
        flat = median([c.price for c in pair])
        if flat:
            out.append(
                Valuation(
                    "Flat lot price, recent pair",
                    None,
                    flat,
                    "{} and {} sold at ${:,.0f} / ${:,.0f}".format(
                        pair[0].address or "?", pair[1].address or "?", pair[0].price, pair[1].price
                    ),
                )
            )

    placed = [c for c in comps if c.distance_mi is not None]
    if placed:
        nearest = min(placed, key=lambda c: c.distance_mi)
        if nearest.price_per_acre:
            out.append(
                Valuation(
                    "Closest comp only",
                    nearest.price_per_acre,
                    nearest.price_per_acre * subject.acres,
                    "{} at {:.2f} mi".format(nearest.address or "?", nearest.distance_mi),
                )
            )
    return out


def pick_headline(vals: Sequence[Valuation], diag: Diagnostics) -> Optional[Valuation]:
    """
    Choose the read to lead with.

    Default is the median — it is the doc's method and the conservative answer.
    The flat-lot read takes over only when the set actually earns it: acreage
    fails to explain price (low r2) while sale date does (high r2). That is the
    Woodland condition, and stating it as a rule keeps the call off vibes.
    """
    if not vals:
        return None
    by_method = {v.method.split(",")[0].split(" (")[0]: v for v in vals}
    if diag.lot_priced:
        for key in ("Flat lot price", "Two freshest"):
            for m, v in by_method.items():
                if m.startswith(key):
                    return v
    return vals[0]


def offer_band(value: float, lo: float = OFFER_LO, hi: float = OFFER_HI):
    return value * lo, value * hi
