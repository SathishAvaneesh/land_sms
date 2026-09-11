"""
Free public parcel data. No keys, no per-call metering, no TOS problem.

Two endpoints, and they are good at opposite things — see docs/arcgis-findings.md
for the measurements behind this:

  coj  — City of Jacksonville parcel layer. CURRENT (sale dates into 2026),
         and it carries owner name, acreage, zoning, flood zone and WGS84
         coordinates as plain attributes. It has NO sale price.

  fdor — Florida statewide cadastral. HAS sale price, plus the qualification
         and vacant/improved codes that tell you whether a sale was arm's
         length. But it is an annual roll: the 2025 roll contains zero 2026
         sales, so every comp from it is at least ~8 months stale.

Neither one alone gives you current sale prices, which is why the comping
module takes a CSV as its primary input. These are for verification and for
padding a thin comp set, not for replacing the CSV.
"""

from . import coj, fdor  # noqa: F401
