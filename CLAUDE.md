# CLAUDE.md

Context for any agent working in this repo. Read this fully before writing code.

## What this is

A **land wholesaling** pipeline for a JV that cold-texts vacant-land owners in
**Duval County (Jacksonville), FL**. The operator is a solo founder with a day
job, in a JV: he does outreach and hands warm leads to a partner (Luke) who
does comps/contract/dispo/closing, splitting the assignment fee 50/50. His
stated weakness — the reason this system exists — is that **he does not follow
up on replies**. The system's job is to never drop a lead, not to be clever.

The full six-stage plan is in `docs/BUILD_BRIEF.md`. Three packages exist so far:

- **`comping/` — stage 3.** Sales CSV + subject parcel -> market value and a
  40-60% offer band. Pure Python, stdlib only, 3.9+, no keys. **Read
  `docs/comping-method.md` and `docs/deal-13752-woodland-32218.md` before
  touching this** — they are the tested method and the worked example the code
  reproduces as a regression test; don't re-derive the approach from scratch.
  **It does not import `sms/` and `sms/` does not import it** — keep it that
  way; it is what lets the comping CLI run anywhere.
- **`triage/` — reads the inbox, builds the call list.** Pulls every GHL
  conversation with a reply, resolves each contact to county parcels, comps the
  vacant ones via `comping/`, ranks them. Stdlib only, 3.9+.
  **It is READ ONLY and must stay that way** — it has no send method, and adding
  one would route around `guardrails.can_send()`. It imports `comping/`, never
  `sms/`.
- **`sms/` — stage 1.** The AI SMS auto-responder described below. Everything
  from here to "Open work" is about `sms/`. Cold texts go out to vacant-land
  owners; when an owner replies, this service qualifies them, extracts deal
  facts, scores the lead, and books a phone callback — so the operator wakes up
  to a ranked call list instead of 40 unread threads.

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
- Regrid and PRYCD remain unnecessary for this. Do **not** write your own
  scraper against Zillow/Redfin/LandWatch — TOS violation, real legal risk.
- **Operator decision (2026-09-22): Zillapi is in use**, via
  `comping/sources/zillapi.py`. It is an independent third party reselling
  Zillow-sourced data (Zillow has had no public property API since 2021), so
  the TOS exposure above has not gone away — it has been outsourced, and the
  operator made that call knowingly after reviewing it. Do not silently expand
  its use beyond comps, and do not remove this note; a future agent reading
  only the line above would otherwise think `zillapi.py` is a violation.
  It is deliberately a **CSV generator, not a live source**: credits are
  metered (1 per listing, 100 free once), and wiring a metered call into
  `triage`'s per-lead hot path would burn a month of credits in an afternoon
  and make runs non-deterministic. Run it deliberately, commit the CSV,
  and let the existing tested pipeline consume it unchanged.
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

**DONE — `sms/` test suite.** `tests/test_sms_*.py` (103 tests, `pytest`,
needs Python 3.10+ and `requirements-dev.txt`: `pip install -r
requirements-dev.txt && pytest tests/test_sms_*.py`). Covers exactly what was
missing: `guardrails.can_send()` truth table (kill switch, opt-out, quiet
hours, 24h cap, max AI turns, and precedence between them), the opt-out regex,
quiet-hours boundary conditions (7:59/8:00/8:01, both edges), `scoring.
deal_priority` across spread/access/usable/utilities/title bands, JSON-schema
<-> pydantic drift (`TURN_JSON_SCHEMA` vs `LeadTurn`), and malformed-model-
output -> escalation both at `llm.run_turn()` (raises `LLMError`) and at
`app._handle()` (calls `store.escalate()`, never sends, never writes back).

