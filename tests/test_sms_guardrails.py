"""
guardrails.py is the compliance chokepoint (CLAUDE.md constraints #1-4, #9).
These tests exist to catch a regression that would produce an illegal send,
not to exercise every code path for its own sake.
"""

import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from datetime import datetime

import pytest

import sms.guardrails as g

TZ = g.MARKET_TZ


def at(hour: int, minute: int = 0, day: int = 15) -> datetime:
    return datetime(2025, 1, day, hour, minute, tzinfo=TZ)


# ---------------------------------------------------------------- opt-out

@pytest.mark.parametrize(
    "body",
    [
        "STOP",
        "stop",
        "Stop please",
        "stopall",
        "quit",
        "end",
        "revoke",
        "opt out",
        "optout",
        "OPT-OUT",
        "please opt-out me",
        "cancel",
        "unsubscribe",
        "please remove me",
        "take me off this list",
        "can you take me off your list",
    ],
)
def test_opt_out_regex_catches_known_phrasings(body):
    assert g.is_opt_out(body)


@pytest.mark.parametrize(
    "body",
    [
        "sure, sounds good",
        "how much are you offering",
        "yes I'd consider selling",
        "call me tomorrow at 2",
        "",
        None,
    ],
)
def test_opt_out_regex_ignores_normal_replies(body):
    assert not g.is_opt_out(body)


def test_opt_out_is_word_bounded_not_substring():
    # "cancellation" contains "cancel" but is not a stop request -- guards
    # against a future \b removal turning this into a substring match.
    assert not g.is_opt_out("what's the cancellation policy on the contract")


# ---------------------------------------------------------------- quiet hours

@pytest.mark.parametrize(
    "when,expected",
    [
        (at(7, 59), False),   # just before window opens
        (at(8, 0), True),     # window opens, inclusive
        (at(8, 1), True),
        (at(12, 0), True),
        (at(19, 59), True),   # just before window closes
        (at(20, 0), False),   # window closes, exclusive
        (at(20, 1), False),
        (at(23, 0), False),
        (at(0, 0), False),
    ],
)
def test_quiet_hours_boundaries(when, expected):
    assert g.within_quiet_hours(when) is expected


def test_next_send_window_before_open_is_same_day():
    nxt = g.next_send_window(at(6, 30))
    assert (nxt.hour, nxt.minute, nxt.day) == (8, 0, 15)


def test_next_send_window_after_close_is_next_day():
    nxt = g.next_send_window(at(20, 30))
    assert (nxt.hour, nxt.minute, nxt.day) == (8, 0, 16)


def test_next_send_window_during_window_is_now():
    now = at(14, 0)
    assert g.next_send_window(now) == now


# ---------------------------------------------------------------- can_send truth table

BASE_KWARGS = dict(contact_opted_out=False, msgs_last_24h=0, ai_turns_this_convo=0)


def test_can_send_allows_when_everything_clear(monkeypatch):
    monkeypatch.delenv("AI_KILL_SWITCH", raising=False)
    decision = g.can_send(**BASE_KWARGS, now=at(12, 0))
    assert decision.allowed is True


def test_can_send_blocks_on_kill_switch(monkeypatch):
    monkeypatch.setenv("AI_KILL_SWITCH", "1")
    decision = g.can_send(**BASE_KWARGS, now=at(12, 0))
    assert decision.allowed is False
    assert decision.reason == "kill_switch"


def test_can_send_kill_switch_wins_over_everything_else(monkeypatch):
    # Kill switch must short-circuit even if every other check would also fail.
    monkeypatch.setenv("AI_KILL_SWITCH", "1")
    decision = g.can_send(
        contact_opted_out=True,
        msgs_last_24h=99,
        ai_turns_this_convo=99,
        now=at(23, 0),
    )
    assert decision.reason == "kill_switch"


def test_can_send_blocks_opted_out(monkeypatch):
    monkeypatch.delenv("AI_KILL_SWITCH", raising=False)
    decision = g.can_send(
        contact_opted_out=True, msgs_last_24h=0, ai_turns_this_convo=0, now=at(12, 0)
    )
    assert decision.allowed is False
    assert decision.reason == "opted_out"


def test_can_send_blocks_quiet_hours(monkeypatch):
    monkeypatch.delenv("AI_KILL_SWITCH", raising=False)
    decision = g.can_send(**BASE_KWARGS, now=at(21, 0))
    assert decision.allowed is False
    assert decision.reason == "quiet_hours"


def test_can_send_blocks_24h_cap(monkeypatch):
    monkeypatch.delenv("AI_KILL_SWITCH", raising=False)
    decision = g.can_send(
        contact_opted_out=False,
        msgs_last_24h=g.MAX_MSGS_PER_24H,
        ai_turns_this_convo=0,
        now=at(12, 0),
    )
    assert decision.allowed is False
    assert decision.reason == "24h_cap"


def test_can_send_allows_just_under_24h_cap(monkeypatch):
    monkeypatch.delenv("AI_KILL_SWITCH", raising=False)
    decision = g.can_send(
        contact_opted_out=False,
        msgs_last_24h=g.MAX_MSGS_PER_24H - 1,
        ai_turns_this_convo=0,
        now=at(12, 0),
    )
    assert decision.allowed is True


def test_can_send_blocks_max_ai_turns(monkeypatch):
    monkeypatch.delenv("AI_KILL_SWITCH", raising=False)
    decision = g.can_send(
        contact_opted_out=False,
        msgs_last_24h=0,
        ai_turns_this_convo=g.MAX_AI_TURNS_PER_CONVO,
        now=at(12, 0),
    )
    assert decision.allowed is False
    assert decision.reason == "max_ai_turns"


def test_can_send_precedence_opted_out_before_quiet_hours(monkeypatch):
    # Order matters for the digest/log message; opted_out must win when both fire.
    monkeypatch.delenv("AI_KILL_SWITCH", raising=False)
    decision = g.can_send(
        contact_opted_out=True, msgs_last_24h=0, ai_turns_this_convo=0, now=at(23, 0)
    )
    assert decision.reason == "opted_out"


def test_reply_delay_seconds_in_expected_human_range():
    for _ in range(50):
        d = g.reply_delay_seconds()
        assert 30 <= d <= 120
