# Paste your comps here

**File: `data/comps/duval-sold-land.csv`**

One county-wide pool of sold vacant land — **not one file per deal**. The comping
module filters this pool per subject parcel (distance, acreage band, recency), so
the same file serves every deal you run. Paste a year of sales in and leave it.

## Columns

Required: `address`, `price`, `acres`, `sold_date`.
Optional but useful: `city`, `state`, `zip`, `type`, `lat`, `lon`, `parcel_id`.

```
address,city,state,zip,price,acres,sold_date,type
0 Example Rd,Jacksonville,FL,32218,45000,0.29,06/05/2026,Vacant Land
```

Header spellings are flexible — `Sale Price`, `Lot Size (Acres)`, `Date Sold`,
`Property Address` all work. If your source gives square feet instead of acres,
name the column `sqft` and it converts.

Dates: `06/05/2026`, `2026-06-05`, `Jun 5, 2026` all parse.
Prices: `$45,000` is fine.

## What actually matters

- **Vacant land only.** A house sale in here is a bad comp. The module flags
  probable structures by price-per-acre, but garbage in still costs you accuracy.
- **A full year, not a curated three.** Widening rules need somewhere to widen
  to, and more rows make the median stabler. Paste everything you have.
- **Don't pre-filter by distance.** The module does that per subject, and a comp
  that's too far for one parcel is the right comp for the next one.
- **Bulk sales are fine to leave in** — four lots at one price on one day get
  collapsed into a single transaction automatically.

## Check it parsed

```bash
python3 -m triage --check-comps
```

Tells you how many rows loaded, how many were unusable and why, and the date
range covered.
