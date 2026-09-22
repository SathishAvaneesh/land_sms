# Delta Wholesaling — land pipeline

Land wholesaling JV in Duval County (Jacksonville, FL). The goal is to automate
everything between "the list goes out" and "Avaneesh picks up the phone."

Two independent packages live here:

| | What it is | Runs on |
|---|---|---|
| **`triage/`** | **Reads your inbox.** Everyone who replied → county parcel lookup → comps → ranked call list. **Sends nothing.** | Python 3.9+, **stdlib only** |
| **`comping/`** | **Stage 3.** Sales CSV + subject parcel → market value and a 40–60% offer band. | Python 3.9+, **stdlib only** |
| `sms/` | **Stage 1.** Inbound-SMS auto-responder on GoHighLevel (FastAPI). | Python 3.10+, `requirements.txt` |

`triage/` uses `comping/`. Neither touches `sms/`, so both run on a laptop with
nothing installed.

---

## Triage — read the inbox, get a call list

See it work right now, no credentials needed:

```bash
python3 -m triage --demo
```

The messages are invented; the county lookups are real. Then for your actual inbox:

1. **Paste your comps** into `data/comps/duval-sold-land.csv` — see
   `data/comps/README.md`. One county-wide pool, not one file per deal.
2. **Add credentials.** `cp .env.example .env`, then set `GHL_PIT` to a GoHighLevel
   Private Integration Token with `conversations.readonly`,
   `conversations/message.readonly` and `contacts.readonly`, and `GHL_LOCATION_ID`
   to your location. Read scopes only — this tool has no send path.
3. Run it:

```bash
python3 -m triage
```

For each person who replied it finds their parcel at the county (by the address
on file — exact), pulls **every other parcel that owner holds**, comps the vacant
ones, and ranks the list.

**Threads it will not put on the call list.** Probate, a death, an attorney,
hostility, or opt-out language pull a thread into a separate DO NOT CALL block at
the top. That mirrors CLAUDE.md constraint 7 — advisory only; the authoritative
opt-out check stays in `sms/guardrails.py`.

| Flag | Effect |
|---|---|
| `--demo` | bundled fake inbox, real county lookups, no credentials |
| `--check-comps` | validate your comps CSV and stop |
| `--status unread\|read\|starred\|all` | which GHL conversations to scan (default `unread`, matches the dashboard's unread badge) |
| `--limit N` | cap leads processed (default 25) |
| `--no-county` | skip enrichment — just the inbox |
| `-f markdown\|json` | markdown for Notion, json for stage 4 |
| `-o FILE` | write to a file |

**Read `CLAUDE.md` before working on the SMS side** — it holds the compliance
constraints, which are legal requirements rather than style choices.

---

## Comping (stage 3)

```bash
python3 -m comping data/woodland/subject.json data/woodland/comps.csv
```

No install, no API keys. `subject.json` needs `address` and `acres`; `lat`/`lon`
are used if present and geocoded if not:

```json
{"address": "13752 Woodland Ave", "acres": 0.253,
 "city": "Jacksonville", "zip": "32218",
 "lat": 30.486885, "lon": -81.626695}
```

The comps CSV needs at least `address` and `price`, plus `acres` (or `sqft`) and
`sold_date`. Common header spellings are recognised automatically.

### What it does

Follows `docs/comping-method.md` step for step, deterministically:

1. **Collapses bulk sales** — same price + same date + same street is one
   transaction, not four comps.
2. **Computes months-since-sale per row** — export windows lie.
3. **Pulls out the Duval floor class** — the $3k–$10k unbuildable/wet trades are
   excluded from the median and *reported separately*, because for a swampy
   subject that is the comp set, not the noise.
4. **Flags probable non-land** — a $1M/acre "land sale" is a building.
5. **Geocodes** via the US Census, falling back to the county parcel layer for
   `0 STREET` rows the Census refuses.
6. **Applies the four rules** — ±20% acreage, 3 mi, 12 months, 3 comps minimum —
   widening acreage → radius → time only as far as needed.
7. **Reads the set** — median $/acre → value → offer band, plus alternative
   reads, plus a deterministic interpretation.

Every excluded row keeps the reason it was excluded, and the report prints them.

### Options

| Flag | Effect |
|---|---|
| `--as-of YYYY-MM-DD` | valuation date; sets every comp's age (default today) |
| `-f text\|markdown\|json` | output shape — markdown for a Notion card, JSON for stage 4 |
| `--verify` | cross-check each comp's acreage, use code and flood zone against the county |
| `--fdor` | pad a thin set from the free state roll (flagged — that source lags) |
| `--offline` | no network; cached geocodes only |
| `--drop-bulk` | drop bulk packages entirely instead of keeping one representative |
| `--offer 40,60` | offer band as percentages of value |
| `--review` | optional LLM prose pass over the computed numbers (needs `LLM_BACKEND`) |

The `--review` pass is **off by default and never required**: the deterministic
interpretation already carries the findings, and a model asked to interpret five
rows will invent a story about them. When it runs, it is handed the computed
statistics and told to explain them, never to compute anything.

### Tests

```bash
python3 -m unittest discover -s tests -v
```

63 tests, no network, no installs. The headline case reproduces the numbers in
`docs/deal-13752-woodland-32218.md` end to end — five comps, median $155,172/ac,
$45,000 flat-lot read, $18,000–$27,000 offer.

### Data sources

Free public government APIs only — no Zillow, no Redfin, no metered vendor. See
**`docs/arcgis-findings.md`** for what each endpoint actually provides, what it
does not, and the two undocumented traps that will otherwise cost an afternoon.

---

## SMS responder (stage 1)

```bash
pip install -r requirements-dev.txt   # requirements.txt + pytest
cp .env.example .env    # fill in GHL_PIT, HF_TOKEN, WEBHOOK_SECRET
uvicorn sms.app:app --reload
```

Then wire a GoHighLevel workflow:
- **Trigger:** Customer Replied (Reply Channel = SMS)
- **Action:** Custom Webhook → `POST https://your-host/inbound`
  - Header: `Authorization: Bearer <WEBHOOK_SECRET>`
  - Body: `{"contactId": "{{contact.id}}", "message": "{{message.body}}"}`

**Kill switch:** set `AI_KILL_SWITCH=1` to halt all AI sending immediately.

### Tests

```bash
pytest tests/test_sms_*.py
```

103 tests, no credentials needed (mocks GHL/the model). Covers the
`guardrails.can_send()` truth table, opt-out regex, quiet-hours boundaries,
`scoring.deal_priority` bands, JSON-schema/pydantic drift, and
malformed-model-output → escalation end to end.

---

## Layout

```
comping/          stage 3 — comping engine (stdlib only)
  sources/        free public parcel APIs (COJ, FDOR statewide)
triage/           inbox → call list (read only, stdlib only)
sms/              stage 1 — GoHighLevel SMS responder
tests/            test_comping.py + test_triage.py (stdlib, 84 tests)
                  test_sms_*.py (pytest, 103 tests)
data/woodland/    the worked example from the deal doc
data/comps/       operator's paste-in comps pool for triage (empty until pasted)
docs/             build brief, comping method, deal writeup, API findings
```
