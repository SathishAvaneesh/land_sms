"""
Interpretation — the part that turns a table into a read.

The brief asks for "a model review pass [that] writes the interpretation
(trend, does size actually explain price, suspect comps)." Two layers, and the
order matters:

  1. DETERMINISTIC DIAGNOSTICS. Every question the brief names is a statistic,
     not a judgement call. "Does size actually explain price?" is r-squared of
     price against acreage. On the Woodland set that comes out at exactly 0.00
     while date explains 0.92 — which is precisely the writeup's finding, and it
     costs nothing and never drifts.

  2. AN OPTIONAL MODEL PASS that writes prose over those numbers. Off by
     default: the diagnostics already carry the finding, the budget is small,
     and a model asked to interpret five rows will invent a story about them.
     When it does run it is handed the computed statistics and told to explain
     them, never to compute anything.
"""

from __future__ import annotations

from typing import List, Optional, Sequence, Tuple

from .models import Comp, Diagnostics, Result, Subject

SIZE_R2_WEAK = 0.25    # below this, acreage does not explain price
DATE_R2_STRONG = 0.50  # above this, sale date does


def _r2(xs: Sequence[float], ys: Sequence[float]) -> Optional[float]:
    """Squared Pearson correlation. None when a series has no variance."""
    n = len(xs)
    if n < 3 or n != len(ys):
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    if sxx <= 0 or syy <= 0:
        return None
    r = sxy / ((sxx ** 0.5) * (syy ** 0.5))
    return round(r * r, 3)


def diagnose(comps: Sequence[Comp]) -> Diagnostics:
    d = Diagnostics(n=len(comps))
    if not comps:
        return d

    ppa = [c.price_per_acre for c in comps if c.price_per_acre]
    if ppa:
        lo, hi = min(ppa), max(ppa)
        if lo > 0:
            d.spread_ratio = round(hi / lo, 2)

    by_date = sorted(comps, key=lambda c: c.sold)
    d.prices_in_date_order = [c.price for c in by_date]

    acres = [c.acres for c in comps]
    prices = [c.price for c in comps]
    d.size_r2 = _r2(acres, prices)

    months = [c.months_old for c in comps if c.months_old is not None]
    if len(months) == len(comps):
        # Negative slope expected: older sales are cheaper in a rising market.
        d.recency_r2 = _r2(months, prices)

    if len(d.prices_in_date_order) >= 2:
        first, last = d.prices_in_date_order[0], d.prices_in_date_order[-1]
        if first > 0:
            d.price_trend_pct = round((last - first) / first * 100, 1)
        d.monotonic_by_date = all(
            b >= a for a, b in zip(d.prices_in_date_order, d.prices_in_date_order[1:])
        )

    d.lot_priced = bool(
        d.size_r2 is not None
        and d.recency_r2 is not None
        and d.size_r2 < SIZE_R2_WEAK
        and d.recency_r2 > DATE_R2_STRONG
    )

    # Plain-language notes. These are the report's interpretation when no model
    # runs, so they have to stand on their own.
    if d.size_r2 is not None:
        if d.size_r2 < SIZE_R2_WEAK:
            d.notes.append(
                "Size explains almost nothing: acreage accounts for {:.0%} of the price "
                "variation across these comps. Within this band buyers are paying for a "
                "lot, not for acres, so the $/acre median carries noise the market "
                "doesn't have.".format(d.size_r2)
            )
        else:
            d.notes.append(
                "Acreage explains {:.0%} of price variation here, so the $/acre median "
                "is doing real work.".format(d.size_r2)
            )
    if d.recency_r2 is not None and d.recency_r2 > DATE_R2_STRONG:
        direction = "rising" if (d.price_trend_pct or 0) > 0 else "falling"
        d.notes.append(
            "Date explains most of it: {:.0%} of the variation tracks sale date, prices "
            "{} {:+.0f}% from the oldest comp to the newest. A $/acre median blends "
            "year-old prices into a {} market and will {}state today.".format(
                d.recency_r2, direction, d.price_trend_pct or 0, direction,
                "under" if direction == "rising" else "over",
            )
        )
    if d.monotonic_by_date and len(d.prices_in_date_order) >= 3:
        d.notes.append(
            "Prices in date order are monotonic: {}. That is a trend, not scatter.".format(
                " -> ".join("${:,.0f}".format(p) for p in d.prices_in_date_order)
            )
        )
    if d.spread_ratio and d.spread_ratio > 3.0:
        d.notes.append(
            "Wide spread ({:.2f}x between cheapest and dearest $/acre) — the set is "
            "probably mixing two different kinds of parcel.".format(d.spread_ratio)
        )
    return d


