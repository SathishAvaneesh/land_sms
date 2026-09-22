"""
Advisory flags read off the thread.

**These do not gate anything.** The authoritative opt-out check and the send
chokepoint live in `sms/guardrails.py` and stay there — duplicating a
safety-critical regex in two places is how the two drift apart and one of them
quietly stops matching "STOP".

What this is for: a call list is a list of people to phone, and some of the
people who replied must not be phoned. CLAUDE.md constraint 7 says probate,
death, hostility, legal threats and attorney mentions mean the bot goes silent
and a human takes over. A grieving family showing up as lead #3 with an offer
band next to it is the exact failure that rule exists to prevent — so those
threads get pulled out of the call list and shown separately, as something to
handle personally.

Erring toward over-flagging is correct here. The cost of a false positive is
one lead you look at by hand. The cost of a false negative is cold-calling a
widow about her dead husband's land.
"""

from __future__ import annotations

import re
from typing import Dict, List, Tuple

# Ordered: the first match wins, so the most serious reason is the one shown.
PATTERNS: List[Tuple[str, str, "re.Pattern"]] = [
    ("death", "someone has died — handle personally, do not put this on a call list",
     re.compile(r"\b(passed away|passed last|he died|she died|they died|deceased|"
                r"my (late |deceased )?(husband|wife|mother|father|mom|dad|son|daughter|brother|sister)"
                r"( |,)?(passed|died)|funeral|widow(ed)?)\b", re.I)),
    ("probate", "estate/probate — legal process, not a normal seller conversation",
     re.compile(r"\b(probate|estate sale|executor|personal representative|"
                r"letters of administration|heirs?|inheritanc\w*|inherited)\b", re.I)),
    ("attorney", "attorney mentioned — stop and get advice before replying",
     re.compile(r"\b(attorney|lawyer|counsel|law (firm|office)|litigation|sue you|suing|"
                r"cease and desist|report you|FCC|attorney general)\b", re.I)),
    ("hostile", "hostile reply — do not call, let it go",
     # "suck a dic" showed up unflagged in a live run against the real inbox --
     # added from that observed case, not speculation. A keyword list will
     # never be complete against arbitrary profanity; this isn't an attempt
     # to build a general profanity filter, just to close the specific gap
     # actually seen in the field.
     re.compile(r"\b(fuck|f\*+ck|suck (a |my )?di?ck?\w*|asshole|a\*+hole|scam|scammer|"
                r"harass\w*|stop texting|leave me alone|"
                r"don'?t (text|contact|message) me|do not (text|contact|message) me|"
                r"how did you get (this|my) number|piss off)\b", re.I)),
    ("opt_out", "reads as an opt-out — the responder handles this; confirm it registered",
     re.compile(r"\b(stop|stopall|unsubscribe|remove me|take me off|opt.?out|quit)\b", re.I)),
]


def scan(texts: List[str]) -> Dict[str, str]:
    """{flag: why} for everything matched across the thread's inbound messages."""
    blob = "\n".join(t for t in texts if t)
    out: Dict[str, str] = {}
    for name, why, pat in PATTERNS:
        if pat.search(blob):
            out[name] = why
    return out


#: Flags that pull a lead off the call list entirely.
DO_NOT_CALL = ("death", "probate", "attorney", "hostile", "opt_out")


def do_not_call(flags: Dict[str, str]) -> bool:
    return any(f in flags for f in DO_NOT_CALL)
