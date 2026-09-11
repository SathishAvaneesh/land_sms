"""Great-circle distance. Its own module so both geo.py and the county client
can use it without an import cycle."""

from __future__ import annotations

from math import asin, cos, radians, sin, sqrt

EARTH_MI = 3958.8


def haversine_mi(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Miles between two WGS84 points. The method doc's formula, verbatim."""
    p1, p2 = radians(lat1), radians(lat2)
    dp = radians(lat2 - lat1)
    dl = radians(lon2 - lon1)
    h = sin(dp / 2) ** 2 + cos(p1) * cos(p2) * sin(dl / 2) ** 2
    return 2 * EARTH_MI * asin(sqrt(h))
