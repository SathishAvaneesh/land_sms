"""
Zillapi source tests — all offline, no key, no network.

The live response shape is unconfirmed (see the module docstring), so what
these pin is the part that is ours: unit normalization, field mapping, and
that what we write is something the existing comping pipeline can actually
read. The mapping itself gets corrected against reality via --probe.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from comping import load_csv
from comping.sources import zillapi


class TestAcreNormalization(unittest.TestCase):
    def test_explicit_acre_unit_is_trusted(self):
        self.assertEqual(zillapi._acres({"lotAreaValue": 2.5, "lotAreaUnit": "acres"}), 2.5)

    def test_explicit_sqft_unit_is_converted(self):
        self.assertEqual(zillapi._acres({"lotAreaValue": 43560, "lotAreaUnit": "sqft"}), 1.0)

    def test_bare_large_number_is_assumed_sqft(self):
        # A quarter-acre lot reported as 10890 sqft must not become 10890 acres.
        self.assertEqual(zillapi._acres({"lotSize": 10890}), 0.25)

    def test_bare_small_number_is_assumed_acres(self):
        self.assertEqual(zillapi._acres({"lotSize": 0.75}), 0.75)

    def test_missing_or_junk_is_none(self):
        self.assertIsNone(zillapi._acres({}))
        self.assertIsNone(zillapi._acres({"lotSize": "n/a"}))
        self.assertIsNone(zillapi._acres({"lotSize": 0}))
        self.assertIsNone(zillapi._acres({"lotSize": -5}))

    def test_comma_formatted_value(self):
        self.assertEqual(zillapi._acres({"lotSize": "43,560"}), 1.0)


class TestFieldPicking(unittest.TestCase):
    def test_first_walks_dotted_paths(self):
        d = {"address": {"streetAddress": "0 Main St"}}
        self.assertEqual(zillapi._first(d, "address.streetAddress"), "0 Main St")

    def test_first_falls_through_to_later_paths(self):
        d = {"streetAddress": "0 Main St"}
        self.assertEqual(zillapi._first(d, "address.streetAddress", "streetAddress"), "0 Main St")

    def test_first_skips_empty_values(self):
        d = {"a": "", "b": None, "c": [], "d": "found"}
        self.assertEqual(zillapi._first(d, "a", "b", "c", "d"), "found")

    def test_first_returns_none_when_nothing_matches(self):
        self.assertIsNone(zillapi._first({"x": 1}, "y", "z.w"))


class TestRowMapping(unittest.TestCase):
    def test_maps_a_nested_listing(self):
        row = zillapi._row({
            "zpid": "123",
            "address": {"streetAddress": "0 Bessent Rd", "city": "Jacksonville",
                        "state": "FL", "zipcode": "32218"},
            "price": 42000,
            "lotAreaValue": 0.5, "lotAreaUnit": "acres",
            "dateSold": "2026-08-01",
            "latitude": 30.48, "longitude": -81.62,
        })
        self.assertEqual(row["address"], "0 Bessent Rd")
        self.assertEqual(row["city"], "Jacksonville")
        self.assertEqual(row["zip"], "32218")
        self.assertEqual(row["price"], 42000)
        self.assertEqual(row["acres"], 0.5)
        self.assertEqual(row["sold_date"], "2026-08-01")
        self.assertEqual(row["type"], "Lot")
        self.assertEqual(row["source"], "zillapi")
        self.assertEqual((row["lat"], row["lon"]), (30.48, -81.62))

    def test_state_defaults_to_fl(self):
        self.assertEqual(zillapi._row({})["state"], "FL")

    def test_sold_price_preferred_over_list_price(self):
        row = zillapi._row({"lastSold": {"price": 30000}, "price": 99000})
        self.assertEqual(row["price"], 30000)


class TestResponseShapes(unittest.TestCase):
    def test_bare_list(self):
        self.assertEqual(zillapi._listings([{"zpid": 1}]), [{"zpid": 1}])

    def test_data_list(self):
        self.assertEqual(zillapi._listings({"data": [{"zpid": 1}]}), [{"zpid": 1}])

    def test_data_results(self):
        self.assertEqual(zillapi._listings({"data": {"results": [{"zpid": 1}]}}), [{"zpid": 1}])

    def test_unknown_shape_fails_loudly_naming_the_keys(self):
        with self.assertRaises(zillapi.ZillapiError) as ctx:
            zillapi._listings({"surprise": {"nested": 1}, "request_id": "x"})
        # The error must name what we actually got, or the first live call
        # teaches us nothing.
        self.assertIn("surprise", str(ctx.exception))


class TestCsvFeedsThePipeline(unittest.TestCase):
    def test_written_csv_loads_through_comping(self):
        rows = [
            zillapi._row({
                "address": {"streetAddress": "0 Bessent Rd", "city": "Jacksonville",
                            "state": "FL", "zipcode": "32218"},
                "price": 42000, "lotAreaValue": 0.5, "lotAreaUnit": "acres",
                "dateSold": "2026-08-01",
            }),
            zillapi._row({
                "address": {"streetAddress": "0 Slay Rd", "city": "Jacksonville",
                            "state": "FL", "zipcode": "32219"},
                "price": 18000, "lotSize": 21780, "dateSold": "2026-07-15",
            }),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "comps.csv")
            zillapi.write_csv(rows, path)
            good, bad = load_csv(path, as_of=date(2026, 9, 22))

        self.assertEqual(len(good), 2, "generated CSV must be usable by the existing pipeline")
        self.assertEqual(bad, [])
        self.assertEqual(good[1].acres, 0.5)  # 21780 sqft -> 0.5 ac


if __name__ == "__main__":
    unittest.main()
