"""
Stage 3 tests. Stdlib unittest, no network, no installs:

    python3 -m unittest discover -s tests -v

The headline test is `TestWoodlandReproduction`: it runs the real fixture end
to end and asserts the numbers in docs/deal-13752-woodland-32218.md. If a change
to the method moves those, that is either a bug or a decision someone needs to
make on purpose.
"""

from __future__ import annotations

import os
import sys
import unittest
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from comping import Subject, load_csv, run  # noqa: E402
from comping import clean, filters, value  # noqa: E402
from comping.distance import haversine_mi  # noqa: E402
from comping.models import Comp  # noqa: E402
from comping.report import render_json, render_markdown, render_text  # noqa: E402
from comping.review import diagnose  # noqa: E402
from comping.sources.coj import parse_address  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURE = os.path.join(ROOT, "data", "woodland")
AS_OF = date(2026, 9, 8)  # the date the Woodland writeup was computed


def comp(address="0 Test Rd", price=45000.0, acres=0.27, sold=(2026, 6, 1), **kw):
    c = Comp(address=address, price=price, acres=acres, sold=date(*sold), **kw)
    c.months_old = clean.months_between(c.sold, AS_OF)
    return c


class TestWoodlandReproduction(unittest.TestCase):
    """The brief's definition of done, asserted line by line."""

    @classmethod
    def setUpClass(cls):
        subject = Subject.from_dict(
            {"address": "13752 Woodland Ave", "acres": 0.253, "city": "Jacksonville",
             "zip": "32218", "lat": 30.486885, "lon": -81.626695}
        )
        comps, bad = load_csv(os.path.join(FIXTURE, "comps.csv"), as_of=AS_OF)
        # geocoder=None keeps this offline; unplaceable rows are kept by design.
        cls.result = run(subject, comps, as_of=AS_OF, geocoder=None, extra_discarded=bad)

    def test_five_comps_in_band(self):
        self.assertEqual(len(self.result.kept), 5)

    def test_no_widening_needed(self):
        self.assertEqual(self.result.stage_index, 0)
        self.assertFalse(self.result.widened)

    def test_median_per_acre(self):
        self.assertAlmostEqual(self.result.median_per_acre, 155172.41, places=2)

    def test_median_valuation_and_offer(self):
        v = self.result.valuations[0]
        self.assertTrue(v.method.startswith("Median"))
        self.assertAlmostEqual(v.value, 39259.0, delta=1.0)
        lo, hi = v.offer_band()
        self.assertAlmostEqual(lo, 15703.0, delta=5.0)
        self.assertAlmostEqual(hi, 23555.0, delta=5.0)

    def test_two_freshest_read(self):
        v = [x for x in self.result.valuations if x.method.startswith("Two freshest")][0]
        self.assertAlmostEqual(v.per_acre, 167586.2, delta=1.0)
        self.assertAlmostEqual(v.value, 42399.0, delta=1.0)

    def test_closest_comp_read(self):
        # Offline, so distances come from nothing — the nearest-comp read needs
        # placed comps and is absent. With the cache warm it is $45,540.
        placed = [c for c in self.result.kept if c.distance_mi is not None]
        self.assertEqual(placed, [])

    def test_flat_lot_read_is_headline(self):
        h = self.result.headline
        self.assertIsNotNone(h)
        self.assertTrue(h.method.startswith("Flat lot price"))
        self.assertAlmostEqual(h.value, 45000.0, places=2)

    def test_offer_band_18k_to_27k(self):
        lo, hi = self.result.headline.offer_band()
        self.assertAlmostEqual(lo, 18000.0, places=2)
        self.assertAlmostEqual(hi, 27000.0, places=2)

    def test_size_does_not_explain_price(self):
        self.assertLess(self.result.diagnostics.size_r2, 0.05)

    def test_date_does_explain_price(self):
        self.assertGreater(self.result.diagnostics.recency_r2, 0.5)

    def test_spread_ratio_matches_writeup(self):
        self.assertAlmostEqual(self.result.diagnostics.spread_ratio, 1.39, places=2)

    def test_price_trend_is_monotonic_and_rising(self):
        d = self.result.diagnostics
        self.assertTrue(d.monotonic_by_date)
        self.assertAlmostEqual(d.price_trend_pct, 28.6, delta=0.2)

    def test_confidence_is_good(self):
        self.assertEqual(self.result.confidence, "good")

    def test_kirk_road_kept_as_marginal_stretch(self):
        kirk = [c for c in self.result.kept if "Kirk" in c.address][0]
        self.assertAlmostEqual(kirk.months_old, 12.29, places=1)
        self.assertIn("recency_stretch", kirk.flags)

    def test_robena_is_floor_class_not_a_comp(self):
        self.assertEqual(len(self.result.floor_class), 1)
        self.assertIn("Robena", self.result.floor_class[0].address)

    def test_improved_and_commercial_rows_discarded(self):
        reasons = {c.address: c.discard_reason for c in self.result.discarded}
        self.assertEqual(reasons["1516 Norman Ave"], "not_vacant_land")
        self.assertEqual(reasons["15713 S Northside Dr"], "not_vacant_land")

    def test_out_of_band_and_stale_rows_discarded_with_reasons(self):
        reasons = {c.address: c.discard_reason for c in self.result.discarded}
        self.assertEqual(reasons["0 Farm Rd"], "out_of_acreage_band")
        self.assertEqual(reasons["13150 Duval Ct W"], "out_of_acreage_band")
        self.assertEqual(reasons["0 Gossett St"], "too_old")

    def test_every_discarded_row_explains_itself(self):
        for c in self.result.discarded + self.result.floor_class:
            self.assertTrue(c.discard_note, "{} has no reason".format(c.address))

    def test_text_and_markdown_show_the_median(self):
        for render in (render_text, render_markdown):
            self.assertIn("155,172", render(self.result))

    def test_json_round_trips_the_numbers(self):
        import json
        d = json.loads(render_json(self.result))
        self.assertAlmostEqual(d["median_per_acre"], 155172.41, places=2)
        self.assertEqual(d["headline"]["value"], 45000.0)
        self.assertEqual(d["headline"]["offer_low"], 18000.0)
        self.assertEqual(d["headline"]["offer_high"], 27000.0)
        self.assertEqual(len(d["comps"]), 5)
        self.assertEqual(len(d["floor_class"]), 1)
        self.assertEqual(d["confidence"], "good")


