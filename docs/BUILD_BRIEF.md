# Delta Wholesaling — AI Pipeline Build Brief

Read this first, then `comping-method.md` and `deal-13752-woodland-32218.md` in this folder.
Those two docs are the tested comping process and a worked example — treat them as the spec.

## What this is

Land wholesaling JV in Duval County (Jacksonville, FL). The existing Delta Wholesaling app
(FastAPI, GoHighLevel-based, LLM adapter, compliance guardrails, lead scoring) sends SMS outreach
to vacant-land owners. Goal: automate everything between "list goes out" and "Avaneesh picks up
the phone," so his only jobs are the seller calls and the handoff to his partner Luke.

## The six-stage pipeline

1. **Outreach + response** — Delta blasts the list (from Luke). An AI layer handles inbound
   replies, asks qualifying questions, and scores seller intent. Must run as a webhook-triggered
   call inside this app. Must respect 10DLC throttling, quiet hours, opt-outs, and account balance.
2. **County enrichment** — For hot leads, look the owner name up on the Duval County Property
   Appraiser site (simple page, URL-argument driven). Pull every parcel they own: acreage, zoning,
   land-use breakdown, survey info. Re-rank leads on buildable acreage and zoning — a lukewarm
   seller with 4 buildable residential acres outranks a hot seller with marsh.
3. **Comping** — Turn shortlisted parcels into market value and a 40–60% offer band using the
   method in `comping-method.md`. Currently the least automated stage. **Build this first.**
4. **Notion board** — Kanban-style pipeline. Stages: initial outreach → finding properties owned
   → assessing best parcels → ready to call → sent to Luke → awaiting number → ready to call back
   → closed / dead. Each card carries a call brief: parcel details, zoning, comp set, offer band,
   pros/cons, what the seller said. Avaneesh logs call notes back on the card.
5. **Calendar** — Google Calendar integration. Appointments made on calls get written in.
   Avaneesh blocks work hours; only free time is offered.
6. **Luke handoff** — Luke reviews comps and finalizes the quote. Discord integration (read-only
   is fine) so the card tracks state and Luke's feedback becomes the next action.

## Constraints

- **Cheap first, scale with sales.** Small budget for AI calls, small budget for data.
- **No per-call metered data pricing.** Free public sources first; one-time county bulk purchase
  (e.g. Regrid single-county) only if unavoidable. Skip ATTOM / CoreLogic.
- **Do not work around Zillow's bot block.** Zillow is fallback only.
- **The appraiser sanity check on acreage and sale price stays a manual gate before any offer.**
  Zillow vacant-land acreage is frequently wrong. Do not automate this away.
- SMS compliance is non-negotiable. Stage 1 is built last for that reason.

## Data sources to verify (found by search, not yet tested — the mini can reach these)

- COJ public ArcGIS parcels: `https://maps.coj.net/coj/rest/services/CityBiz/Parcels/MapServer`
  MaxRecordCount 2000. Spatial ref 102113/3785 (Web Mercator, **meters**) — reproject the subject
  lat/lon or request WGS84 output. Candidate replacement for the Zillow radius search.
- Florida DOR parcel roll, "FDOR Cadastral 2025":
  `https://services9.arcgis.com/Gh9awoU677aKree0/arcgis/rest/services/Florida_Statewide_Cadastral/FeatureServer/0`
  If sale price / sale date fields are populated, this removes the need for any paid comps API.
- COJ property viewer: `https://maps.coj.net/duvalproperty/`
- **Trap:** searches for "Duval County appraisal district" return Duval County, *Texas*
  (duvalcad.org). Wrong state.

**First research task:** hit both ArcGIS endpoints' metadata. Confirm `query` is exposed and
check which sale fields exist and are populated. This decides whether stage 3 data costs $0.

## Build order

1. **Stage 3 comping module** — pure Python, CLI entry point, importable by the app later.
   Input: CSV with at least `address, city, state, zip, price, acres, sold_date` plus a subject
   (address, acres, lat, lon). Steps, all deterministic:
   - collapse bulk sales (same price + same date + same street = one transaction)
   - compute months-since-sale per row; don't trust the export window
   - flag the Duval unbuildable floor class (~$3k–$10k/acre) and exclude from the median,
     but report it separately — it's what wet land trades for
   - geocode via US Census (`geocoding.geo.census.gov`), fall back gracefully for `0 STREET` rows
     and mark those distances approximate
   - apply acreage band (±20%, widen to ±30% / ±50%) and distance ceiling (3 mi, hard max 5)
   - median $/acre → market value → 40–60% offer band
   - require 3 comps; widen acreage → radius → time window, in that order
   - output: comp table, median, value, offer band, confidence notes, discarded rows with reasons
   Then a model review pass writes the interpretation (trend, does size actually explain price,
   suspect comps). See the Woodland deal doc for what good interpretation looks like.
2. **Stage 2 enrichment** — appraiser scraper + ArcGIS spatial query. Feeds subject parcels
   into stage 3 automatically.
3. **Stage 4 Notion board** — the glue. Cards move as stages complete.
4. **Stage 1 responder** — webhook handler in the existing FastAPI app, reusing the compliance
   and scoring code already there.
5. **Stages 5–6** — Calendar, then Discord.

## Definition of done for stage 3

Run `python -m comping subject.json comps.csv` against the Woodland Dr data and reproduce the
deal doc's numbers: five comps in band, median $155,172/ac, ~$45k flat-lot read, $18k–$27k offer.
