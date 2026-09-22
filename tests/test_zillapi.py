"""
Zillapi source tests — all offline, no key, no network.

Field names are pinned to a record captured from a real --probe call on
2026-09-22 (see TestLiveShape). The first version of this mapping was guessed
from the docs and got price and sold_date wrong — sold_date badly enough that
every row would have been discarded downstream — so these fixtures use the
real shape, not the guessed one.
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
            "listingAddress": {"street": "0 Bessent Rd", "city": "Jacksonville",
                               "state": "FL", "zipCode": "32218"},
            "listingSoldPrice": {"amount": 42000},
            "lotAreaValue": 0.5, "lotAreaUnit": "acres",
            "dateSold": "2026-08-01",
            "coordinates": {"latitude": 30.48, "longitude": -81.62},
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
        # A sold listing carries both; the sold amount is the comp, and the
        # formatted `price` string must never win over the clean integer.
        row = zillapi._row({
            "listingSoldPrice": {"amount": 30000},
            "listingPrice": {"amount": 99000},
            "price": "$99,000",
        })
        self.assertEqual(row["price"], 30000)


class TestLiveShape(unittest.TestCase):
    """
    Pinned to a record captured from a real --probe call on 2026-09-22.
    The first guessed mapping got price and sold_date wrong; sold_date in
    particular would have discarded every row downstream.
    """

    LIVE = {
        "zpid": "44629708",
        "lotArea": {"unit": "sqft", "value": 6969.6},
        "dateSold": "2026-09-15T07:00:00.000Z",
        "coordinates": {"latitude": 30.264093, "longitude": -81.38741},
        "listingAddress": {"city": "Jacksonville Beach", "state": "FL",
                           "street": "244 32ND Avenue S", "zipCode": "32250"},
        "listingSoldPrice": {"amount": 999000},
        "price": "$999,000",
        "lotAreaValue": 6969.6, "lotAreaUnit": "sqft",
        "streetAddress": "244 32ND Avenue S",
        "address": "244 32ND Avenue S, Jacksonville Beach, FL 32250",
        "latitude": 30.264093, "longitude": -81.38741,
    }

    def test_maps_every_required_field(self):
        r = zillapi._row(self.LIVE)
        self.assertEqual(r["address"], "244 32ND Avenue S")
        self.assertEqual(r["city"], "Jacksonville Beach")
        self.assertEqual(r["zip"], "32250")
        self.assertEqual(r["price"], 999000)          # not the "$999,000" string
        self.assertEqual(r["acres"], 0.16)            # 6969.6 sqft
        self.assertEqual(r["sold_date"], "2026-09-15")  # not the ISO instant
        self.assertEqual((r["lat"], r["lon"]), (30.264093, -81.38741))

    def test_row_survives_the_pipelines_parsers(self):
        from comping.clean import parse_date, parse_money
        r = zillapi._row(self.LIVE)
        self.assertIsNotNone(parse_date(r["sold_date"]), "sold_date must parse or the row is dropped")
        self.assertEqual(parse_money(r["price"]), 999000.0)

    def test_iso_instant_is_trimmed_to_a_date(self):
        self.assertEqual(zillapi._date_only("2026-09-15T07:00:00.000Z"), "2026-09-15")
        self.assertEqual(zillapi._date_only("2026-09-15"), "2026-09-15")
        self.assertIsNone(zillapi._date_only(None))

    def test_address_field_is_a_string_not_an_object(self):
        # `address` is the full one-line address here; the mapping must not
        # accidentally use it as the street line.
        self.assertNotIn(",", zillapi._row(self.LIVE)["address"])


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
                "listingAddress": {"street": "0 Bessent Rd", "city": "Jacksonville",
                                   "state": "FL", "zipCode": "32218"},
                "listingSoldPrice": {"amount": 42000},
                "lotAreaValue": 0.5, "lotAreaUnit": "acres",
                "dateSold": "2026-08-01T07:00:00.000Z",
            }),
            zillapi._row({
                "listingAddress": {"street": "0 Slay Rd", "city": "Jacksonville",
                                   "state": "FL", "zipCode": "32219"},
                "listingSoldPrice": {"amount": 18000},
                "lotArea": {"value": 21780, "unit": "sqft"},
                "dateSold": "2026-07-15T07:00:00.000Z",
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
