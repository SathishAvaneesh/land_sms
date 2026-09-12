# CLAUDE.md

Context for any agent working in this repo. Read this fully before writing code.

## What this is

Two packages for a **land wholesaling** business, in one repo:

- **`comping/` — stage 3.** Sales CSV + subject parcel -> market value and a
  40-60% offer band. Pure Python, stdlib only, 3.9+, no keys. Start at
  `README.md` and `docs/comping-method.md`. **It does not import `sms/` and
  `sms/` does not import it** — keep it that way; it is what lets the comping
  CLI run anywhere.
- **`triage/` — reads the inbox, builds the call list.** Pulls every GHL
  conversation with a reply, resolves each contact to county parcels, comps the
  vacant ones via `comping/`, ranks them. Stdlib only, 3.9+.
  **It is READ ONLY and must stay that way** — it has no send method, and adding
  one would route around `guardrails.can_send()`. It imports `comping/`, never
  `sms/`.
- **`sms/` — stage 1.** The AI SMS auto-responder described below. Everything
  from here to "Open work" is about `sms/`.

The full six-stage plan is in `docs/BUILD_BRIEF.md`.

An AI SMS auto-responder for a **land wholesaling** business. Cold texts go out to
vacant-land owners in **Duval County (Jacksonville), FL**. When an owner replies,
this service takes over the conversation: it qualifies them, extracts deal facts,
scores the lead, and books a phone callback — so the operator wakes up to a ranked
call list instead of 40 unread threads.

The operator is a solo founder with a day job. He is in a **JV**: he does outreach
and hands warm leads to a partner who does comps/contract/dispo/closing, splitting
the assignment fee 50/50. His stated weakness — the reason this system exists — is
that **he does not follow up on replies**. So the system's job is to never drop a
lead, not to be clever.

## Stack

- **CRM/SMS platform:** GoHighLevel (white-labeled as "Delta Wholesaling SMS").
  All sending goes out through the operator's own A2P 10DLC-registered number.
  Auth is a **Private Integration Token (PIT)**, API v2, `services.leadconnectorhq.com`.
- **Model:** swappable. HF Router (GLM, OpenAI-compatible) or Anthropic Claude.
  Flip `LLM_BACKEND` in `.env`. Both must return the same validated `LeadTurn`.