class TestBulkSaleCollapse(unittest.TestCase):
    def setUp(self):
        self.subject = Subject(address="s", acres=0.27)

    def test_same_price_date_street_collapses_to_one(self):
        comps = [
            comp("101 Bob Ct", 1635000, 0.261, (2026, 2, 10)),
            comp("103 Bob Ct", 1635000, 0.272, (2026, 2, 10)),
            comp("105 Bob Ct", 1635000, 0.320, (2026, 2, 10)),
        ]
        collapsed = clean.collapse_bulk_sales(comps, self.subject)
        self.assertEqual(collapsed, 2)
        self.assertEqual(sum(1 for c in comps if c.kept), 1)

    def test_survivor_is_nearest_the_subject_acreage(self):
        comps = [
            comp("101 Bob Ct", 100000, 0.90, (2026, 2, 10)),
            comp("103 Bob Ct", 100000, 0.28, (2026, 2, 10)),
        ]
        clean.collapse_bulk_sales(comps, self.subject)
        self.assertTrue(comps[1].kept)
        self.assertIn("bulk_sale_representative", comps[1].flags)

    def test_different_streets_are_not_a_package(self):
        comps = [
            comp("101 Bob Ct", 45000, 0.27, (2026, 2, 10)),
            comp("101 Ann Rd", 45000, 0.27, (2026, 2, 10)),
        ]
        self.assertEqual(clean.collapse_bulk_sales(comps, self.subject), 0)

    def test_different_dates_are_not_a_package(self):
        comps = [
            comp("101 Bob Ct", 45000, 0.27, (2026, 2, 10)),
            comp("103 Bob Ct", 45000, 0.27, (2026, 3, 11)),
        ]
        self.assertEqual(clean.collapse_bulk_sales(comps, self.subject), 0)

    def test_drop_all_removes_the_whole_package(self):
        comps = [
            comp("101 Bob Ct", 45000, 0.27, (2026, 2, 10)),
            comp("103 Bob Ct", 45000, 0.27, (2026, 2, 10)),
        ]
        clean.collapse_bulk_sales(comps, self.subject, drop_all=True)
        self.assertEqual(sum(1 for c in comps if c.kept), 0)


