"""Beam counts from continuous beam lines, and stirrups 'as per schedule' from the drawing's typical
rule (else IS 13920)."""
import shutil
import tempfile
import unittest
from pathlib import Path

import ezdxf

from app.services.bbs.compute.beams import beam_members
from app.services.bbs.conventions import Conventions
from app.services.bbs.dxf.index import load_dxf
from app.services.bbs.dxf.plan_counts import beam_counts
from app.services.bbs.dxf.rules import StirrupRule, stirrup_rule
from app.services.bbs.models import BeamBar, BeamLineExtract, BeamSpan, StirrupZone

CONV = Conventions()


def _plan(path):
    doc = ezdxf.new()
    msp = doc.modelspace()
    beam = {"layer": "BEAM_FRAMING"}

    def beam_line(y, x0, x1):
        msp.add_line((x0, y), (x1, y), dxfattribs=beam)
        msp.add_line((x0, y + 450), (x1, y + 450), dxfattribs=beam)
    # B6: one continuous beam through two columns, labelled on every span (each with its size)
    for x0, x1 in ((0, 4800), (5200, 9800), (10200, 15000)):
        beam_line(0, x0, x1)
    for x, size in ((2000, "450X600"), (7000, "450X600"), (12000, "450X850")):
        msp.add_text(f"B6({size})", dxfattribs={"height": 150, "insert": (x, 600)})
    # B7: two separate beams on one grid line (nothing between x 4000 and 8000)
    beam_line(10000, 0, 4000)
    beam_line(10000, 8000, 12000)
    for x in (2000, 10000):
        msp.add_text("B7", dxfattribs={"height": 150, "insert": (x, 10600)})
    # B8 at both ends of a continuous line, B9 labelled between them: two B8 beams
    beam_line(20000, 0, 15000)
    for x, mk in ((2000, "B8"), (7000, "B9"), (12000, "B8")):
        msp.add_text(mk, dxfattribs={"height": 150, "insert": (x, 20600)})
    # typical stirrup rule as a block
    blk = doc.blocks.new("TYPRULE")
    for k, t in enumerate(("SIMPLIFIED CURTAILMENT AND STIRRUPS RULE FOR CONTINUOUS BEAMS", "For 2D", "@100mmc/c[4\"]",
                           "Remaining Length", "@200mmc/c[8\"]")):
        blk.add_text(t, dxfattribs={"height": 100, "insert": (0, -200 * k)})
    msp.add_blockref("TYPRULE", (30000, 0))
    doc.saveas(path)


def _line(zones):
    return BeamLineExtract(
        marks=["B1"], label_x=0, label_y=0, deleted=False, confidence="high", issues=[],
        spans=[BeamSpan(mark="B1", width_mm=300, depth_mm=700, x_start=0, x_end=6000, stirrup_zones=zones)],
        bars=[BeamBar(position="bottom", count=3, dia=20, x_start=-300, x_end=6300, left_end="straight", right_end="straight",
                      left_leg_mm=None, right_leg_mm=None, callout="3-20")])


SCH = [StirrupZone(code=None, dia=10, legs=4, spacing_mm=None, length_mm=None)]     # "[4-L] 10# As per Sch."


class BeamRuleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        p = str(Path(cls.tmp) / "plan.dxf")
        _plan(p)
        cls.idx = load_dxf(p)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_counts_follow_continuous_beam_lines(self):
        c = beam_counts(self.idx, (-1000, -1000, 16000, 22000))
        self.assertEqual({k: c[k]["count"] for k in ("B6", "B7", "B8", "B9")}, {"B6": 1, "B7": 2, "B8": 2, "B9": 1})

    def test_rule_read_from_block(self):
        r = stirrup_rule(self.idx)
        self.assertEqual((r.end_zone_d, r.end_spacing, r.mid_spacing), (2.0, 100, 200))

    def test_as_per_schedule_uses_drawing_rule(self):
        rule = StirrupRule(2.0, 100, 200, "typical rule")
        mems, rv = beam_members([_line(SCH)], [], {"B1": 1}, CONV, rule=rule)
        rings = [r for r in mems[0].rows if r.desc.startswith("Ring")]
        # 2D = 1400 at each end @100 (+1 first ring), 3200 between @200
        self.assertEqual([r.nbar for r in rings], [15, 16, 14])
        self.assertTrue(all(r.dia == 10 and r.source == "drawing" for r in rings))
        self.assertTrue(any(r.desc.startswith("Inner ring") for r in mems[0].rows))      # 4 legs
        self.assertFalse(any("no stirrups" in i.text for i in rv))

    def test_as_per_schedule_without_rule_uses_is13920(self):
        mems, _ = beam_members([_line(SCH)], [], {"B1": 1}, CONV)
        rings = [r for r in mems[0].rows if r.desc.startswith("Ring")]
        # d = 700-25-25 = 650: ends 2d = 1300 @ min(d/4, 8x20, 100) = 100; middle @ min(d/2, 300) = 300
        self.assertEqual([r.nbar for r in rings], [14, 12, 13])
        self.assertTrue(all(r.source == "IS" and "IS 13920" in r.basis for r in rings))


if __name__ == "__main__":
    unittest.main()
