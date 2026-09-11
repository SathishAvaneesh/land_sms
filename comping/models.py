"""
Data model for a comping run.

One rule shapes everything here: a comp is never silently dropped. Every row
that leaves the candidate set carries the reason it left, because the discarded
rows are half the analysis — the $8,500 sale you throw out is what tells you
what unbuildable land actually trades for in this county.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Literal, Optional

# Why the row is not in the priced set. Ordered roughly by how early it applies.
DiscardReason = Literal[
    "bulk_sale_member",   # collapsed into a single transaction with its siblings
    "not_vacant_land",    # improved / commercial — not a land trade
    "floor_class",        # the Duval unbuildable/wet floor: reported, not medianed
    "out_of_acreage_band",
    "out_of_radius",
    "too_old",
    "bad_row",            # unparseable price/acres/date
]

Confidence = Literal["good", "fair", "weak"]


@dataclass
class Subject:
    """The parcel being valued."""

    address: str
    acres: float
    lat: Optional[float] = None
    lon: Optional[float] = None
    city: str = "Jacksonville"
    state: str = "FL"
    zip: Optional[str] = None
    parcel_id: Optional[str] = None
    notes: Optional[str] = None

    @classmethod
    def from_dict(cls, d: dict) -> "Subject":
        try:
            acres = float(d["acres"])
        except (KeyError, TypeError, ValueError):
            raise ValueError("subject needs a numeric 'acres'")
        if acres <= 0:
            raise ValueError(f"subject acres must be > 0, got {acres}")
        if not d.get("address"):
            raise ValueError("subject needs an 'address'")
        lat, lon = d.get("lat"), d.get("lon")
        return cls(
            address=str(d["address"]),
            acres=acres,
            lat=float(lat) if lat not in (None, "") else None,
            lon=float(lon) if lon not in (None, "") else None,
            city=str(d.get("city") or "Jacksonville"),
            state=str(d.get("state") or "FL"),
            zip=str(d["zip"]) if d.get("zip") else None,
            parcel_id=d.get("parcel_id"),
            notes=d.get("notes"),
        )


@dataclass
class Comp:
    """One candidate sale, carrying everything computed about it."""

    address: str
    price: float
    acres: float
    sold: date
    city: str = ""
    state: str = "FL"
    zip: str = ""
    property_type: Optional[str] = None
    parcel_id: Optional[str] = None
    source: str = "csv"

    # ---- filled in by the pipeline
    lat: Optional[float] = None
    lon: Optional[float] = None
    geocode_source: Optional[str] = None   # census | coj | csv | none
    distance_mi: Optional[float] = None
    distance_approx: bool = False          # street centroid, or unknown-but-in-box
    months_old: Optional[float] = None

    kept: bool = True
    discard_reason: Optional[DiscardReason] = None
    discard_note: str = ""
    flags: list[str] = field(default_factory=list)

    # bulk-sale collapse bookkeeping
    bulk_group: Optional[str] = None
    bulk_members: int = 1

    @property
    def price_per_acre(self) -> Optional[float]:
        if not self.acres or self.acres <= 0:
            return None
        return self.price / self.acres

    def discard(self, reason: DiscardReason, note: str = "") -> None:
        # First reason wins: it's the earliest, most specific thing wrong with
        # the row, and it's what the report should explain.
        if self.kept:
            self.kept = False
            self.discard_reason = reason
            self.discard_note = note

    def flag(self, f: str) -> None:
        if f not in self.flags:
            self.flags.append(f)


@dataclass
class SearchStage:
    """One rung of the widening ladder."""

    acre_pct: float     # 0.20 = +/-20%
    radius_mi: float
    months: int

    @property
    def label(self) -> str:
        return f"±{self.acre_pct:.0%} acreage · {self.radius_mi:g} mi · {self.months} mo"


@dataclass
class Valuation:
    """One way of reading the comp set into a number."""

    method: str
    per_acre: Optional[float]
    value: float
    basis: str = ""

    def offer_band(self, lo: float = 0.40, hi: float = 0.60) -> tuple[float, float]:
        return self.value * lo, self.value * hi


@dataclass
class Diagnostics:
    """Deterministic reads on the comp set — computed without a model."""

    n: int = 0
    spread_ratio: Optional[float] = None       # max $/ac over min $/ac
    size_r2: Optional[float] = None            # does acreage explain price?
    recency_r2: Optional[float] = None         # does sale date explain price?
    price_trend_pct: Optional[float] = None    # oldest -> newest, % change
    monotonic_by_date: bool = False
    prices_in_date_order: list[float] = field(default_factory=list)
    lot_priced: bool = False                   # market prices by lot, not by acre
    notes: list[str] = field(default_factory=list)


@dataclass
class Result:
    subject: Subject
    as_of: date
    stage: SearchStage
    stage_index: int
    kept: list[Comp]
    discarded: list[Comp]
    floor_class: list[Comp]
    median_per_acre: Optional[float]
    valuations: list[Valuation]
    headline: Optional[Valuation]
    diagnostics: Diagnostics
    confidence: Confidence
    confidence_notes: list[str] = field(default_factory=list)
    widened: bool = False
    review: Optional[str] = None               # prose from the model pass, if run
