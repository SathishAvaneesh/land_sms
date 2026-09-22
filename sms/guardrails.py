"""
Compliance guardrails.

These are enforced in CODE, deliberately. A prompt is a suggestion; a
quiet-hours check is a control. The model can hallucinate, get jailbroken by a
weird inbound text, or just be wrong — none of that can be allowed to produce a
send that violates FTSA/TCPA. Every send goes through can_send() or it doesn't
go at all.

Florida FTSA is the binding constraint here (stricter than federal TCPA):
  - 8:00am - 8:00pm recipient local time
  - max 3 solicitation contacts per person per 24h on the same subject

NOT LEGAL ADVICE. Cold-texting skip-traced owners without prior express written
consent is the underlying exposure and no amount of code fixes that. Talk to a
TCPA attorney.
"""

import os
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

MARKET_TZ = ZoneInfo(os.environ.get("MARKET_TZ", "America/New_York"))

QUIET_START_HOUR = 8   # inclusive
QUIET_END_HOUR = 20    # exclusive (8pm, FTSA — stricter than TCPA's 9pm)

MAX_MSGS_PER_24H = 3        # FTSA
MAX_AI_TURNS_PER_CONVO = 8  # anti-runaway

# FCC per-se opt-out keywords (April 2025 rule) + common variants.
OPT_OUT_PATTERN = re.compile(
    r"\b(stop|stopall|quit|end|revoke|opt[\s-]?out|optout|cancel|unsubscribe|remove me|take me off)\b",
    re.IGNORECASE,
)


@dataclass
class SendDecision:
    allowed: bool
    reason: str = ""


def is_opt_out(message_body: str) -> bool:
    return bool(OPT_OUT_PATTERN.search(message_body or ""))


def within_quiet_hours(now: datetime | None = None) -> bool:
    """True if it is currently legal to send."""
    now = (now or datetime.now(MARKET_TZ)).astimezone(MARKET_TZ)
    return QUIET_START_HOUR <= now.hour < QUIET_END_HOUR


def next_send_window(now: datetime | None = None) -> datetime:
    """When we may next legally send."""
    now = (now or datetime.now(MARKET_TZ)).astimezone(MARKET_TZ)
    if now.hour < QUIET_START_HOUR:
        return now.replace(hour=QUIET_START_HOUR, minute=0, second=0, microsecond=0)
    if now.hour >= QUIET_END_HOUR:
        nxt = now + timedelta(days=1)
        return nxt.replace(hour=QUIET_START_HOUR, minute=0, second=0, microsecond=0)
    return now


def kill_switch_on() -> bool:
    return os.environ.get("AI_KILL_SWITCH", "0") == "1"


def can_send(
    *,
    contact_opted_out: bool,
    msgs_last_24h: int,
    ai_turns_this_convo: int,
    now: datetime | None = None,
) -> SendDecision:
    """The single chokepoint. Nothing sends without passing this."""
    if kill_switch_on():
        return SendDecision(False, "kill_switch")
    if contact_opted_out:
        return SendDecision(False, "opted_out")
    if not within_quiet_hours(now):
        return SendDecision(False, "quiet_hours")
    if msgs_last_24h >= MAX_MSGS_PER_24H:
        return SendDecision(False, "24h_cap")
    if ai_turns_this_convo >= MAX_AI_TURNS_PER_CONVO:
        return SendDecision(False, "max_ai_turns")
    return SendDecision(True)


def reply_delay_seconds() -> int:
    """
    Randomized human-ish delay. Instant replies read as a bot to sellers and
    look like automation to carriers. 30-120s.
    """
    import random

    return random.randint(30, 120)