- **Web:** FastAPI. **State:** SQLite (fine at this volume; Postgres when it isn't).

## Architecture

```
GHL "Customer Replied" workflow
  -> Custom Webhook (Bearer WEBHOOK_SECRET)
  -> POST /inbound            app.py
     -> opt-out regex check   guardrails.py   [BEFORE the model runs]
     -> claim() idempotency   store.py
     -> pull transcript       ghl.py
     -> run_turn()            llm.py -> schema.py (validated JSON)
     -> deal_priority()       scoring.py      [deterministic, NOT model-decided]
     -> writeback fields/tags ghl.py
     -> can_send() chokepoint guardrails.py
     -> send SMS              ghl.py
```

## Files

### `sms/` — stage 1

| File | Role |
|---|---|
| `sms/app.py` | Webhook receiver + orchestration |
| `sms/llm.py` | Model adapter (HF Router / Anthropic), JSON coercion, retry |
| `sms/schema.py` | `LeadTurn` Pydantic model + JSON Schema. The model/code contract. |
| `sms/prompts.py` | System prompt (voice, qualifying sequence, objection playbook) |
| `sms/guardrails.py` | Quiet hours, opt-out, caps, kill switch. **The safety layer.** |
| `sms/scoring.py` | Deterministic deal-priority formula |
| `sms/ghl.py` | GoHighLevel API v2 client |
| `sms/store.py` | SQLite: idempotency, caps, opt-outs, escalations, digest rows |

### `triage/` — inbox -> call list (read only)

| File | Role |
|---|---|
| `triage/__main__.py` | CLI: `python3 -m triage` (`--demo` needs no credentials) |
| `triage/ghl_read.py` | Read-only GHL v2 client, stdlib. **No send method — keep it that way.** |
| `triage/enrich.py` | Contact -> county parcels. Address first, name second. |
| `triage/flags.py` | Advisory probate/death/attorney/hostility/opt-out scan |
| `triage/callist.py` | Assemble, comp, rank |
| `triage/report.py` | Call list, text / markdown |

- **Address first, name second.** An address resolves to one parcel; `LNAMEOWNER`
  is "LAST FIRST" and a surname search returns strangers. Name hits are marked
  UNCONFIRMED, filtered to vacant land, and suppressed entirely when the surname
  matches widely.
- **Do-not-call threads never reach the call list.** Constraint 7 in list form:
  probate or a death shows in a separate block, not as lead #3 with an offer band
  beside it. Advisory only — the real gate is `guardrails.can_send()`.

### `comping/` — stage 3

| File | Role |
|---|---|
| `comping/__main__.py` | CLI: `python3 -m comping subject.json comps.csv` |
| `comping/clean.py` | CSV load, bulk-sale collapse, recency, floor class, non-land |
| `comping/filters.py` | The four rules + the widening ladder. Policy lives here. |
| `comping/value.py` | Median $/acre -> value -> offer band, plus alternative reads |
| `comping/review.py` | Deterministic diagnostics; optional model prose pass |
| `comping/report.py` | text / markdown / JSON renderers |
| `comping/geo.py` | Census geocoder, county fallback, on-disk cache |
| `comping/sources/coj.py` | City of Jacksonville parcel layer (current; no sale price) |
| `comping/sources/fdor.py` | Florida statewide cadastral (has price; lags a year+) |

Comping rules of thumb, learned the hard way and encoded in the code:

- **Nothing is silently dropped.** Every excluded comp keeps the reason it was
  excluded and the report prints it. The discarded rows are half the analysis.
- **The floor class is reported, not deleted.** $3k-$10k unbuildable Duval trades
  are excluded from the median but shown separately — for a swampy subject that
  is the comp set.
- **A comp that will not geocode is kept, not dropped.** It came out of a bounded
  search, so it is inside the box by construction. Dropping it moves the median.
- **`deal_priority` and every comping number are computed in code.** The optional
  `--review` model pass explains the numbers; it never produces one.

## NON-NEGOTIABLE CONSTRAINTS

These are legal, not stylistic. Do not "optimize" them away.

1. **Every outbound send passes through `guardrails.can_send()`.** No exceptions, no
   new send paths that bypass it. It is the single chokepoint by design.
2. **Quiet hours: 8:00am–8:00pm America/New_York.** Florida FTSA, stricter than the
   federal TCPA's 9pm. Blocked replies get queued to the next window, never dropped
   into an illegal send.
3. **Max 3 outbound messages per contact per 24h** (FTSA cap).
4. **Opt-out is regex-checked BEFORE the model is called.** A "STOP" must never
   depend on an LLM classifying it correctly. Once opted out, permanent, forever.
5. **The bot NEVER quotes a price, makes an offer, or negotiates.** All price talk
   goes to the phone call. This is in the system prompt and must stay there.
6. **The bot NEVER invents property facts.** Anti-hallucination rules in the prompt.
7. **Escalation = the bot goes silent.** Probate/death, hostility, legal threats,
   attorney mentions, or malformed model output -> tag, notify, stop texting. A bot
   improvising at a grieving family is an actual disaster, not a bug.
8. **Malformed JSON escalates. It never silently drops a lead.**
9. **`AI_KILL_SWITCH=1` halts all sending immediately**, no redeploy.
10. **`deal_priority` is computed in `scoring.py`, not by the model.** The number
    that decides which sellers get called must not drift with temperature.

Standing note: the operator cold-texts skip-traced owners who did not opt in. That
is the underlying legal exposure and **no amount of code fixes it**. Don't add
features that increase volume or aggressiveness without flagging it. He has been
told to consult a TCPA attorney.

## Open work

**0. DONE — stage 3 comping module.** `comping/`, with the Woodland deal
reproduced as a regression test. See `README.md` and `docs/arcgis-findings.md`.

**1. Valuation lookup (highest value — unblocks scoring).**
`store.est_value()` returns `None`, so the spread term in `deal_priority` sits at a
neutral 0.3 and leads get tagged `needs-valuation`. Spread is 45% of the score, so
this is the single biggest accuracy win available.
- **The free source now exists and is tested.** `comping.sources.coj.verify_address()`
  returns `land_value` / `cama_value` for any Duval address, and
  `comping.sources.fdor` gives `JV` / `LND_VAL`. Assessed value understates market
  — use it as a floor, which is exactly what the spread term needs.
- Better: when a lead has an address and a comps CSV exists, run the comping
  module and store its headline value.
- Regrid and PRYCD remain unnecessary for this. Do **not** scrape
  Zillow/Redfin/LandWatch — TOS violation, real legal risk.
- Cache per contact in `contacts.est_value`. Look up once on first APN/address
  extraction, not every turn.

**2. Morning digest.**
Data is already in `turns` / `escalations`. Build a scheduled job (~6am ET) that
emits the ranked call list: name, parcel, asking price, key facts, sentiment,
priority, requested callback time, escalation flags, and a deep link
`https://app.deltawholesalingsms.com/v2/location/{locationId}/conversations/conversations/{contactId}`.
Sort by priority desc, then callback time. Slack (integration available) or email.

**3. Queued-reply drainer.**
`store.due_queued()` exists but nothing consumes it. Needs a scheduled worker that
sends quiet-hours-deferred replies once the window opens — re-checking `can_send()`
at send time, not at queue time.

**4. Appointment booking.**
When `extracted.callback_time` is set and `ready_for_handoff` is true, create the
calendar event via GHL (`POST /calendars/events/appointments`, scope
`calendars/events.write`).

**5. Model A/B harness.**
The whole point of the adapter. Log `json_valid`, `latency_s`, and `attempts` per
turn (already in telemetry) and compare GLM vs Claude on JSON-validity rate and
latency. Open models are noticeably weaker at strict schema adherence — measure it,
don't assume.

**6. Tests.**
`tests/test_comping.py` and `tests/test_triage.py` cover stage 3 and triage
(84 tests, stdlib `unittest`, no network, no installs:
`python3 -m unittest discover -s tests`).

**Untested against the live API:** `triage/ghl_read.py` has never run against a
real GoHighLevel account — there were no credentials when it was written. The
response shapes come from the v2 docs and mirror `sms/ghl.py`. Expect to adjust
paging or field names on first contact.

**Still missing, and still the priority for `sms/`:** `guardrails.can_send()`
truth table, opt-out regex, quiet-hours boundary conditions (7:59pm vs 8:01pm),
`scoring.deal_priority` across spread bands, and malformed-model-output ->
escalation. These need Python 3.10+ and `requirements.txt` installed — `sms/`
uses `X | None` syntax, so it will not import on 3.9.

## Local dev

```bash
# triage + stage 3 — no install needed
python3 -m triage --demo
python3 -m comping data/woodland/subject.json data/woodland/comps.csv
python3 -m unittest discover -s tests

# stage 1 — needs Python 3.10+
pip install -r requirements.txt
cp .env.example .env      # fill in PIT, HF_TOKEN, WEBHOOK_SECRET
uvicorn sms.app:app --reload
ngrok http 8000           # point the GHL Custom Webhook here
```

**Test against the operator's own phone number before any live seller traffic.**