def confidence(
    kept: Sequence[Comp], diag: Diagnostics, stage_index: int, unplaced: int
) -> Tuple[str, List[str]]:
    """(level, notes). Deliberately harsh: a thin set should say so."""
    notes: List[str] = []
    n = len(kept)

    if n >= 5 and (diag.spread_ratio or 99) <= 2.0 and stage_index == 0:
        level = "good"
    elif n >= 3 and (diag.spread_ratio or 99) <= 3.0 and stage_index <= 2:
        level = "fair"
    else:
        level = "weak"

    if n < 3:
        level = "weak"
        notes.append(
            "Only {} comp(s) after widening every rule to the limit. The median is not "
            "trustworthy at this count — treat the number as a placeholder and pull more "
            "sales before making an offer.".format(n)
        )
    if stage_index > 0:
        notes.append(
            "The ±20% / 3 mi / 12 mo search came up short; the rules were widened {} "
            "rung(s) to reach {} comps.".format(stage_index, n)
        )
    if diag.spread_ratio:
        notes.append("{:.2f}x spread between the cheapest and dearest $/acre.".format(diag.spread_ratio))
    if unplaced:
        notes.append(
            "{} comp(s) could not be geocoded, so their distances are unknown. They are "
            "kept because the candidate set came from a bounded search — they are inside "
            "the box by construction — but they are not distance-verified.".format(unplaced)
        )
    approx = [c for c in kept if c.distance_approx and c.distance_mi is not None]
    if approx:
        notes.append("{} comp(s) placed on a street centroid; distances approximate.".format(len(approx)))
    stale = [c for c in kept if (c.months_old or 0) > 12]
    if stale:
        notes.append(
            "{} comp(s) past 12 months ({}) — inside the 18-month stretch, not the rule.".format(
                len(stale), ", ".join("{} at {:.1f} mo".format(c.address or "?", c.months_old) for c in stale)
            )
        )
    return level, notes


# ------------------------------------------------------- optional model pass

REVIEW_SYSTEM = """You are reviewing a completed land-comping analysis for a \
wholesaler in Duval County, Florida.

Every number in the brief below was computed deterministically. Do not \
recompute, re-derive, or contradict them, and do not introduce any number that \
is not already there.

Write 3-5 short paragraphs covering, in order:
  1. What the comp set says about this market right now.
  2. Whether size or sale date explains the prices, and what that means for \
     whether the $/acre median is the right read.
  3. Any comp you would treat as suspect, and why.
  4. What would change your mind — the specific thing worth checking before \
     an offer goes out.

Be concrete and terse. No preamble, no bullet lists, no restating the table. \
Never suggest a specific offer number beyond the computed band."""


def build_review_brief(result: "Result") -> str:
    """The deterministic facts, formatted for the model. No opinions."""
    from .report import render_text

    return render_text(result, include_review=False)


def model_review(result: "Result", backend: Optional[str] = None) -> Optional[str]:
    """
    Run the optional prose pass. Returns None if no backend is configured — the
    report is complete without it by design.
    """
    import os

    backend = backend or os.environ.get("LLM_BACKEND", "")
    brief = build_review_brief(result)

    if backend == "anthropic":
        try:
            import anthropic
        except ImportError:
            return None
        key = os.environ.get("ANTHROPIC_API_KEY")
        if not key:
            return None
        client = anthropic.Anthropic(api_key=key)
        resp = client.messages.create(
            model=os.environ.get("ANTHROPIC_MODEL", "claude-haiku-4-5-20251001"),
            max_tokens=900,
            system=REVIEW_SYSTEM,
            messages=[{"role": "user", "content": brief}],
        )
        return "".join(b.text for b in resp.content if getattr(b, "type", "") == "text").strip()

    if backend == "hf":
        try:
            from openai import OpenAI
        except ImportError:
            return None
        key = os.environ.get("HF_TOKEN")
        if not key:
            return None
        client = OpenAI(base_url="https://router.huggingface.co/v1", api_key=key)
        completion = client.chat.completions.create(
            model=os.environ.get("HF_MODEL", "zai-org/GLM-5.2:novita"),
            messages=[
                {"role": "system", "content": REVIEW_SYSTEM},
                {"role": "user", "content": brief},
            ],
            temperature=0.3,
            max_tokens=900,
        )
        return (completion.choices[0].message.content or "").strip()

    return None
