"""
Florida statewide cadastral (FDOR Cadastral 2025).

    .../Florida_Statewide_Cadastral/FeatureServer/0

Verified: Query + Extract, 121 fields, pagination, 10,831,924 parcels statewide.

Two things you must know before trusting this source:

1. ATTRIBUTE-ONLY QUERIES ARE REJECTED. `where=CO_NO=26` returns HTTP 200 with
   an error body — the field is unindexed and a statewide scan is refused.
   Every query here passes a geometry envelope, which uses the spatial index
   and returns in a second or two.

2. IT IS AN ANNUAL ROLL, AND IT LAGS. Measured in a 3-mile box around the
   Woodland subject: 1,395 sales dated 2024, 267 dated 2025, and **zero dated
   2026**. As of late 2026 that makes every comp here 8+ months stale — past
   the method doc's 12-month rule and pressing on the 18-month stretch. This
   is why it does not replace a fresh CSV.

What it uniquely gives you is sale price plus the codes that say whether a sale
was a real arm's-length trade:

    SALE_PRC1/2, SALE_YR1/2, SALE_MO1/2   price and date, two most recent
    QUAL_CD1/2   qualification code — '01'/'02' are qualified sales
    VI_CD1/2     'V' vacant / 'I' improved at time of sale
    M_PAR_SAL1/2 multi-parcel sale flag
    DOR_UC       use code ('000' vacant residential, '096' waste/marsh/swamp)

QUAL_CD and M_PAR_SAL do, natively, the job the method doc does by hand: the
three identical $1,635,000 BOB CT rows in the sample box are one bulk package,
and they are all stamped QUAL_CD='05'.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from ._arcgis import ArcGISError, bbox, features, query, query_all

URL = (
    "https://services9.arcgis.com/Gh9awoU677aKree0/arcgis/rest/services/"
    "Florida_Statewide_Cadastral/FeatureServer/0/query"
)

FIELDS = (
    "PARCEL_ID,CO_NO,PHY_ADDR1,PHY_CITY,PHY_ZIPCD,OWN_NAME,"
    "SALE_PRC1,SALE_YR1,SALE_MO1,QUAL_CD1,VI_CD1,M_PAR_SAL1,"
    "SALE_PRC2,SALE_YR2,SALE_MO2,QUAL_CD2,VI_CD2,M_PAR_SAL2,"
    "DOR_UC,PA_UC,LND_SQFOOT,NO_LND_UNT,LND_UNTS_C,JV,LND_VAL,ASMNT_YR"
)

DUVAL_CO_NO = 26  # DOR county numbers run alphabetically from 11 (Alachua).

QUALIFIED = ("01", "02")            # arm's-length sales
VACANT_DOR_UC = {"000", "010", "040", "070", "099"}
WASTE_DOR_UC = {"096"}              # marsh, swamp, waste land — the floor class

SQFT_PER_ACRE = 43560.0


def _f(v: Any) -> Optional[float]:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def normalize(attrs: Dict[str, Any], centroid: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """One FDOR row -> the flat shape the comping pipeline consumes."""
    price = _f(attrs.get("SALE_PRC1")) or 0.0
    year = int(_f(attrs.get("SALE_YR1")) or 0)
    month_raw = (attrs.get("SALE_MO1") or "").strip()
    try:
        month = int(month_raw)
    except ValueError:
        month = 0
    sqft = _f(attrs.get("LND_SQFOOT")) or 0.0
    qual = (attrs.get("QUAL_CD1") or "").strip()
    uc = (attrs.get("DOR_UC") or "").strip()
    return {
        "parcel_id": (attrs.get("PARCEL_ID") or "").strip(),
        "address": (attrs.get("PHY_ADDR1") or "").strip(),
        "city": (attrs.get("PHY_CITY") or "").strip(),
        "state": "FL",
        "zip": str(int(_f(attrs.get("PHY_ZIPCD")) or 0) or ""),
        "price": price,
        "acres": round(sqft / SQFT_PER_ACRE, 4) if sqft else 0.0,
        "sold_date": "{:04d}-{:02d}-01".format(year, month) if year and 1 <= month <= 12 else "",
        "sale_qual_code": qual,
        "sale_qualified": qual in QUALIFIED,
        "vacant_at_sale": (attrs.get("VI_CD1") or "").strip().upper() == "V",
        "multi_parcel_sale": (attrs.get("M_PAR_SAL1") or "").strip().upper() in ("Y", "1"),
        "use_code": uc,
        "waste_land": uc in WASTE_DOR_UC,
        "just_value": _f(attrs.get("JV")),
        "land_value": _f(attrs.get("LND_VAL")),
        "roll_year": int(_f(attrs.get("ASMNT_YR")) or 0),
        "lat": (centroid or {}).get("y"),
        "lon": (centroid or {}).get("x"),
        "source": "fdor",
    }


def vacant_sales_near(
    lat: float,
    lon: float,
    radius_mi: float = 3.0,
    since_year: int = 2024,
    min_price: float = 1000.0,
    qualified_only: bool = False,
    timeout: float = 90.0,
    limit: int = 1000,
) -> List[Dict[str, Any]]:
    """
    Vacant-land sales in a box around a point.

    `qualified_only` keeps just QUAL_CD 01/02 (arm's length). Leave it off to
    see the unqualified sales too — the bulk packages and the $3k tax-deed
    trades are evidence about the bottom of this market, not noise.
    """
    where = (
        "SALE_PRC1>{:.0f} AND SALE_YR1>={} AND VI_CD1='V'".format(min_price, since_year)
    )
    if qualified_only:
        where += " AND QUAL_CD1 IN ({})".format(",".join("'{}'".format(q) for q in QUALIFIED))

    rows = query_all(
        URL,
        where=where,
        out_fields=FIELDS,
        geometry=bbox(lat, lon, radius_mi),
        return_centroid=True,
        page_size=min(limit, 200),
        max_records=limit,
        timeout=timeout,
    )
    out = []
    for f in rows:
        row = normalize(f.get("attributes", {}), f.get("centroid"))
        if row["price"] > 0 and row["acres"] > 0 and row["sold_date"]:
            out.append(row)
    return out


def roll_vintage(lat: float, lon: float, timeout: float = 60.0) -> Optional[int]:
    """Latest sale year present near a point — i.e. how stale this source is."""
    for year in range(2027, 2021, -1):
        try:
            data = query(
                URL,
                where="SALE_YR1={} AND SALE_PRC1>1000".format(year),
                geometry=bbox(lat, lon, 3.0),
                count_only=True,
                timeout=timeout,
            )
        except ArcGISError:
            return None
        if data.get("count", 0) > 0:
            return year
    return None
