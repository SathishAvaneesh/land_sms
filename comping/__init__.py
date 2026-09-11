"""
Stage 3: land comping for Duval County.

Turns a CSV of vacant-land sales plus a subject parcel into a market value and
a 40-60% offer band, following the method in docs/comping-method.md. Every step
is deterministic and every excluded row keeps the reason it was excluded.

    from comping import Subject, load_csv, run, render_text

    subject = Subject.from_dict({"address": "13752 Woodland Ave", "acres": 0.253})
    comps, bad = load_csv("comps.csv")
    print(render_text(run(subject, comps)))

Stdlib only, Python 3.9+. It has no dependency on the SMS app and the SMS app
has none on it, so this runs on a laptop with nothing installed.
"""

from .clean import load_csv, load_rows
from .models import Comp, Result, SearchStage, Subject, Valuation
from .pipeline import run
from .report import render_json, render_markdown, render_text

__all__ = [
    "Subject", "Comp", "Result", "SearchStage", "Valuation",
    "load_csv", "load_rows", "run",
    "render_text", "render_markdown", "render_json",
]
