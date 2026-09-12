"""
The four rules, and the ladder for when they leave you short.

From the method doc:

    distance   2-3 miles, 5 is the hard ceiling
    acreage    within +/-20%, widen to +/-30% / +/-50% only if the set is thin
    recency    sold within 12 months, 18 if nothing else fits
    count      3 minimum, always

Fewer than 3 in-band comps means the median isn't trustworthy. The doc gives the
widening order — acreage, then radius, then time — and the reason: widening time
last keeps the comps current. That order is encoded in STAGES and nowhere else,
so changing the policy is a one-line change.

One deliberate exception, inherited from the Woodland analysis. A comp whose
address won't geocode is NOT dropped for being out of radius: the candidate set
came out of a bounded search, so an unplaceable row is inside the box by
construction. Dropping it would silently move the median. It is kept and marked
approximate, and the confidence notes say so.

**That exception depends on its premise, so it is switchable.** "Inside the box
by construction" is only true when the CSV was pulled for this subject. Feed one
county-wide pool to many scattered parcels — which is what `triage` does — and an
unplaceable comp could be twenty miles away. Callers in that situation pass
`keep_unplaced=False` and unplaceable rows are dropped instead.
"""

from __future__ import annotations

from typing import List, Optional, Sequence, Tuple

from .models import Comp, SearchStage, Subject

# A comp at 12.3 months is not meaningfully staler than one at 11.9, but a hard
# cliff at 12.0 would drop the first and keep the second — and dropping it moves
# the median. The Woodland writeup keeps exactly such a comp and calls it "a
# marginal stretch", so that judgement is encoded here rather than left to
# whoever runs the tool: comps within RECENCY_GRACE of the window are kept and
# flagged, and the confidence notes name them.
#
# The acreage band gets no such grace: its widening is already explicit and
# stepped (±20% -> ±30% -> ±50%), so a second softening would double-count.
RECENCY_GRACE = 0.05

STAGES: Tuple[SearchStage, ...] = (
    SearchStage(0.20, 3.0, 12),
    SearchStage(0.30, 3.0, 12),
    SearchStage(0.50, 3.0, 12),
    SearchStage(0.50, 5.0, 12),
    SearchStage(0.50, 5.0, 18),
)

MIN_COMPS = 3


def acreage_band(subject_acres: float, pct: float) -> Tuple[float, float]:
    return subject_acres * (1 - pct), subject_acres * (1 + pct)


def apply_stage(
    comps: Sequence[Comp],
    subject: Subject,
    stage: SearchStage,
    record: bool = True,
    keep_unplaced: bool = True,
) -> List[Comp]:
    """
    Rows passing every rule at this rung. When `record` is set, failures are
    stamped with the reason — do that only on the stage you finally use, or the
    discard notes describe a search you didn't run.

    `keep_unplaced` controls the ungeocodable-comp exception; see the module
    docstring for when to turn it off.
    """
    lo, hi = acreage_band(subject.acres, stage.acre_pct)
    kept: List[Comp] = []
    for c in comps:
        if not c.kept:
            continue
        if not (lo <= c.acres <= hi):
            if record:
                c.discard(
                    "out_of_acreage_band",
                    "{:.3f} ac is outside the {:.3f}-{:.3f} ac band (±{:.0%})".format(
                        c.acres, lo, hi, stage.acre_pct
                    ),
                )
            continue
        if c.months_old is not None:
            limit = stage.months * (1 + RECENCY_GRACE)
            if c.months_old > limit:
                if record:
                    c.discard(
                        "too_old",
                        "sold {:.1f} months ago, past the {}-month window".format(
                            c.months_old, stage.months
                        ),
                    )
                continue
            if c.months_old > stage.months and record:
                c.flag("recency_stretch")
        if c.distance_mi is None:
            # Unknown distance — kept on purpose when the pool was built around
            # this subject, dropped when it wasn't. See the module docstring.
            if not keep_unplaced:
                if record:
                    c.discard(
                        "out_of_radius",
                        "could not be placed, and this comp pool is not specific to "
                        "this subject, so it cannot be assumed nearby",
                    )
                continue
        elif c.distance_mi > stage.radius_mi:
            if record:
                c.discard(
                    "out_of_radius",
                    "{:.2f} mi is past the {:g} mi ceiling".format(c.distance_mi, stage.radius_mi),
                )
            continue
        kept.append(c)
    return kept


def search(
    comps: Sequence[Comp],
    subject: Subject,
    stages: Sequence[SearchStage] = STAGES,
    min_comps: int = MIN_COMPS,
    keep_unplaced: bool = True,
) -> Tuple[List[Comp], SearchStage, int]:
    """
    Walk the ladder until a rung yields `min_comps`. Returns (kept, stage, index).

    If no rung reaches the minimum, the widest is used and the caller reports
    low confidence — a thin answer with its thinness stated beats no answer.
    """
    chosen_idx = len(stages) - 1
    for i, stage in enumerate(stages):
        if len(apply_stage(comps, subject, stage, record=False,
                           keep_unplaced=keep_unplaced)) >= min_comps:
            chosen_idx = i
            break
    stage = stages[chosen_idx]
    return (apply_stage(comps, subject, stage, record=True, keep_unplaced=keep_unplaced),
            stage, chosen_idx)


def compute_distances(comps: Sequence[Comp], subject: Subject, geocoder=None) -> int:
    """
    Fill in distance_mi for every row, geocoding as needed. Returns how many
    could not be placed.
    """
    from .geo import haversine_mi

    if subject.lat is None or subject.lon is None:
        for c in comps:
            c.distance_approx = True
        return len(list(comps))

    unplaced = 0
    for c in comps:
        if c.lat is None or c.lon is None:
            if geocoder is None:
                unplaced += 1
                c.distance_approx = True
                c.flag("distance_unknown")
                continue
            lat, lon, src, approx = geocoder.locate(c.address, c.city, c.state, c.zip)
            c.lat, c.lon, c.geocode_source = lat, lon, src
            if approx:
                c.distance_approx = True
                c.flag("distance_approximate")
        if c.lat is None or c.lon is None:
            unplaced += 1
            c.distance_approx = True
            c.flag("distance_unknown")
            continue
        c.distance_mi = round(haversine_mi(subject.lat, subject.lon, c.lat, c.lon), 2)
    return unplaced
