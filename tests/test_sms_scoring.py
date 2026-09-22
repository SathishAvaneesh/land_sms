"""
scoring.deal_priority is deterministic and decides who gets called first
(CLAUDE.md constraint #10). Tests pin the score bands so a future reweighting
is a deliberate choice, not an accident.
"""

import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import pytest

from sms.schema import Extracted
import sms.scoring as s


def extracted(**kw) -> Extracted:
    return Extracted(**kw)


# ---------------------------------------------------------------- spread bands

@pytest.mark.parametrize(
    "asking,est_value,expected",
    [
        (None, None, 0.3),        # no data at all -> neutral
        (50_000, None, 0.3),      # asking known, valuation not wired -> neutral
        (None, 100_000, 0.3),
        (50_000, 0, 0.3),         # guard against div-by-zero / bad data
        (95_000, 100_000, 0.1),   # 5% spread -> bottom band
        (80_000, 100_000, 0.1),   # 20% spread -> still bottom band (<25%)
        (74_000, 100_000, 0.4),   # 26% spread -> next band
        (59_000, 100_000, 0.7),   # 41% spread
        (35_000, 100_000, 1.0),   # 65% spread -> top band
        (40_000, 100_000, 1.0),   # exactly 60% -> top band, boundary inclusive
    ],
)
def test_spread_score_bands(asking, est_value, expected):
    assert s._spread_score(asking, est_value) == expected


# ---------------------------------------------------------------- access / usable / utilities / title

@pytest.mark.parametrize(
    "text,expected",
    [
        (None, 0.5),
        ("", 0.5),
        ("landlocked, no way in", 0.1),
        ("legal only via easement", 0.6),
        ("paved county road frontage", 1.0),
        ("something ambiguous", 0.5),
    ],
)
def test_access_score(text, expected):
    assert s._access_score(text) == expected


@pytest.mark.parametrize(
    "text,expected",
    [
        (None, 0.6),
        ("mostly wetland, unbuildable", 0.1),
        ("some wetland in the back, partial flood zone", 0.5),
        ("high and dry, no wetlands", 1.0),
        ("not sure", 0.6),
    ],
)
def test_usable_score(text, expected):
    assert s._usable_score(text) == expected


@pytest.mark.parametrize(
    "text,expected",
    [
        (None, 0.5),
        ("power available at the road", 1.0),
        ("utilities nearby", 0.6),
        ("off grid, none", 0.3),
        ("not sure", 0.5),
    ],
)
def test_utilities_score(text, expected):
    assert s._utilities_score(text) == expected


@pytest.mark.parametrize(
    "text,expected",
    [
        (None, 0.6),
        ("none, taxes are current", 1.0),
        ("$3,200 owed in back taxes", 0.6),
        ("$12,000 lien on it", 0.2),
        ("there's a lien but not sure how much", 0.3),
        ("not sure", 0.6),
    ],
)
def test_title_score(text, expected):
    assert s._title_score(text) == expected


# ---------------------------------------------------------------- deal_priority integration

def test_deal_priority_always_in_range_1_to_5():
    for spread in (None, 0.0, 30_000, 60_000, 90_000):
        for likelihood in range(1, 6):
            p = s.deal_priority(extracted(asking_price=spread), likelihood, est_value=100_000)
            assert 1 <= p <= 5


def test_deal_priority_best_case_is_top_priority():
    ex = extracted(
        asking_price=30_000,
        road_access="paved road frontage",
        wetlands_or_flood="high and dry",
        utilities="available at the street",
        back_taxes_or_liens="none, current",
    )
    p = s.deal_priority(ex, likelihood_to_sell=5, est_value=100_000, buildable=True)
    assert p == 5


def test_deal_priority_worst_case_is_bottom_priority():
    ex = extracted(
        asking_price=98_000,
        road_access="landlocked, no access",
        wetlands_or_flood="all wetland, floodway",
        utilities="none, off grid",
        back_taxes_or_liens="$20,000 owed",
    )
    p = s.deal_priority(ex, likelihood_to_sell=1, est_value=100_000, buildable=False)
    assert p == 1


def test_deal_priority_unknown_valuation_does_not_crash_and_stays_mid_low():
    ex = extracted(asking_price=50_000)
    p = s.deal_priority(ex, likelihood_to_sell=3, est_value=None)
    assert 1 <= p <= 5


# ---------------------------------------------------------------- needs_valuation

def test_needs_valuation_true_when_price_known_but_no_estimate():
    assert s.needs_valuation(extracted(asking_price=50_000), None) is True


def test_needs_valuation_false_when_estimate_present():
    assert s.needs_valuation(extracted(asking_price=50_000), 100_000.0) is False


def test_needs_valuation_false_when_no_asking_price_yet():
    assert s.needs_valuation(extracted(), None) is False
