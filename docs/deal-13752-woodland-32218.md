# Comp analysis — 13752 Woodland, Jacksonville FL 32218

**Subject:** 0.253 acres · 30.486885, -81.626695
*Address note: given as Woodland Ave; geocoder matched Woodland **Dr**, 32218. Confirm before acting.*

**Search:** vacant land · sold ≤12 mo (18 stretch) · acreage 0.202–0.304 (±20%) · 5 mi · price low→high

## Final comp set

Ordered by sale date, newest first.

| Comp | Sold | Age | Acres | Price | $/acre | Dist |
|---|---|---:|---:|---:|---:|---:|
| 224 New Berlin Rd | 06/05/2026 | 3.1 mo | 0.29 | $45,000 | $155,172 | 1.70 mi |
| 13721 Hollings St | 04/30/2026 | 4.3 mo | 0.25 | $45,000 | $180,000 | 0.27 mi |
| 0 W Duval Pl | 11/17/2025 | 9.7 mo | 0.27 | $42,500 | $157,407 | — |
| 0 1st St | 09/26/2025 | 11.4 mo | 0.27 | $35,000 | $129,630 | — |
| 104-1 Kirk Rd | 08/30/2025 | 12.3 mo | 0.27 | $35,000 | $129,630 | 1.95 mi |

## The finding: this market prices by lot, not by acre

Read the raw prices in date order: **$35,000 → $35,000 → $42,500 → $45,000 → $45,000.**

Two things fall out:

1. **Size explains almost nothing.** The two most recent sales are both exactly $45,000 despite being 0.25 and 0.29 acres — a 16% size difference with zero price difference. The three 0.27-acre sales range $35,000–$42,500 with size held constant. Within the quarter-acre band, buyers are paying for *a lot*, not for acreage.
2. **Date explains almost everything.** Clean monotonic rise over twelve months, roughly $35k → $45k (~29%).

This means the $/acre median **understates** current value: it averages year-old prices into a rising market, and it introduces acreage noise that isn't real.

## Valuation

| Method | Value | Offer 40–60% |
|---|---:|---:|
| Median $/acre, all 5 ($155,172/ac) | $39,259 | $15,700 – $23,600 |
| Two freshest ($167,586/ac) | $42,399 | $17,000 – $25,400 |
| **Flat lot price, recent pair** | **~$45,000** | **$18,000 – $27,000** |
| Closest comp only (Hollings, 0.27 mi) | $45,540 | $18,200 – $27,300 |

**Use ~$45,000 market value, offer $18,000–$27,000.** Three independent reads — the two most recent sales, the nearest comp, and the top of the $/acre range — all land at $45,000–$45,540.

## Confidence

Good. Five comps, 1.39x spread, all within 12 months (Kirk Rd at 12.3 is a marginal stretch), all in the acreage band, nearest at 0.27 mi. Estimate moved $282 when a fifth comp was added — converged, not fragile.

Weaknesses: `0 1st St` and `0 W Duval Pl` are street-only addresses Census won't geocode, so their distances are unknown (they're inside the 5-mile box by construction). Both are also on the older/cheaper end, so they're the ones dragging the $/acre median down.

## Discarded, and why they mattered

- **0 Gossett St** — $37,542 / 0.26 ac, Sept 2023 (35.8 mo). Too stale, but at $144,392/ac it sits mid-range, so the market wasn't wildly different three years ago.
- **0 Robena Rd** — $8,500 / 0.27 ac, Nov 2023. $31,481/ac, a quarter of everything else. Third rock-bottom sale seen across Duval (with 0 Charmayn at $10,526/ac and 8845 Herlong at $6,522/ac). **There is a consistent floor class of Duval land trading at $3k–$10k regardless of size — unbuildable, landlocked, or wet.** Directly relevant to any swampy subject.
- **13150 Duval Ct W** (0.45 ac, 25.4 mo) and **0 Farm Rd** (0.42 ac, 2.1 mo) — outside the acreage band. Farm Rd at $119,048/ac confirms per-acre price falls as lots get bigger.
- **1516 Norman Ave** ($1.03M/ac) and **15713 S Northside Dr** ($1.56M/ac) — not vacant-land trades. S Northside is a commercial corridor; these are improved or commercial-use.
