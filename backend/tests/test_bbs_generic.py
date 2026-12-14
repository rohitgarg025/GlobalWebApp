"""Any-member take-off: shape library, generic compute and coverage.

Run: python -m unittest discover -s tests
"""
import math
import unittest

from app.services.bbs.compute.generic import generic_members
from app.services.bbs.compute.shapes import bar_count, cut_length
from app.services.bbs.conventions import get_conventions
from app.services.bbs.dxf.details import Callout, match
from app.services.bbs.dxf.notation import is_bar_text
from app.services.bbs.models import GenericBarSet

SITE = get_conventions("gbpl_site")


def gset(**kw):
    base = dict(member_type="lift pit wall", member_mark="", members_count=None, detail_title="SECTION Z-Z", dia=16,
                shape="straight", a_mm=None, b_mm=None, c_mm=None, bar_length_mm=None, count=None, spacing_mm=None,
                distribution_mm=None, faces=1, callout="16#@150 EF", anchor_x=0.0, anchor_y=0.0, confidence="high")
    base.update(kw)
    return GenericBarSet(**base)


class ShapeTests(unittest.TestCase):
    def test_shapes(self):
        d = 16
        ded = SITE.bend_deduction_d * d
        self.assertEqual(cut_length("straight", d, 3000, None, None, SITE)[0], 3000)
        self.assertEqual(cut_length("l_bar", d, 3000, 500, None, SITE)[0], 3500 - ded)
        self.assertEqual(cut_length("u_bar", d, 300, 2000, 300, SITE)[0], 2600 - 2 * ded)
        self.assertAlmostEqual(cut_length("crank", d, 4000, 150, None, SITE)[0], 4000 + 2 * 0.42 * 150)
        ring = cut_length("ring", 8, 400, 600, None, SITE)[0]
        self.assertAlmostEqual(ring, 2 * 1000 + 2 * SITE.column_ring_hook_d * 8 - SITE.column_ring_bends * SITE.bend_deduction_d * 8)
        self.assertAlmostEqual(cut_length("spiral", 10, 500, 100, 1000, SITE)[0], 10 * math.hypot(math.pi * 500, 100))
        # a written length always wins for straight / other bars, missing dimensions are reported
        self.assertEqual(cut_length("other", d, None, None, None, SITE, 4200)[0], 4200)
        self.assertIsNone(cut_length("l_bar", d, 3000, None, None, SITE)[0])

    def test_bar_count(self):
        self.assertEqual(bar_count(6, None, None), 6)
        self.assertEqual(bar_count(None, 150, 3160), 22)     # floor(3160/150) + 1
        self.assertIsNone(bar_count(None, 150, None))


class GenericComputeTests(unittest.TestCase):
    def test_pit_wall_verticals_each_face(self):
        s = gset(member_mark="LIFT PIT", members_count=2, a_mm=3036, spacing_mm=150, distribution_mm=3160, faces=2)
        mems, rv = generic_members([s], {}, SITE)
        r = mems[0].rows[0]
        self.assertEqual((r.nos_members, r.nbar, r.dia, r.cut_m), (2, 44, 16, 3.036))
        self.assertEqual(mems[0].element, "other")

    def test_members_from_plan_labels_and_assumed(self):
        a = gset(member_mark="ST-1", member_type="staircase flight", shape="crank", a_mm=4300, b_mm=150, count=12)
        b = gset(member_mark="", member_type="lintel", detail_title="TYP. LINTEL", bar_length_mm=1800, count=4)
        mems, rv = generic_members([a, b], {"ST1": 3}, SITE)
        self.assertEqual(mems[0].rows[0].nos_members, 3)
        self.assertEqual(mems[1].rows[0].nos_members, 1)
        self.assertTrue(any("1 assumed" in r.text for r in rv))

    def test_incomplete_set_is_listed_not_guessed(self):
        mems, rv = generic_members([gset(shape="l_bar", a_mm=3000, count=10)], {}, SITE)
        self.assertEqual(mems[0].rows, [])
        self.assertTrue(any("not taken off" in r.text for r in rv))


class CoverageTests(unittest.TestCase):
    def test_callout_patterns(self):
        for t in ("16#@200c/c", "12@200C/C", "3-25", "8# RINGS @100", "10#@200mm c/c", "2-20#"):
            self.assertTrue(is_bar_text(t), t)
        for t in ("SECTION Z-Z", "SBC=35 MT/Sq.M", "RAHUL SHARMA"):
            self.assertFalse(is_bar_text(t), t)

    def test_match(self):
        cs = [Callout("S1", "16#@200", 1000, 1000, 100), Callout("S1", "12#@150", 90000, 1000, 100)]
        hit, miss = match(cs, [(1500, 1200)])
        self.assertEqual([c.text for c in hit], ["16#@200"])
        self.assertEqual([c.text for c in miss], ["12#@150"])


class CoverageDimTextTests(unittest.TestCase):
    def test_spec_written_as_dimension_text_is_a_callout(self):                                      # NT5
        import tempfile
        from pathlib import Path
        import ezdxf
        from app.services.bbs.dxf.details import bar_callouts
        from app.services.bbs.dxf.index import load_dxf
        from app.services.bbs.models import SheetInfo
        with tempfile.TemporaryDirectory() as d:
            doc = ezdxf.new()
            msp = doc.modelspace()
            msp.add_linear_dim(base=(0, 500), p1=(0, 0), p2=(3000, 0), text="\\A1;#10@150 C/C").render()
            msp.add_linear_dim(base=(0, 900), p1=(0, 0), p2=(3000, 0)).render()          # a plain length
            msp.add_text("SECTION A-A", height=100).set_placement((0, -500))
            path = str(Path(d) / "z.dxf")
            doc.saveas(path)
            sheet = SheetInfo(id="S01", bbox=(-1000, -1000, 4000, 2000), kind="raft_section", title="")
            calls = bar_callouts(load_dxf(path), sheet)
            self.assertEqual(len(calls), 1)
            self.assertTrue(calls[0].text.startswith("#10@150 C/C"), calls[0].text)
            self.assertEqual(calls[0].title, "SECTION A-A")


class CoverageProducedTests(unittest.TestCase):
    def test_whole_sheet_reader_that_found_nothing_is_reported(self):
        from types import SimpleNamespace
        from unittest import mock
        from app.services.bbs import coverage
        sheet = SimpleNamespace(id="F1-S02", kind="beam_detail", title="BEAM DETAILS")
        calls = [Callout("F1-S02", "2-20# Thru.", 10, 10, 100)]
        with mock.patch.object(coverage, "bar_callouts", return_value=calls):
            rows = coverage.build_coverage([sheet], {"F1-S02"}, {"F1": None}, {"beams"}, {}, produced=set())
            self.assertEqual((rows[0]["matched"], len(rows[0]["missed"])), (0, 1))
            self.assertIn("found nothing", rows[0]["note"])
            rows = coverage.build_coverage([sheet], {"F1-S02"}, {"F1": None}, {"beams"}, {}, produced={"F1-S02"})
            self.assertEqual(rows[0]["matched"], 1)


class BeamMarkTests(unittest.TestCase):
    def test_marks_with_sizes_in_any_brackets(self):
        from app.services.bbs.dxf.notation import member_marks
        for t in ("B3[450X600]", "B19(450X600)", "LB8[230x775]", "B12A", "B3 (450 x 600)", "B12"):
            self.assertTrue(member_marks(t), t)
        self.assertEqual(member_marks("B19(450X600)")[0].number, "19")
