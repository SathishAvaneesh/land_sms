# ArcGIS endpoint findings — Duval County comping data

Answering the brief's first research task: *hit both ArcGIS endpoints' metadata,
confirm `query` is exposed, check which sale fields exist and are populated.*

Tested 2026-09-09. Everything below was measured, not read off documentation.

## Short answer

**Stage 3 data costs $0, but not the way the brief hoped.**

`query` is exposed on both endpoints, and the Florida cadastral layer does carry
sale prices. But **it is an annual roll and it lags** — in a 3-mile box around
the Woodland subject it holds 1,395 sales dated 2024, 267 dated 2025, and **zero
dated 2026**. The newest qualified vacant sale it knows about is 2025-05-01,
sixteen months stale. That is past the method doc's 12-month rule and pressing
on the 18-month stretch.

The city layer is current — it has sale dates into July 2026 — but it has **no
sale price field at all**.

So neither endpoint replaces a fresh comps CSV, and the paid-API question is not
fully closed. What they do give you, free, is worth having:

| Need | Source | Status |
|---|---|---|
| Fresh sale prices | neither | **still needs a CSV** |
| Acreage verification | COJ | works — the brief's manual gate, now assisted |
| Geocoding `0 STREET` rows | COJ | works — solves a known gap in the method |
| Zoning, flood zone, land use | COJ | works |
| Every parcel an owner holds | COJ | works — unblocks stage 2 |
| Assessed/land value floor | COJ + FDOR | works — unblocks `store.est_value()` |
| Bulk-sale and arm's-length flags | FDOR | works, natively |
| Supplemental/older comps | FDOR | works, with a staleness flag |

## COJ parcels — `maps.coj.net/.../CityBiz/Parcels/MapServer/0`

* `capabilities: Map,Query,Data` — **query is exposed**. MaxRecordCount 2000,
  pagination supported, 74 fields.
* The service root reports `"layers": []`. That is a quirk, not a problem —
  layer `0` ("Parcels") answers normally. Address the layer directly.
* Service SR is Web Mercator (102113/3785, metres), **but you never need to
  reproject**: `LAT` and `LONG` are WGS84 attributes on every row, and the query
  accepts `inSR=4326` for the search envelope.
* Current: sale dates observed into **July 2026**.

Useful fields: `RE` (parcel), `LNAMEOWNER`/`LNAME2` (owner), `ACRES`, `PUSE` +
`DESCPU` (use code and description), `ZON_LABEL` (zoning), `FLD_ZONE` (FEMA
flood zone), `LAT`/`LONG`, `SALESLDD`/`SALESLMM`/`SALESLYY` (last sale date),
`CAMA_VAL` / `TOT_LND_VA` (values), `MAILADDR1`/`MAILCITY` (absentee detection).

**No sale price.** `CAMA_VAL` is an assessment, not a transaction.

### What it caught on the Woodland comp set

Checking the deal doc's comps against the county record, three things turned up
that the writeup did not have:

* **`0 W Duval Pl`** — the row the Census geocoder refused — resolves cleanly.
  The 0.266-acre parcel that sold 11/2025 sits at `30.47664, -81.64886`,
  **1.50 miles** from the subject. The writeup lists that distance as unknown.
* **`224 New Berlin Rd`** is coded **Vacant Comm** — commercial. The writeup
  discarded `15713 S Northside Dr` for being a commercial corridor but kept this
  one, and it is one of the two sales the $45,000 recommendation rests on.
* **`13721 Hollings St`** is coded **Mobile Home** — improved, not vacant land.
  It is the writeup's nearest comp at 0.27 mi and its third confirmation of
  $45,000.

Two caveats before anyone acts on that. `PUSE` is the parcel's use *today*, not
at the time of sale — a lot that sold vacant in early 2026 and has had a mobile
home dropped on it since would read exactly like this. And the subject itself,
`13752 Woodland`, also reads "Single Family" today. So these are **flags for a
human**, which is why `--verify` marks them and never silently drops a comp. It
is the appraiser sanity check the brief insists stays a manual gate, made
cheaper.

