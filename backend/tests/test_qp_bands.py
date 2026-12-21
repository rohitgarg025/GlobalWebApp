"""Quarterly Plan colour bands: validation, self-adjusting ranges, classification.

Run: python -m unittest discover -s tests
"""
import unittest

from fastapi import HTTPException

from app.services import qp_bands as b


def ranges(mins):
    return [(lv["key"], lv["min"], lv["max"]) for lv in b.expand(b.validate(mins))]


class BandTests(unittest.TestCase):
    def test_default_ranges_have_no_gaps(self):
        # each band ends just below the next band's lower limit (max is exclusive except 100%)
        self.assertEqual(ranges(b.DEFAULT), [
            ("blue", 100, None), ("green", 75, 100), ("yellow", 50, 75), ("red", None, 50)])
        incl = [(lv["key"], lv["min_incl"], lv["max_incl"]) for lv in b.expand(b.DEFAULT)]
        self.assertEqual(incl, [("blue", False, False), ("green", True, True),
                                ("yellow", True, False), ("red", True, False)])

    def test_changing_a_limit_adjusts_the_band_below(self):
        self.assertEqual(ranges({"green": 75, "yellow": 45}), [
            ("blue", 100, None), ("green", 75, 100), ("yellow", 45, 75), ("red", None, 45)])
        self.assertEqual(ranges({"green": 80, "yellow": 45})[2], ("yellow", 45, 80))

    def test_three_and_five_levels(self):
        self.assertEqual([k for k, *_ in ranges({"green": 75})], ["blue", "green", "red"])
        self.assertEqual(ranges({"green": 60, "yellow": 30, "orange": 15})[3:], [
            ("orange", 15, 30), ("red", None, 15)])

    def test_decimal_limits(self):
        self.assertEqual(ranges({"green": 60.5, "yellow": 30.25, "orange": 14.5})[1:], [
            ("green", 60.5, 100), ("yellow", 30.25, 60.5), ("orange", 14.5, 30.25), ("red", None, 14.5)])
        self.assertEqual(b.validate({"green": 75.0}), {"green": 75})  # whole numbers stay whole

    def test_invalid_limits_are_rejected(self):
        for bad in ({"yellow": 50}, {"green": 101}, {"green": 100.01}, {"green": 50, "yellow": 50},
                    {"green": 75, "yellow": 80}, {"green": 75, "orange": 20},
                    {"green": 75, "yellow": 0}, {"green": 0}, {"green": 7.555}, {"green": True},
                    {"green": float("nan")}):
            with self.subTest(bad=bad), self.assertRaises(HTTPException):
                b.validate(bad)
        b.validate({"green": 100, "yellow": 99.99, "orange": 0.01})  # tightest valid set

    def test_no_value_falls_between_bands(self):
        mins = b.validate({"green": 60, "yellow": 30, "orange": 15})
        cases = {0.145: "red", 0.1499: "red", 0.15: "orange", 0.2999: "orange", 0.30: "yellow",
                 0.5999: "yellow", 0.60: "green", 1.0: "green", 1.00004: "green", 1.0001: "blue",
                 1.005: "blue", 0.0: "red"}
        for ratio, band in cases.items():
            with self.subTest(ratio=ratio):
                self.assertEqual(b.band_of(ratio, mins), band)

    def test_band_of_uses_the_shown_percentage(self):
        mins = b.validate({"green": 75, "yellow": 14.5})
        self.assertEqual(b.percent(0.14496), 14.5)               # shows as 14.5%
        self.assertEqual(b.band_of(0.14496, mins), "yellow")
        self.assertEqual(b.band_of(0.14494, mins), "red")        # shows as 14.49%
        self.assertEqual(b.band_of(0.3, b.validate({"green": 75})), "red")


if __name__ == "__main__":
    unittest.main()