Writing the scoring tests surfaced a real bug, now fixed: `_access_score`,
`_usable_score`, `_utilities_score`, and `_title_score` matched keywords by
plain substring, so a negated word scored as its opposite — `"unpaid"`
contained `"paid"` (scored as clear title), `"disconnected"` contained
`"connected"`, `"unavailable"` contained `"available"`, `"unpaved"`/
`"indirect"` contained `"paved"`/`"direct"`, `"unclear"` contained `"clear"`,
and `"not sure"` contained `"no"` (scored as dry/no-issue). These are
phrasings a seller would actually text. Fixed with a word-boundary match
(`_has_word()` in `scoring.py`); multi-word phrases were left as substring
checks since they don't have this failure mode.

Also fixed: `guardrails.OPT_OUT_PATTERN` didn't match a hyphenated
`"opt-out"`/`"opt-out me"` (only `"opt out"`/`"optout"`). Purely additive —
broadens what counts as an opt-out, never narrows it, so it can't turn a
legal send into an illegal one.

**DONE — live-tested against the real account.** `triage/ghl_read.py`'s first
contact with the real API (2026-09-21) found and fixed 5 real bugs: (1) both
GHL clients got a Cloudflare 403 that looked exactly like a bad token — no
`User-Agent` header, so urllib/httpx sent their default, a known bot
signature; (2) `conversations()` pagination was completely broken — GHL's v3
search has no `offset` param, so every "next page" silently returned page 1
again, capping every run at ~100 of the location's 1081 conversations; (3)
`gather_live()` scanned that broken ~100-conversation slice (dominated by
email spam) instead of anything resembling the real unread queue — GHL's
`status=unread` filter matches the dashboard's own badge exactly (confirmed:
62 via the API == 62 on the dashboard) and is now the default, with
`--status all` for the old "ever had a reply" behavior; (4)
`replied_conversations()` checked a field, `inboundMessageCount`, that
doesn't exist in the real response — dead code, real field is
`unreadCount`; (5) `flags.py`'s hostility regex missed a real vulgar reply
during that same run — added from the observed case.

## Local dev

```bash
# triage + stage 3 — no install needed
python3 -m triage --demo
python3 -m comping data/woodland/subject.json data/woodland/comps.csv
python3 -m unittest discover -s tests

# stage 1 — needs Python 3.10+
pip install -r requirements-dev.txt   # requirements.txt + pytest
cp .env.example .env      # fill in PIT, HF_TOKEN, WEBHOOK_SECRET
pytest tests/test_sms_*.py
uvicorn sms.app:app --reload
ngrok http 8000           # point the GHL Custom Webhook here
```

**Test against the operator's own phone number before any live seller traffic.**

## docs/

| File | What it's for |
|---|---|
| `docs/BUILD_BRIEF.md` | The six-stage plan, in full |
| `docs/comping-method.md` | The tested comping method — the spec `comping/` implements |
| `docs/deal-13752-woodland-32218.md` | Worked example — the numbers `tests/test_comping.py` asserts |
| `docs/arcgis-findings.md` | What the two free county ArcGIS endpoints actually give you (and don't) |
| `docs/reference/` | A deal-calculator spreadsheet template, for context only — not wired into any code |

## Known gaps, so you don't waste time rediscovering them

- **`data/comps/duval-sold-land.csv` ships with header only, no rows.** It's
  the operator's paste-in target (see `data/comps/README.md`), not sample data.
  `triage` and a real (non-`--demo`) run will show 0 comps until he pastes a
  year of sales in. `data/woodland/comps.csv` is the only populated comps file,
  and it exists to make the regression test reproducible offline.
- **A 401/403 from `services.leadconnectorhq.com` may not mean a bad
  token.** Cloudflare fronts it and blocks requests with a default library
  User-Agent outright, with a body containing "cloudflare"/"error 1010" —
  looks identical to GHL rejecting the PIT/scopes otherwise. Both GHL
  clients here now set an explicit `User-Agent`; check the response body
  before assuming the credentials are wrong.
- **GHL's v3 `/conversations/search` has no `offset` pagination param** —
  passing one is silently ignored and every page comes back identical to
  page 1. Real pagination is the `startAfterDate` cursor (set to the `sort`
  value of the previous page's last conversation), which `conversations()`
  now uses. If you're calling this endpoint from anywhere else, don't
  reach for `offset`.