class TestFloorClass(unittest.TestCase):
    def _set(self, extra):
        base = [comp("{} Main St".format(i), 45000, 0.27, (2026, 6, 1)) for i in range(5)]
        return base + [extra]

    def test_absolute_price_band_catches_robena(self):
        robena = comp("0 Robena Rd", 8500, 0.27, (2023, 11, 15))
        comps = self._set(robena)
        floor = clean.flag_floor_class(comps)
        self.assertEqual([c.address for c in floor], ["0 Robena Rd"])
        self.assertFalse(robena.kept)

    def test_per_acre_band_catches_a_large_cheap_parcel(self):
        wet = comp("0 Marsh Rd", 40000, 8.0, (2026, 6, 1))  # $5,000/acre
        floor = clean.flag_floor_class(self._set(wet))
        self.assertIn("0 Marsh Rd", [c.address for c in floor])

    def test_relative_test_catches_a_fraction_of_the_median(self):
        # $12,000 total and $24,000/acre: outside both absolute bands, but a
        # sixth of the surrounding median.
        odd = comp("0 Landlocked Ln", 12000, 0.5, (2026, 6, 1))
        floor = clean.flag_floor_class(self._set(odd))
        self.assertIn("0 Landlocked Ln", [c.address for c in floor])

    def test_normal_comps_are_not_floor_class(self):
        comps = [comp("{} Main St".format(i), 45000, 0.27, (2026, 6, 1)) for i in range(5)]
        self.assertEqual(clean.flag_floor_class(comps), [])

    def test_floor_class_is_excluded_from_the_median(self):
        comps = self._set(comp("0 Robena Rd", 8500, 0.27, (2023, 11, 15)))
        clean.flag_floor_class(comps)
        kept = [c for c in comps if c.kept]
        self.assertAlmostEqual(value.median_per_acre(kept), 45000 / 0.27, places=2)


class TestNonLandDetection(unittest.TestCase):
    def test_price_outlier_flagged_as_probable_structure(self):
        comps = [comp("{} Main St".format(i), 45000, 0.27, (2026, 6, 1)) for i in range(5)]
        house = comp("1516 Norman Ave", 247200, 0.24, (2026, 3, 14))
        comps.append(house)
        out = clean.flag_non_land(comps)
        self.assertEqual([c.address for c in out], ["1516 Norman Ave"])
        self.assertIn("verify", house.discard_note)

    def test_explicit_property_type_is_honoured(self):
        c = comp("9 Any St", 45000, 0.27, (2026, 6, 1), property_type="Single Family")
        clean.flag_non_land([c])
        self.assertEqual(c.discard_reason, "not_vacant_land")

    def test_ordinary_variation_survives(self):
        comps = [comp("{} Main St".format(i), 45000 + i * 3000, 0.27, (2026, 6, 1)) for i in range(5)]
        self.assertEqual(clean.flag_non_land(comps), [])


class TestReferenceMedianIsSizeComparable(unittest.TestCase):
    """
    Regression: $/acre falls steeply with lot size, so the reference median for
    the outlier and floor-class tests must be taken over size-comparable
    parcels. Mixing a few hundred rural tracts into the pool (which --fdor does)
    otherwise moves it enough to break both tests on the real comps.
    """

    def setUp(self):
        self.subject = Subject(address="s", acres=0.27)
        self.quarter_acre = [comp("{} Main St".format(i), 45000, 0.27, (2026, 6, 1)) for i in range(5)]
        # Rural tracts: cheap per acre, nothing to do with a quarter-acre lot.
        self.rural = [comp("{} Ranch Rd".format(i), 10000, 30.0, (2026, 6, 1)) for i in range(20)]

    def test_band_restriction_ignores_incomparable_parcels(self):
        pool = self.quarter_acre + self.rural
        unrestricted = clean.provisional_median_per_acre(pool)
        restricted = clean.provisional_median_per_acre(pool, self.subject)
        self.assertAlmostEqual(restricted, 45000 / 0.27, places=2)
        self.assertNotAlmostEqual(unrestricted, restricted, places=2)

    def test_outlier_still_caught_in_a_heterogeneous_pool(self):
        house = comp("1516 Norman Ave", 247200, 0.24, (2026, 3, 14))
        pool = self.quarter_acre + self.rural + [house]
        out = clean.flag_non_land(pool, subject=self.subject)
        self.assertIn("1516 Norman Ave", [c.address for c in out])

    def test_real_comps_survive_a_heterogeneous_pool(self):
        pool = self.quarter_acre + self.rural
        clean.flag_floor_class(pool, subject=self.subject)
        for c in self.quarter_acre:
            self.assertTrue(c.kept, "{} was wrongly discarded".format(c.address))

    def test_falls_back_to_the_whole_set_when_the_band_is_thin(self):
        pool = [comp("0 Only Rd", 45000, 0.27, (2026, 6, 1))] + self.rural
        self.assertIsNotNone(clean.provisional_median_per_acre(pool, self.subject))


