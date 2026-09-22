"""
Deal priority — computed in code, NOT by the model.

The LLM is good at reading a conversation. It is not good at consistently pricing
a deal, and you don't want the number that decides which sellers you call to drift
with model temperature. So: the model extracts facts, this module scores them.
Deterministic, auditable, tunable.

Spread dominates, because in wholesaling the fee IS the spread.
"""

import math
import re
from typing import Optional

from .schema import Extracted


def _has_word(text: str, *words: str) -> bool:
    """
    Whole-word/phrase match, not substring. Plain `"paid" in text` also matches
    inside "unpaid"; `"connected"` matches inside "disconnected"; `"available"`
    matches inside "unavailable"; `"direct"`/"paved" match inside "indirect"/
    "unpaved"; `"clear"` matches inside "unclear"; and bare `"no"` matches
    inside "not"/"know"/"now". Each of those is a negation-prefix flipping a
    negative signal into a false positive on the opposite word. Sellers text
    exactly these phrasings ("taxes are unpaid", "not sure", "utilities
    disconnected"), so this isn't a corner case.
    """
    return any(re.search(rf"\b{re.escape(w)}\b", text) for w in words)


WEIGHTS = {
    "spread": 0.45,
    "access": 0.15,
    "usable": 0.10,
    "utilities": 0.08,
    "title": 0.07,
    "motivation": 0.10,
    "buildable": 0.05,
}


def _spread_score(asking: Optional[float], est_value: Optional[float]) -> float:
    if not asking or not est_value or est_value <= 0:
        return 0.3  # unknown — neutral, and we flag "needs valuation" in the digest
    spread = (est_value - asking) / est_value
    if spread >= 0.60:
        return 1.0
    if spread >= 0.40:
        return 0.7
    if spread >= 0.25:
        return 0.4
    return 0.1


def _access_score(road_access: Optional[str]) -> float:
    t = (road_access or "").lower()
    if not t:
        return 0.5
    if any(w in t for w in ("landlocked", "no access", "no road")):
        return 0.1
    if "easement" in t or "legal only" in t:
        return 0.6
    if _has_word(t, "paved", "yes", "direct") or "road frontage" in t or "county road" in t:
        return 1.0
    return 0.5


def _usable_score(wetlands: Optional[str]) -> float:
    t = (wetlands or "").lower()
    if not t:
        return 0.6
    if any(w in t for w in ("mostly wet", "all wetland", "floodway", "unbuildable")):
        return 0.1
    if any(w in t for w in ("partial", "some wetland", "flood zone")):
        return 0.5
    if _has_word(t, "no", "dry", "none") or "high and dry" in t:
        return 1.0
    return 0.6


def _utilities_score(utilities: Optional[str]) -> float:
    t = (utilities or "").lower()
    if not t:
        return 0.5
    if _has_word(t, "connected", "available") or "at road" in t or "at the street" in t:
        return 1.0
    if "nearby" in t or "close" in t:
        return 0.6
    if _has_word(t, "none") or "no utilities" in t or "off grid" in t:
        return 0.3
    return 0.5


def _title_score(back_taxes: Optional[str]) -> float:
    t = (back_taxes or "").lower()
    if not t:
        return 0.6
    if _has_word(t, "none", "no", "current", "paid", "clear"):
        return 1.0
    nums = [float(n.replace(",", "")) for n in re.findall(r"[\d,]+(?:\.\d+)?", t)]
    owed = max(nums) if nums else None
    if owed is not None:
        return 0.6 if owed < 5000 else 0.2
    if any(w in t for w in ("lien", "mortgage", "judgment", "behind")):
        return 0.3
    return 0.6


def deal_priority(
    extracted: Extracted,
    likelihood_to_sell: int,
    est_value: Optional[float] = None,
    buildable: Optional[bool] = None,
) -> int:
    """Returns 1-5. 5 = call this person first."""
    raw = (
        WEIGHTS["spread"] * _spread_score(extracted.asking_price, est_value)
        + WEIGHTS["access"] * _access_score(extracted.road_access)
        + WEIGHTS["usable"] * _usable_score(extracted.wetlands_or_flood)
        + WEIGHTS["utilities"] * _utilities_score(extracted.utilities)
        + WEIGHTS["title"] * _title_score(extracted.back_taxes_or_liens)
        + WEIGHTS["motivation"] * (likelihood_to_sell / 5.0)
        + WEIGHTS["buildable"] * (1.0 if buildable else 0.4 if buildable is None else 0.4)
    )
    return max(1, min(5, math.ceil(raw * 5)))


def needs_valuation(extracted: Extracted, est_value: Optional[float]) -> bool:
    return bool(extracted.asking_price) and not est_value
