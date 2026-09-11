"""
Distance and geocoding.

Vacant-land rows are the hard case: they read `0 HERLONG ROAD`, and the Census
geocoder needs a house number, so it returns nothing. The method doc's answer
was a street-centroid lookup flagged approximate. We have a better one — the
county's own parcel layer, which knows exactly where `0 DUVAL PL` is because it
has the polygon. So the ladder is:

    1. coordinates already on the row      (exact)
    2. US Census one-line geocoder         (exact, free, no key)
    3. COJ parcel layer by street + number (exact — it's the parcel itself)
    4. COJ street centroid, no number      (approximate, flagged)
    5. unknown                             (kept, flagged, see note below)

A row that never resolves is NOT dropped. The comp set came out of a bounded
search, so an unplaceable row is inside the box by construction — that is the
reasoning the Woodland analysis used to keep `0 1st St`, and dropping it would
silently move the median. It is kept and flagged instead.

Results are cached on disk: geocoding the same county over and over is rude and
slow, and it makes reruns non-deterministic when the network is flaky.
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Dict, Optional, Tuple

from .distance import haversine_mi  # noqa: F401  (re-exported)
from .sources import coj
from .sources._arcgis import get_json

CENSUS_URL = "https://geocoding.geo.census.gov/geocoder/locations/onelineaddress"
DEFAULT_CACHE = Path(__file__).resolve().parent.parent / "data" / "geocache.json"

# "0 HERLONG ROAD" / "0000 SOMETHING" — a placeholder house number, not an address.
_NO_NUMBER = re.compile(r"^\s*0+\s+", re.IGNORECASE)


def has_house_number(address: str) -> bool:
    a = (address or "").strip()
    return bool(re.match(r"^\d+", a)) and not _NO_NUMBER.match(a)


class Geocoder:
    """Cached, network-optional address -> (lat, lon, source, approximate)."""

    def __init__(
        self,
        cache_path: Path | str | None = DEFAULT_CACHE,
        allow_network: bool = True,
        use_coj: bool = True,
        timeout: float = 15.0,
    ):
        self.cache_path = Path(cache_path) if cache_path else None
        self.allow_network = allow_network
        self.use_coj = use_coj
        self.timeout = timeout
        self._cache = {}  # type: Dict[str, dict]
        self._dirty = False
        self._load()

    # ---- cache

    def _load(self) -> None:
        if self.cache_path and self.cache_path.exists():
            try:
                self._cache = json.loads(self.cache_path.read_text())
            except (json.JSONDecodeError, OSError):
                self._cache = {}

    def save(self) -> None:
        if self.cache_path and self._dirty:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            self.cache_path.write_text(json.dumps(self._cache, indent=2, sort_keys=True))
            self._dirty = False

    @staticmethod
    def _key(address: str, city: str, state: str, zipc: str) -> str:
        return " | ".join(
            p.strip().upper() for p in (address or "", city or "", state or "", zipc or "")
        )

    # ---- lookup

    def locate(
        self, address: str, city: str = "", state: str = "FL", zipc: str = ""
    ) -> tuple[Optional[float], Optional[float], str, bool]:
        """Returns (lat, lon, source, approximate). source is 'none' on failure."""
        key = self._key(address, city, state, zipc)
        if key in self._cache:
            c = self._cache[key]
            # A cached miss is only trustworthy if it came from a real attempt.
            # An offline run must not poison the cache for later online runs.
            if c.get("lat") is not None or not self.allow_network:
                return c.get("lat"), c.get("lon"), c.get("source", "cache"), c.get("approx", False)

        lat = lon = None
        source, approx = "none", False

        if self.allow_network:
            if has_house_number(address):
                lat, lon = self._census(address, city, state, zipc)
                if lat is not None:
                    source = "census"

            if lat is None and self.use_coj:
                lat, lon, approx = coj.locate_by_address(address, timeout=self.timeout)
                if lat is not None:
                    source = "coj_street" if approx else "coj_parcel"

        # Only record a miss when we actually asked the network; otherwise the
        # next online run would inherit this run's blindness.
        if lat is not None or self.allow_network:
            self._cache[key] = {"lat": lat, "lon": lon, "source": source, "approx": approx}
            self._dirty = True
        return lat, lon, source, approx

    def _census(
        self, address: str, city: str, state: str, zipc: str
    ) -> tuple[Optional[float], Optional[float]]:
        one_line = ", ".join(p for p in (address, city, state, zipc) if p)
        params = {
            "address": one_line,
            "benchmark": "Public_AR_Current",
            "format": "json",
        }
        for attempt in range(2):
            try:
                data = get_json(CENSUS_URL, params, timeout=self.timeout)
                matches = data.get("result", {}).get("addressMatches", [])
                if not matches:
                    return None, None
                c = matches[0]["coordinates"]
                return float(c["y"]), float(c["x"])
            except Exception:
                if attempt == 0:
                    time.sleep(1.0)
                    continue
                return None, None
        return None, None
