"""Beam reader parsing (drawing → beam callouts) and the cutting-stock optimiser.

Run: python -m unittest discover -s tests
"""
import unittest

from app.services.bbs.optimiser import Piece, optimise
from app.services.bbs.reader import CALLOUT_RE, MARK_RE, STIRRUP_RE, _poly_legs


class OptimiserTests(unittest.TestCase):
    def test_every_piece_is_cut_and_nothing_extra(self):
        pieces = [Piece(4850, 7, "T1"), Piece(2100, 9, "E1"), Piece(1224, 40, "S1")]
        plan = optimise(12, pieces)
        cut = sorted(c for p in plan.patterns for _ in range(p.repeat) for c in p.cuts)
        expected = sorted([4850] * 7 + [2100] * 9 + [1224] * 40)
        self.assertEqual(cut, expected)
        # every pattern fits its bar
        self.assertTrue(all(sum(p.cuts) <= p.stock_length for p in plan.patterns))

    def test_optimised_beats_or_matches_uncut_ordering(self):
        pieces = [Piece(4850, 7), Piece(2100, 9), Piece(1224, 40), Piece(7300, 5)]
        plan = optimise(12, pieces)
        self.assertLessEqual(plan.new_bars, plan.baseline_bars)
        self.assertLessEqual(plan.wastage_pct, plan.baseline_wastage_pct)
        lower_bound = -(-sum(p.length * p.qty for p in pieces) // 12000)
        self.assertGreaterEqual(plan.new_bars, lower_bound)

    def test_perfect_fit(self):
        plan = optimise(16, [Piece(6000, 4), Piece(4000, 3)])
        self.assertEqual(plan.new_bars, 3)            # 2×(6+6) + 1×(4+4+4)
        self.assertEqual(plan.scrap_m, 0)

    def test_site_offcuts_used_before_new_bars(self):
        plan = optimise(12, [Piece(2500, 2)], offcuts=[5200])
        self.assertEqual(plan.new_bars, 0)
        self.assertEqual(plan.offcuts_used, 1)

    def test_leftover_classification(self):
        plan = optimise(12, [Piece(10500, 1), Piece(11500, 1)], min_reuse=1000)
        kinds = {p.leftover: p.leftover_kind for p in plan.patterns}
        self.assertEqual(kinds[1500], "reusable")
        self.assertEqual(kinds[500], "scrap")

    def test_longer_than_stock_is_reported(self):
        plan = optimise(20, [Piece(13000, 1), Piece(3000, 2)])
        self.assertEqual(len(plan.unfit), 1)


class ReaderParsingTests(unittest.TestCase):
    def test_callouts(self):
        m = CALLOUT_RE.match("2-12# Cont.")
        self.assertEqual((m["n"], m["dia"], bool(m["plus"])), ("2", "12", False))
        m = CALLOUT_RE.match("+3-16# Extra")
        self.assertEqual((m["n"], m["dia"], bool(m["plus"]), m["kind"].upper()), ("3", "16", True, "EXTRA"))
        m = CALLOUT_RE.match("3-12# Extra")          # extra without the '+'
        self.assertEqual(m["kind"].upper(), "EXTRA")

    def test_span_mark(self):
        m = MARK_RE.match("PB-19F(230X450)")
        self.assertEqual((m["mark"], m["b"], m["d"]), ("PB-19F", "230", "450"))
        self.assertEqual(MARK_RE.match("B-12A (450X450)")["mark"], "B-12A")

    def test_stirrup_text(self):
        m = STIRRUP_RE.search("4L-#8@200c/c")
        self.assertEqual((m["legs"], m["dia"], m["sp"]), ("4", "8", "200"))
        m = STIRRUP_RE.search("#10@100 C/C")
        self.assertEqual((m["legs"], m["dia"], m["sp"]), (None, "10", "100"))

    def test_polyline_legs_and_bends(self):
        # up 350, along 5000, down 270 (drawing units = mm)
        legs, bends = _poly_legs([(0, 0), (0, 350), (5000, 350), (5000, 80)], 1.0)
        self.assertEqual(legs, [350.0, 5000.0, 270.0])
        self.assertEqual(bends, [90, 90])

    def test_collinear_segments_merge_and_ticks_drop(self):
        legs, bends = _poly_legs([(0, 0), (2000, 0), (5000, 0), (5010, 5)], 1.0)
        self.assertEqual(legs, [5000.0])
        self.assertEqual(bends, [])


if __name__ == "__main__":
    unittest.main()
