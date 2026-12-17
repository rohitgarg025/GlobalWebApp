"""Quarterly Plan colour bands: validation, self-adjusting ranges, classification.

Run: python -m unittest discover -s tests
"""
import unittest

from fastapi import HTTPException

from app.services import qp_bands as b


def ranges(mins):
    return [(lv["key"], lv["min"], lv["max"]) for lv in b.expand(b.validate(mins))]


class BandTests(unittest.TestCase):
    def test_default_ranges_never_overlap(self):
        self.assertEqual(ranges(b.DEFAULT), [
            ("blue", 101, None), ("green", 75, 100), ("yellow", 50, 74), ("red", None, 49)])

    def test_changing_a_limit_adjusts_the_band_below(self):
        self.assertEqual(ranges({"green": 75, "yellow": 45}), [
            ("blue", 101, None), ("green", 75, 100), ("yellow", 45, 74), ("red", None, 44)])
        self.assertEqual(ranges({"green": 80, "yellow": 45})[2], ("yellow", 45, 79))

    def test_three_and_five_levels(self):
        self.assertEqual([k for k, *_ in ranges({"green": 75})], ["blue", "green", "red"])
        self.assertEqual(ranges({"green": 75, "yellow": 50, "orange": 25})[3:], [
            ("orange", 25, 49), ("red", None, 24)])

    def test_invalid_limits_are_rejected(self):
        for bad in ({"yellow": 50}, {"green": 101}, {"green": 50, "yellow": 50},
                    {"green": 75, "yellow": 80}, {"green": 75, "orange": 20},
                    {"green": 75, "yellow": 0}, {"green": 7.5}, {"green": True}):
            with self.subTest(bad=bad), self.assertRaises(HTTPException):
                b.validate(bad)

    def test_band_of_uses_the_shown_whole_percentage(self):
        mins = b.validate(b.DEFAULT)
        self.assertEqual(b.band_of(1.0, mins), "green")      # exactly 100% is not above plan
        self.assertEqual(b.band_of(1.004, mins), "green")    # shows as 100%
        self.assertEqual(b.band_of(1.006, mins), "blue")     # shows as 101%
        self.assertEqual(b.band_of(0.75, mins), "green")
        self.assertEqual(b.band_of(0.744, mins), "yellow")   # shows as 74%
        self.assertEqual(b.band_of(0.49, mins), "red")
        self.assertEqual(b.band_of(0.3, b.validate({"green": 75})), "red")


if __name__ == "__main__":
    unittest.main()