## FDOR statewide cadastral — `services9.arcgis.com/.../Florida_Statewide_Cadastral/FeatureServer/0`

* `capabilities: Query,Extract` — **query is exposed**. 121 fields, pagination
  supported, MaxRecordCount 2000, 10,831,924 parcels statewide.
* Layer SR is 3086 (Florida GDL Albers); pass `inSR=4326` in and `outSR=4326`
  out and you never touch it. `returnCentroid=true` gives WGS84 parcel centroids
  directly — **FDOR comps need no geocoding at all**.

### Sale fields — they exist and they are populated

`SALE_PRC1`/`SALE_YR1`/`SALE_MO1` and a second prior sale in `*2`, plus:

* **`QUAL_CD`** — sale qualification. `01`/`02` are arm's-length. Everything
  else is unqualified for a stated reason.
* **`VI_CD`** — `V`acant or `I`mproved *at the time of sale*. This is better
  than COJ's current-use code for comping, because it describes the parcel as it
  traded.
* **`M_PAR_SAL`** — multi-parcel sale flag.
* **`DOR_UC`** — use code. `000` vacant residential; **`096` is "waste land,
  marsh, swamp"** — a native flag for the unbuildable floor class.

`QUAL_CD` does, natively, the job the method doc does by hand. In the sample box
three parcels on BOB CT each carry a $1,635,000 sale on the same date — one bulk
package, three rows, all stamped `QUAL_CD=05`. That is exactly the collapse rule,
available as a field.

Measured in the 3-mile Woodland box: 243 vacant sales since 2024, of which **28
are qualified arm's-length**. Twenty-eight qualified sales over two years across
three miles is thin once the ±20% acreage band is applied — which is the second
reason this source supplements rather than replaces a CSV.

### Two traps that cost real time

1. **Attribute-only queries are rejected.** `where=CO_NO=26` returns HTTP 200
   with `"Unable to perform query"`. The field is unindexed and a 10.8M-row scan
   is refused. **Always pass a geometry envelope** — the spatial index answers in
   a second or two.
2. **`orderByFields` is mandatory for paged attribute queries.** A 3-mile box
   (243 rows) with `outFields` set fails with "Invalid query parameters" until
   you add `orderByFields=OBJECTID`, at which point it pages cleanly. Nothing in
   the error says so.

Also: `MaxRecordCount: 2000` is a cap, not a promise. A 1000-row page of the
full field list plus centroids returns **504 Gateway Timeout**. `query_all()`
starts at 200 rows per page and halves on failure.

**County code:** Duval is **`CO_NO = 26`**, not 16. FDOR county numbers run
alphabetically from 11 (Alachua = 11, so Broward is 16). Only matters for
documentation now, since attribute-only queries don't work anyway.

## What this means for the build

* The comping module stays **CSV-primary**, as the brief's build order assumed.
* `--verify` cross-checks every comp's acreage and use code against COJ. This is
  the highest-value free win: the method doc's single loudest complaint is that
  "Zillow lot sizes are frequently wrong on vacant land," and this is the
  authoritative source for exactly that.
* `--fdor` pads a thin comp set from the free roll, flagging every added row.
* COJ geocoding is wired in as the fallback for `0 STREET` rows, with a guard:
  if the matched parcels for a street are scattered more than half a mile apart
  (Jacksonville has N/S/E/W 1st Street), it returns *unknown* rather than a
  confident-looking average of unrelated parcels.
* For stage 2, `coj.parcels_by_owner()` already returns every parcel an owner
  holds, with acreage, zoning and flood zone attached.
* For `store.est_value()` (CLAUDE.md open work #1), `TOT_LND_VA` / `JV` give a
  free assessed-value floor today, without Regrid or PRYCD.

**Not used, deliberately:** no Zillow, no Redfin, no LandWatch. Both endpoints
are public government services queried through their documented REST API.
