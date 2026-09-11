# Woodland Dr fixture

The worked example from `docs/deal-13752-woodland-32218.md`, used as the
regression test for the comping module (`tests/test_comping.py`).

```bash
python3 -m comping data/woodland/subject.json data/woodland/comps.csv --as-of 2026-09-08
```

`--as-of 2026-09-08` is the date the writeup was computed; it is what makes the
comp ages match (3.1 / 4.3 / 9.7 / 11.4 / 12.3 months). Without it the ages, and
therefore the recency filter, drift with today's date.

## Provenance — read before trusting these rows

The five kept comps and the six discarded ones are transcribed from the writeup.
Where the writeup gives a price and acreage, those are its numbers.

**Some values are reconstructed**, because the writeup records only `$/acre` for
a few discarded rows:

| Row | Reconstructed | Basis |
|---|---|---|
| `1516 Norman Ave` | price, acres | writeup gives only $1.03M/acre |
| `15713 S Northside Dr` | price, acres | writeup gives only $1.56M/acre |
| `13150 Duval Ct W` | price | writeup gives only acreage and age |
| `0 Farm Rd` | price | derived from its $119,048/acre and 0.42 ac |
| exact sale dates for the discarded rows | day of month | writeup gives month and age only |

None of these affect the headline numbers — every one of them is discarded
before the median is taken — but they are **not** county records and should not
be cited as such. The kept five are what the assertions rest on.
