"""
Shared ArcGIS REST plumbing.

Deliberately stdlib-only (urllib, not httpx) so `python -m comping` runs on a
bare Python with nothing installed. The operator has a day job; "pip install
first" is a reason not to run the tool.
"""

from __future__ import annotations

import json
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from math import cos, radians
from typing import Any, Dict, List, Optional

USER_AGENT = "delta-wholesaling-comping/1.0 (+land comping; contact via repo owner)"


class ArcGISError(RuntimeError):
    pass


def sql_quote(value: str) -> str:
    """Escape a string for an ArcGIS SQL where-clause literal."""
    return "'" + str(value).replace("'", "''") + "'"


def bbox(lat: float, lon: float, radius_mi: float) -> str:
    """
    WGS84 envelope 'xmin,ymin,xmax,ymax' around a point.

    The method doc's box math: dlat = mi/69, dlon = mi/(69*cos(lat)).
    """
    dlat = radius_mi / 69.0
    dlon = radius_mi / (69.0 * max(cos(radians(lat)), 1e-6))
    return "{},{},{},{}".format(lon - dlon, lat - dlat, lon + dlon, lat + dlat)


def get_json(
    url: str, params: Dict[str, Any], timeout: float = 60.0, retries: int = 2
) -> Dict[str, Any]:
    """
    GET with retries. These are free public endpoints with no SLA — 504s and
    dropped connections are normal under load, and a comping run that dies on
    the first blip is useless. Transient failures back off and retry; a 400 is
    a real problem with the query and raises immediately.
    """
    qs = urllib.parse.urlencode(params)
    req = urllib.request.Request(url + "?" + qs, headers={"User-Agent": USER_AGENT})
    ctx = ssl.create_default_context()
    last = None
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
                body = resp.read().decode("utf-8", "replace")
            try:
                return json.loads(body)
            except ValueError as e:
                raise ArcGISError("non-JSON response: {}".format(e))
        except urllib.error.HTTPError as e:
            last = e
            if e.code < 500:  # 400 means the query is wrong; retrying won't help
                raise ArcGISError("request failed: {}".format(e))
        except (urllib.error.URLError, OSError) as e:
            last = e
        if attempt < retries:
            time.sleep(1.5 * (attempt + 1))
    raise ArcGISError("request failed after {} attempts: {}".format(retries + 1, last))


def query(
    url: str,
    where: str = "1=1",
    out_fields: str = "*",
    geometry: Optional[str] = None,
    return_geometry: bool = False,
    return_centroid: bool = False,
    count_only: bool = False,
    limit: Optional[int] = None,
    offset: Optional[int] = None,
    order_by: Optional[str] = None,
    out_sr: int = 4326,
    timeout: float = 60.0,
) -> Dict[str, Any]:
    params: Dict[str, Any] = {
        "where": where,
        "outFields": out_fields,
        "returnGeometry": str(return_geometry).lower(),
        "outSR": out_sr,
        "f": "json",
    }
    if geometry:
        params.update(
            geometry=geometry,
            geometryType="esriGeometryEnvelope",
            inSR=4326,
            spatialRel="esriSpatialRelIntersects",
        )
    if return_centroid:
        params["returnCentroid"] = "true"
    if count_only:
        params["returnCountOnly"] = "true"
    if limit:
        params["resultRecordCount"] = limit
    if offset:
        params["resultOffset"] = offset
    if order_by:
        # Not optional on the statewide layer: without an explicit sort, any
        # attribute query whose result set is large enough to page is rejected
        # outright with "Invalid query parameters". A 3-mile box (243 rows)
        # fails without it and succeeds with it.
        params["orderByFields"] = order_by

    data = get_json(url, params, timeout=timeout)
    if "error" in data:
        # ArcGIS returns HTTP 200 with an error body. The one that bites: an
        # attribute-only where-clause against the 10.8M-row statewide layer is
        # rejected outright (unindexed full scan). Always pass a geometry.
        err = data["error"]
        msg = err.get("message") or err.get("details") or err
        raise ArcGISError("{} (where={!r})".format(msg, where))
    return data


def features(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    return data.get("features", []) or []


def query_all(
    url: str,
    page_size: int = 200,
    max_records: int = 20000,
    order_by: str = "OBJECTID",
    **kw: Any
) -> List[Dict[str, Any]]:
    """
    Page through a query until the server stops saying there is more.

    `exceededTransferLimit` is the signal. MaxRecordCount is 2000, but that is
    the cap, not a promise: the statewide layer 504s on a 1000-row page of the
    full field list, so the page size starts modest and halves on failure.
    """
    out: List[Dict[str, Any]] = []
    offset = 0
    size = page_size
    while offset < max_records:
        try:
            data = query(url, limit=size, offset=offset, order_by=order_by, **kw)
        except ArcGISError:
            if size <= 25:
                raise
            size = max(25, size // 2)
            continue
        page = features(data)
        out.extend(page)
        if not data.get("exceededTransferLimit") or not page:
            break
        offset += len(page)
    return out
