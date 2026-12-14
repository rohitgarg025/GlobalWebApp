"""Slab steel from panel geometry, and the IS 456 fallbacks (drawing > IS > assumption)."""
import shutil
import tempfile
import unittest
from pathlib import Path

import ezdxf

from app.services.bbs import is_code
from app.services.bbs.compute.slab_panels import slab_panel_members
from app.services.bbs.conventions import Conventions
from app.services.bbs.dxf.index import load_dxf
from app.services.bbs.dxf.panels import drawing_materials, read_slab_plan


def _plan_dxf(path: str):
    """Three 4000 x 3000 clear panels between 300 wide beams: A (S1, bars drawn), B (S1, none), C (S2, none).
    In A: two alternate X bars @150 with a leader to arrows on both, one straight Y bar 8@200 with no leader."""
    doc = ezdxf.new()
    blk = doc.blocks.new("ARROW")
    blk.add_line((0, 0), (10, 10))
    msp = doc.modelspace()
    for x in (0, 300, 4300, 4600, 8600, 8900, 12900, 13200):
        msp.add_line((x, 0), (x, 3600), dxfattribs={"layer": "BEAM"})
    for y in (0, 300, 3300, 3600):
        msp.add_line((0, y), (13200, y), dxfattribs={"layer": "BEAM"})
    bar = {"layer": "SLABSTL"}
    top = {"layer": "SLABSTL", "linetype": "HIDDEN"}
    if "HIDDEN" not in doc.linetypes:
        doc.linetypes.add("HIDDEN", pattern=[5, 3, -2])
    # bar 1: bottom from the left support, crank up near B, top 900 into B
    msp.add_lwpolyline([(150, 1500), (3700, 1500), (3850, 1690)], dxfattribs=bar)
    msp.add_line((3850, 1690), (5500, 1690), dxfattribs=top)
    # bar 2: top over the left (edge) support, crank down, bottom into B's support
    msp.add_line((150, 1600), (1000, 1600), dxfattribs=top)
    msp.add_lwpolyline([(1000, 1600), (1150, 1425), (4450, 1425)], dxfattribs=bar)
    # Y bar
    msp.add_line((2000, 150), (2000, 3450), dxfattribs=bar)
    msp.add_text("10#@150c/c", dxfattribs={"height": 100, "insert": (1800, 2200)})
    msp.add_line((2900, 2170), (2900, 1425), dxfattribs={"layer": "DIM"})
    msp.add_blockref("ARROW", (2900, 1500), dxfattribs={"layer": "DIM"})
    msp.add_blockref("ARROW", (2900, 1425), dxfattribs={"layer": "DIM"})
    msp.add_text("8#@200c/c", dxfattribs={"height": 100, "insert": (2100, 1000)})
    for tag, x in (("S1", 3000), ("S1", 7000), ("S2", 11000)):
        msp.add_attdef(tag, (x, 2600), dxfattribs={"height": 100})
        msp.add_attdef("150", (x, 2380), dxfattribs={"height": 100})
    msp.add_text("Distribution Bar 8mm# At Top (Min. Two Bar)", dxfattribs={"height": 100, "insert": (0, -2000)})
    msp.add_text("For Beam & Slab= M30", dxfattribs={"height": 100, "insert": (0, -2300)})
    msp.add_text("TMT Bar Fe 550D", dxfattribs={"height": 100, "insert": (0, -2600)})
    doc.saveas(path)


class IsCodeTests(unittest.TestCase):
    def test_ld_lap_cover_min_steel(self):
        self.assertEqual(is_code.ld_d(25, 500)[0], 49)     # 0.87*500/(4*1.4*1.6) = 48.5
        self.assertEqual(is_code.ld_d(30, 550)[0], 50)     # 0.87*550/(4*1.5*1.6) = 49.8
        self.assertEqual(is_code.lap_d(30, 550)[0], 50)
        self.assertEqual(is_code.slab_cover()[0], 20)
        self.assertEqual(is_code.min_steel_spacing(8, 150)[0], 275)   # 50.3/(0.0012*150) = 279 -> 275
        self.assertEqual(is_code.min_steel_spacing(10, 200)[0], 325)  # 78.5/0.24 = 327 -> 325
        self.assertEqual(is_code.grade_from_text("For Foundation= M25, For Beam & Slab= M30"), 30)
        self.assertEqual(is_code.steel_from_text("TMT Bar Fe 550D"), 550)


class SlabPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        p = str(Path(cls.tmp) / "plan.dxf")
        _plan_dxf(p)
        cls.idx = load_dxf(p)
        cls.box = (-500, -3000, 13700, 4000)
        cls.plan = read_slab_plan(cls.idx, cls.box)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_reading(self):
        p = self.plan
        self.assertEqual([(q.no, q.tag, q.thickness) for q in p.panels], [(1, "S1", 150), (2, "S1", 150), (3, "S2", 150)])
        called = sorted((b.dir, b.dia, b.spacing) for b in p.bars if b.dia)
        self.assertEqual(called, [("X", 10, 150), ("X", 10, 150), ("Y", 8, 200)])
        self.assertEqual(p.distribution_dia, 8)
        self.assertEqual(drawing_materials(self.idx, self.box), (30, 550, None))

    def test_quantities(self):
        mems, rv = slab_panel_members(self.plan, Conventions(), "S01", 30, 550)
        by = {m_.item: m_ for m_ in mems}
        a, b, c = by["Panel 1 S1/150"], by["Panel 2 S1/150"], by["Panel 3 S2/150"]
        xa = sorted((r.cut_m, r.nbar) for r in a.rows if r.desc.startswith("X-dir"))
        # 21 bars (3000/150 + 1) split between the two alternate bars
        self.assertEqual(sum(n for _, n in xa), 21)
        # bar 1: 3550 + 1650 + crank (150 + 0.42*100) - 2 x 1d = 5372; bar 2: 850 + 3300 + 192 + edge leg 110 - (2d + 2d) = 4412
        self.assertEqual([L for L, _ in xa], [4.412, 5.372])
        ya = [(r.cut_m, r.nbar, r.dia) for r in a.rows if r.desc.startswith("Y-dir")]
        self.assertEqual(ya, [(3.3, 21, 8)])                       # 4000/200 + 1
        # panel B: same type, same spans -> same bars, its own counts
        xb = sorted((r.cut_m, r.nbar) for r in b.rows if r.desc.startswith("X-dir"))
        self.assertEqual([L for L, _ in xb], [4.412, 5.372])
        self.assertEqual(sum(n for _, n in xb), 21)
        # panel C: type S2 has no bars anywhere -> IS 456 minimum, 8@275
        rc = {r.desc[:5]: r for r in c.rows}
        self.assertEqual((rc["X-dir"].cut_m, rc["X-dir"].nbar, rc["X-dir"].source), (4.3, 12, "IS"))
        self.assertEqual((rc["Y-dir"].cut_m, rc["Y-dir"].nbar), (3.3, 16))
        self.assertTrue(any("Panel 3 (S2" in r.text for r in rv))
        # distribution at top: A has top runs 450 + 700 -> 3 + 4 bars of 8@275; B has 900 -> 5 bars
        da = [r for r in a.rows if r.desc.startswith("distribution")][0]
        self.assertEqual((da.nbar, da.dia, da.cut_m, da.source), (7, 8, 3.3, "IS"))
        db = [r for r in b.rows if r.desc.startswith("distribution")][0]
        self.assertEqual(db.nbar, 5)
        # sources: drawn bars come from the drawing; the edge-leg bar uses the IS cover
        srcs = {r.cut_m: r.source for r in a.rows if r.desc.startswith("X-dir")}
        self.assertEqual(srcs, {5.372: "drawing", 4.412: "IS"})


if __name__ == "__main__":
    unittest.main()