class TestWideningLadder(unittest.TestCase):
    def setUp(self):
        self.subject = Subject(address="s", acres=1.0, lat=30.0, lon=-81.6)

    def test_stops_at_the_first_rung_that_reaches_three(self):
        comps = [comp("{} A St".format(i), 50000, 1.0, (2026, 6, 1)) for i in range(3)]
        _, stage, idx = filters.search(comps, self.subject)
        self.assertEqual(idx, 0)
        self.assertEqual(stage.acre_pct, 0.20)

    def test_widens_acreage_before_radius(self):
        # In band at +/-30% but not +/-20%; all well inside 3 miles.
        comps = [comp("{} A St".format(i), 50000, 1.25, (2026, 6, 1)) for i in range(3)]
        for c in comps:
            c.distance_mi = 0.5
        _, stage, idx = filters.search(comps, self.subject)
        self.assertEqual(idx, 1)
        self.assertEqual(stage.acre_pct, 0.30)
        self.assertEqual(stage.radius_mi, 3.0)

    def test_widens_radius_before_time(self):
        comps = [comp("{} A St".format(i), 50000, 1.0, (2026, 6, 1)) for i in range(3)]
        for c in comps:
            c.distance_mi = 4.2  # inside 5, outside 3
        _, stage, idx = filters.search(comps, self.subject)
        self.assertEqual(stage.radius_mi, 5.0)
        self.assertEqual(stage.months, 12)

    def test_time_widens_last(self):
        comps = [comp("{} A St".format(i), 50000, 1.0, (2025, 4, 1)) for i in range(3)]
        for c in comps:
            c.distance_mi = 0.5
        _, stage, idx = filters.search(comps, self.subject)
        self.assertEqual(idx, 4)
        self.assertEqual(stage.months, 18)

    def test_uses_the_widest_rung_when_nothing_reaches_three(self):
        comps = [comp("0 A St", 50000, 9.0, (2019, 1, 1))]
        kept, stage, idx = filters.search(comps, self.subject)
        self.assertEqual(idx, len(filters.STAGES) - 1)
        self.assertEqual(kept, [])


class TestRuleBoundaries(unittest.TestCase):
    def setUp(self):
        self.subject = Subject(address="s", acres=1.0, lat=30.0, lon=-81.6)
        self.stage = filters.STAGES[0]

    def _keeps(self, c):
        return bool(filters.apply_stage([c], self.subject, self.stage, record=False))

    def test_acreage_band_edges_are_inclusive(self):
        self.assertTrue(self._keeps(comp(acres=0.80)))
        self.assertTrue(self._keeps(comp(acres=1.20)))
        self.assertFalse(self._keeps(comp(acres=0.7999)))
        self.assertFalse(self._keeps(comp(acres=1.2001)))

    def test_radius_ceiling(self):
        c = comp(acres=1.0); c.distance_mi = 3.0
        self.assertTrue(self._keeps(c))
        c2 = comp(acres=1.0); c2.distance_mi = 3.01
        self.assertFalse(self._keeps(c2))

    def test_recency_grace_keeps_a_marginal_comp(self):
        c = comp(acres=1.0); c.months_old = 12.3
        self.assertTrue(self._keeps(c))

    def test_recency_grace_has_a_limit(self):
        c = comp(acres=1.0); c.months_old = 12.7
        self.assertFalse(self._keeps(c))

    def test_unknown_distance_is_kept_not_dropped(self):
        c = comp(acres=1.0)
        self.assertIsNone(c.distance_mi)
        self.assertTrue(self._keeps(c))


