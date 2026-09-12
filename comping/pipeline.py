"""
The run: CSV + subject -> Result.

Step order is the brief's, and it is load-bearing. Bulk sales collapse before
anything is measured, because a four-parcel package would otherwise vote four
times on the median. The floor class is pulled out before the band and radius
are applied, so a $3,900 wet-land sale is reported as the floor rather than
vanishing into "out of acreage band" — the reason it left the set is the
interesting part.
"""

from __future__ import annotations

from datetime import date
from typing import List, Optional, Sequence

from . import clean, filters, review, value
from .models import Comp, Result, SearchStage, Subject


def run(
    subject: Subject,
    comps: List[Comp],
    as_of: Optional[date] = None,
    geocoder=None,
    stages: Sequence[SearchStage] = filters.STAGES,
    min_comps: int = filters.MIN_COMPS,
    drop_bulk: bool = False,
    keep_unplaced: bool = True,
    offer_lo: float = value.OFFER_LO,
    offer_hi: float = value.OFFER_HI,
    extra_discarded: Optional[List[Comp]] = None,
) -> Result:
    as_of = as_of or date.today()

    # 1. one transaction, one vote
    clean.collapse_bulk_sales(comps, subject, drop_all=drop_bulk)

    # 2. things that aren't land trades at all
    clean.flag_non_land(comps, subject=subject)

    # 3. the Duval floor: out of the median, into the report
    floor = clean.flag_floor_class(comps, subject=subject)

    # 4. distances (geocoding as needed)
    live = [c for c in comps if c.kept]
    unplaced = filters.compute_distances(live, subject, geocoder=geocoder)
    if geocoder is not None:
        geocoder.save()

    # 5. the four rules, widening only as far as needed
    kept, stage, stage_idx = filters.search(
        comps, subject, stages=stages, min_comps=min_comps, keep_unplaced=keep_unplaced
    )

    unplaced_kept = sum(1 for c in kept if c.distance_mi is None)

    # 6. read the set
    diag = review.diagnose(kept)
    vals = value.valuations(kept, subject, diag)
    headline = value.pick_headline(vals, diag)
    med = value.median_per_acre(kept)
    level, notes = review.confidence(kept, diag, stage_idx, unplaced_kept)

    discarded = [c for c in comps if not c.kept and c.discard_reason != "floor_class"]
    if extra_discarded:
        discarded.extend(extra_discarded)
    discarded.sort(key=lambda c: (c.discard_reason or "", c.address))

    return Result(
        subject=subject,
        as_of=as_of,
        stage=stage,
        stage_index=stage_idx,
        kept=sorted(kept, key=lambda c: c.sold, reverse=True),
        discarded=discarded,
        floor_class=floor,
        median_per_acre=med,
        valuations=vals,
        headline=headline,
        diagnostics=diag,
        confidence=level,
        confidence_notes=notes,
        widened=stage_idx > 0,
    )
