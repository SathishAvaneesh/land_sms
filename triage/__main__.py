"""
CLI:  python3 -m triage

Reads the GoHighLevel inbox, keeps the conversations where someone actually
replied, looks each person up at the county, comps their vacant parcels against
`data/comps/duval-sold-land.csv`, and prints a ranked call list.

READ ONLY. It never sends anything. Try it with no credentials:

    python3 -m triage --demo
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date, datetime
from typing import Any, Dict, List, Optional

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

DEFAULT_COMPS = os.path.join("data", "comps", "duval-sold-land.csv")
DEMO_INBOX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "demo_inbox.json")


def _date(s: str) -> date:
    try:
        return datetime.strptime(s, "%Y-%m-%d").date()
    except ValueError:
        raise argparse.ArgumentTypeError("dates must be YYYY-MM-DD, got {!r}".format(s))


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python3 -m triage",
        description="Read the SMS inbox, enrich replies with county parcel data, "
                    "comp them, and print a ranked call list. Never sends anything.",
    )
    p.add_argument("--comps", default=DEFAULT_COMPS, help="comps CSV pool (default: %(default)s)")
    p.add_argument("--check-comps", action="store_true",
                   help="just validate the comps CSV and exit")
    p.add_argument("--demo", action="store_true",
                   help="run against a bundled fake inbox — no GHL credentials needed. "
                        "The messages are invented; the county lookups are real.")
    p.add_argument("--limit", type=int, default=25, help="max leads to process (default 25)")
    p.add_argument("--status", choices=("unread", "read", "starred", "all"), default="unread",
                   help="which GHL conversations to scan (default: unread, same as the "
                        "dashboard's unread badge). Use 'all' to also sweep threads that "
                        "have a reply but are already marked read.")
    p.add_argument("--no-county", action="store_true", help="skip county enrichment")
    p.add_argument("--as-of", type=_date, default=None, help="valuation date (default today)")
    p.add_argument("-f", "--format", choices=("text", "markdown", "json"), default="text")
    p.add_argument("-o", "--out", help="write to a file instead of stdout")
    p.add_argument("--env", default=".env", help="path to the .env holding GHL_PIT")
    return p


def load_pool(path: str, as_of: date, quiet: bool = False):
    from comping import load_csv
    from comping.clean import CompDataError

    if not os.path.exists(path):
        if not quiet:
            print("No comps file at {} — leads will be listed without valuations.\n"
                  "See data/comps/README.md for the format.".format(path), file=sys.stderr)
        return [], []
    try:
        good, bad = load_csv(path, as_of=as_of)
    except CompDataError as e:
        print("comps: {}".format(e), file=sys.stderr)
        return [], []
    return good, bad


def check_comps(path: str, as_of: date) -> int:
    good, bad = load_pool(path, as_of, quiet=True)
    if not os.path.exists(path):
        print("No file at {}. Create it — see data/comps/README.md.".format(path))
        return 1
    print("{}:".format(path))
    print("  {} usable row(s), {} unusable".format(len(good), len(bad)))
    if good:
        dates = sorted(c.sold for c in good)
        acres = sorted(c.acres for c in good)
        print("  sold between {} and {}".format(dates[0].isoformat(), dates[-1].isoformat()))
        print("  acreage {:.3f} - {:.3f}".format(acres[0], acres[-1]))
        recent = sum(1 for c in good if (c.months_old or 99) <= 12)
        print("  {} within 12 months ({} older)".format(recent, len(good) - recent))
        if recent < 3:
            print("  WARNING: fewer than 3 comps inside 12 months. Every valuation will "
                  "have to widen its rules. Paste in more recent sales.")
    for c in bad[:10]:
        print("  unusable: {} — {}".format(c.address or "(blank)", c.discard_note))
    if len(bad) > 10:
        print("  ... and {} more".format(len(bad) - 10))
    return 0 if good else 1


def load_demo() -> List[Dict[str, Any]]:
    with open(DEMO_INBOX, encoding="utf-8") as fh:
        return json.load(fh)


def gather_live(env_path: str, limit: int, status: str = "unread") -> List[Dict[str, Any]]:
    """
    Pull conversations, their contacts and threads, from GHL.

    Defaults to status="unread" -- this is what the GHL dashboard's unread
    badge counts, and it's the actual point of this tool (CLAUDE.md: "wakes
    up to a ranked call list instead of 40 unread threads"). Pagination used
    to be silently stuck on the API's first page (~100 conversations) no
    matter how large the inbox actually was -- confirmed live against a
    location with 1081 total conversations, most of them not what "unread"
    would have returned. Pass status="all" to fall back to the old
    behavior of scanning every conversation that has ever had a reply.
    """
    from .ghl_read import GHLAuthError, GHLError, GHLReader, replied_conversations

    reader = GHLReader(env_path=env_path)
    convos = reader.conversations(status=status)
    replied = replied_conversations(convos)
    print(
        "{} {}conversation(s), {} with a reply.".format(
            len(convos), "" if status == "all" else status + " ", len(replied)
        ),
        file=sys.stderr,
    )

    bundles = []
    for c in replied[:limit]:
        contact_id = c.get("contactId")
        if not contact_id:
            continue
        try:
            msgs = reader.messages(c["id"]) if c.get("id") else []
            contact = reader.contact(contact_id)
        except GHLError as e:
            print("  skipped {}: {}".format(contact_id, e), file=sys.stderr)
            continue
        if not any((m.get("direction") or "").lower() == "inbound" for m in msgs):
            continue  # summary said maybe; the thread says no
        contact.setdefault("id", contact_id)
        bundles.append({"conversation": c, "contact": contact, "messages": msgs})
    return bundles


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    as_of = args.as_of or date.today()

    if args.check_comps:
        return check_comps(args.comps, as_of)

    pool, bad = load_pool(args.comps, as_of)
    if bad:
        print("{} unusable comp row(s) skipped (run --check-comps for detail).".format(len(bad)),
              file=sys.stderr)

    location_id = ""
    if args.demo:
        bundles = load_demo()
        if not pool:
            # So the demo shows a complete run rather than a row of blanks.
            fallback = os.path.join("data", "woodland", "comps.csv")
            if os.path.exists(fallback):
                pool, _ = load_pool(fallback, as_of, quiet=True)
                print("DEMO: comps pool is empty, borrowing {} so valuations show.".format(fallback),
                      file=sys.stderr)
        print("DEMO MODE: the messages are invented. The county lookups are real.\n",
              file=sys.stderr)
    else:
        from .ghl_read import GHLAuthError, GHLError, load_env
        try:
            bundles = gather_live(args.env, args.limit, status=args.status)
        except GHLAuthError as e:
            print("\n{}\n\nTo see the output shape without credentials:\n"
                  "    python3 -m triage --demo\n".format(e), file=sys.stderr)
            return 2
        except GHLError as e:
            print("GoHighLevel: {}".format(e), file=sys.stderr)
            return 1
        location_id = load_env(args.env).get("GHL_LOCATION_ID", "")

    from .callist import build_lead, held_leads, sort_leads
    from .enrich import enrich_contact
    from .ghl_read import contact_address, contact_name

    from comping.geo import Geocoder
    geocoder = Geocoder(allow_network=not args.no_county)

    leads = []
    for b in bundles[:args.limit]:
        contact = b["contact"]
        name = contact_name(contact)
        if args.no_county:
            enrichment = {"route": "skipped", "parcels": [], "owner": None, "error": None}
        else:
            print("  looking up {}...".format(name), file=sys.stderr)
            enrichment = enrich_contact(
                name,
                (contact.get("firstName") or "").strip(),
                (contact.get("lastName") or "").strip(),
                (contact.get("address1") or "").strip(),  # street line ONLY
            )
        leads.append(build_lead(b["conversation"], contact, b["messages"], enrichment,
                                pool, as_of, geocoder=geocoder))
    geocoder.save()

    held = held_leads(leads)
    leads = sort_leads(leads)

    if args.format == "json":
        every = leads + held
        payload = [{k: v for k, v in l.items() if k != "best" or v is None} for l in every]
        for l, orig in zip(payload, every):
            if orig.get("best"):
                l["best"] = {k: v for k, v in orig["best"].items() if k != "result"}
            for p in l.get("parcels") or []:
                if p.get("comp"):
                    p["comp"] = {k: v for k, v in p["comp"].items() if k != "result"}
        text = json.dumps(payload, indent=2, default=str)
    else:
        from .report import render_markdown, render_text
        render = render_text if args.format == "text" else render_markdown
        text = render(leads, held=held, location_id=location_id, as_of=as_of.isoformat())

    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
        print("wrote {}".format(args.out), file=sys.stderr)
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
