# Land comping method — Duval County JV

Reference doc so any future chat starts with the actual process instead of re-deriving it.

## The rules

| Criterion | Target | Stretch |
|---|---|---|
| Distance from subject | 2–3 miles | 5 miles is the hard ceiling |
| Acreage vs. subject | within ±20% | widen to ±30% / ±50% only if the set is thin |
| Sale recency | sold within 12 months | 18 months if nothing else fits |
| Comp count | **3 minimum, always** | — |
| Property type | vacant land only | — |
| Sort | price low → high | — |

## Preferred path: work from a CSV, not from Zillow

Zillow rate-limits hard — reliably blocks on the second or third automated load. Pulling a CSV of sold land from a data source and analyzing it offline is faster, gives more comps, and has no block risk. Zillow is now the fallback, not the primary.

Minimum useful CSV columns: `address, city, state, zip, price, acres, sold_date`. Coordinates are a bonus but not required.

**Geocoding for distances** — the US Census geocoder is free, needs no key, and works through WebFetch:

```
https://geocoding.geo.census.gov/geocoder/locations/onelineaddress
  ?address=<url-encoded one-line address>&benchmark=Public_AR_Current&format=json
```

Returns `x` (longitude) and `y` (latitude). Then haversine to the subject:

```python
R = 3958.8  # miles
h = sin(dφ/2)**2 + cos(φ1)*cos(φ2)*sin(dλ/2)**2
miles = 2*R*asin(sqrt(h))
```

Caveats learned in practice:

- **Census needs a house number.** Vacant-land rows often read `0 HERLONG Road`. Those return no match. Fall back to a Google Maps place lookup on the street name, which yields a street centroid — good enough for a distance bucket, but flag those distances as approximate.
- Nominatim/OpenStreetMap is blocked by robots.txt and can't be used.

## Cleaning the CSV before you compute anything

This is where the number is actually won or lost.

1. **Collapse bulk sales.** Multiple rows with the same price, same date, and the same street are one transaction, not N comps. Four adjacent lots sold together at $15,500 each is a single wholesale package — it belongs in the set once, if at all, and its per-acre price reflects a bulk discount, not retail.
2. **Drop non-market sales.** A parcel at a fraction of everything around it (tax deed, quitclaim, family transfer, landlocked or unbuildable) isn't a comp. But *investigate* it — a very cheap nearby parcel may be telling you what wet/unbuildable land actually trades for, which is directly relevant to a swampy subject.
3. **Check dates against the rule.** CSV exports often span 2–3 years. Compute months-since-sale per row rather than trusting that the export honored a 12-month window.
4. **Then** apply the acreage band and distance ceiling.

## Turning comps into a number

1. Keep only comps passing all four rules.
2. Compute `$ / acre` for each.
3. Take the **median**, not the mean — one weird sale skews a small land set badly.
4. Subject market value = median $/acre × subject acreage.
5. Offer band = 40–60% of market value (wholesaling convention, adjust per deal).

Fewer than 3 in-band comps means the median isn't trustworthy. Widen in this order: acreage band → radius → time window. Widening time last keeps the comps current.

## Buildable-acreage strategy (open thread)

For parcels with swamp/drainage, comping on **buildable** acreage instead of total is worth exploring, with a known bias:

- Zillow's `lotSize` filter reads **total** recorded acreage, so filtering on buildable acreage returns clean small lots.
- $/acre climbs steeply as lots get smaller, and a buildable envelope inside a wet parcel doesn't trade like a standalone dry lot (restricted siting, wetland line, septic and drainage setbacks).
- So: **total-acreage comping is the floor, buildable-acreage comping is the ceiling.** Real value sits between, nearer the floor. Running both gives a defensible range instead of one number to argue for.

## Fallback: the Zillow URL

Zillow encodes an entire search in one URL parameter, `searchQueryState`, which is URL-encoded JSON:

```
https://www.zillow.com/homes/recently_sold/?searchQueryState=<url-encoded JSON>
```

```json
{
  "isMapVisible": true,
  "mapBounds": { "west": -81.85, "east": -81.75, "south": 30.38, "north": 30.46 },
  "filterState": {
    "sort": { "value": "pricea" },
    "isRecentlySold": { "value": true },
    "isLotLand": { "value": true },
    "isSingleFamily": { "value": false },
    "isMultiFamily": { "value": false },
    "isApartment": { "value": false },
    "isCondo": { "value": false },
    "isTownhouse": { "value": false },
    "isManufactured": { "value": false },
    "isApartmentOrCondo": { "value": false },
    "isForSaleByAgent": { "value": false },
    "isForSaleByOwner": { "value": false },
    "isNewConstruction": { "value": false },
    "isComingSoon": { "value": false },
    "isAuction": { "value": false },
    "isForSaleForeclosure": { "value": false },
    "lotSize": { "min": 34848, "max": 52272 },
    "doz": { "value": "12m" }
  },
  "isListVisible": true,
  "mapZoom": 12
}
```

- **Land only** = `isLotLand: true` **and** every other home type explicitly `false`. Setting only `isLotLand` still returns houses.
- **`lotSize` is square feet.** 1 acre = 43,560 sq ft. ±20% on 1.00 acre = `34848`–`52272`.
- **`doz`** = sold-within window: `"6m"`, `"12m"`, `"24m"`, `"36m"`. No 18-month option — use 24m as the stretch.
- **`sort: "pricea"`** = price ascending.
- **`mapBounds`** is the radius control: `Δlat = mi/69`, `Δlon = mi/(69·cos(lat))`. A 3-mile radius is a 6×6 mile box.
- Omit `isAllHomes` when specific home types are set — it conflicts.
- Do not try to work around the bot block.

Always sanity-check acreage and sale price against the Duval County Property Appraiser before offering. Zillow lot sizes are frequently wrong on vacant land.

## Tool

The **Duval Land Comps** artifact builds these URLs from a subject parcel (address, acreage, lat/lon), shows the acreage band, flags out-of-band comps, and computes median $/acre → market value → offer band. Saved deals persist across sessions.