class TestCsvParsing(unittest.TestCase):
    def test_money_formats(self):
        for raw, want in [("$45,000", 45000.0), ("45000", 45000.0),
                          ("$1,635,000.00", 1635000.0), ("", None), ("n/a", None)]:
            self.assertEqual(clean.parse_money(raw), want, raw)

    def test_date_formats(self):
        for raw, want in [("06/05/2026", date(2026, 6, 5)), ("2025-11-17", date(2025, 11, 17)),
                          ("Jun 5, 2026", date(2026, 6, 5)), ("2026-06", date(2026, 6, 1))]:
            self.assertEqual(clean.parse_date(raw), want, raw)

    def test_header_aliases(self):
        cols = clean.map_headers(["Property Address", "Sale Price", "Lot Size (Acres)", "Date Sold"])
        self.assertEqual(cols["address"], "Property Address")
        self.assertEqual(cols["price"], "Sale Price")
        self.assertEqual(cols["acres"], "Lot Size (Acres)")
        self.assertEqual(cols["sold_date"], "Date Sold")

    def test_months_between_matches_the_writeup(self):
        self.assertAlmostEqual(clean.months_between(date(2026, 6, 5), AS_OF), 3.1, places=1)
        self.assertAlmostEqual(clean.months_between(date(2025, 8, 30), AS_OF), 12.3, places=1)

    def test_unusable_rows_are_reported_not_silently_dropped(self):
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False, newline="") as fh:
            fh.write("address,price,acres,sold_date\n")
            fh.write("0 Good Rd,45000,0.27,2026-06-01\n")
            fh.write("0 NoPrice Rd,,0.27,2026-06-01\n")
            fh.write("0 NoDate Rd,45000,0.27,\n")
            path = fh.name
        try:
            good, bad = load_csv(path, as_of=AS_OF)
            self.assertEqual(len(good), 1)
            self.assertEqual(len(bad), 2)
            self.assertTrue(all(c.discard_reason == "bad_row" for c in bad))
            self.assertIn("no usable price", bad[0].discard_note)
        finally:
            os.unlink(path)

    def test_missing_required_column_is_an_error(self):
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False, newline="") as fh:
            fh.write("acres,sold_date\n0.27,2026-06-01\n")
            path = fh.name
        try:
            with self.assertRaises(clean.CompDataError):
                load_csv(path)
        finally:
            os.unlink(path)


class TestMath(unittest.TestCase):
    def test_median_not_mean(self):
        self.assertEqual(clean.median([1, 2, 3, 4, 100]), 3)
        self.assertEqual(clean.median([1, 2, 3, 4]), 2.5)
        self.assertIsNone(clean.median([]))

    def test_haversine_against_a_known_pair(self):
        # Subject to 224 New Berlin Rd; the writeup says 1.70 mi.
        d = haversine_mi(30.486885, -81.626695, 30.46262681, -81.6311827)
        self.assertAlmostEqual(d, 1.70, places=2)

    def test_offer_band(self):
        lo, hi = value.offer_band(45000)
        self.assertEqual((lo, hi), (18000.0, 27000.0))

    def test_diagnose_needs_no_model(self):
        comps = [comp("a", 35000, 0.27, (2025, 8, 30)), comp("b", 42500, 0.27, (2025, 11, 17)),
                 comp("c", 45000, 0.25, (2026, 4, 30))]
        d = diagnose(comps)
        self.assertTrue(d.monotonic_by_date)
        self.assertIsNotNone(d.spread_ratio)


class TestAddressParsing(unittest.TestCase):
    def test_splits_the_pieces_coj_indexes(self):
        cases = {
            "0 W DUVAL PL": ("0", "W", "DUVAL", "PL"),
            "224 NEW BERLIN RD": ("224", "", "NEW BERLIN", "RD"),
            "104-1 Kirk Rd": ("104", "", "KIRK", "RD"),
            "13752 Woodland Ave": ("13752", "", "WOODLAND", "AVE"),
        }
        for addr, want in cases.items():
            p = parse_address(addr)
            self.assertEqual((p["number"], p["dir"], p["name"], p["type"]), want, addr)


class TestSubParcelAddresses(unittest.TestCase):
    """A '104-1' address must not be verified against parcel '104'."""

    def test_sub_parcel_suffix_is_kept_separate(self):
        p = parse_address("104-1 Kirk Rd")
        self.assertEqual(p["number"], "104")
        self.assertEqual(p["sub"], "1")

    def test_plain_address_has_no_sub(self):
        self.assertEqual(parse_address("224 New Berlin Rd")["sub"], "")


class TestSubjectValidation(unittest.TestCase):
    def test_rejects_missing_acres(self):
        with self.assertRaises(ValueError):
            Subject.from_dict({"address": "x"})

    def test_rejects_zero_acres(self):
        with self.assertRaises(ValueError):
            Subject.from_dict({"address": "x", "acres": 0})

    def test_rejects_missing_address(self):
        with self.assertRaises(ValueError):
            Subject.from_dict({"acres": 1.0})


if __name__ == "__main__":
    unittest.main()
