"""Two-way slabs counted from slab tags (SL4-SL6) on a synthetic beam grid."""
import math
import tempfile
import unittest
from pathlib import Path

import ezdxf

from app.services.bbs.compute.two_way import two_way_members
from app.services.bbs.conventions import get_conventions
from app.services.bbs.dxf.index import load_dxf
from app.services.bbs.dxf.panels import read_slab_plan


def _beam(msp, x0, y0, x1, y1):
    msp.add_lwpolyline([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], close=True, dxfattribs={"layer": "BEAM"})


def _tag(msp, name, x, y, t=150):
    msp.add_text(name, height=200, dxfattribs={"layer": "Slab Text"}).set_placement((x, y))
    msp.add_text(str(t), height=200, dxfattribs={"layer": "Slab Text"}).set_placement((x, y - 300))


def _plan(d):
    """Beams 230 wide on a grid: columns at x 0 / 4230 / 8460 / 10920, rows y 0 / 6230 (4000 x 6000
    clear panels, one 2230 x 6000 panel), and a long strip 2000 x 30000 above. Type S1 shows its bars
    once with a stacked callout pair; S2 shows only one direction."""
    doc = ezdxf.new()
    msp = doc.modelspace()
    xs = [0, 4230, 8460, 10920]
    for x in xs:
        _beam(msp, x, 0, x + 230, 6460)
    _beam(msp, 0, 0, 11150, 230)
    _beam(msp, 0, 6230, 11150, 6460)
    # strip: 2000 clear between y 6460 and 8460, 30000 long
    _beam(msp, 0, 8460, 30230, 8690)
    _beam(msp, 11150 - 230, 6460, 11150, 8460)       # closes nothing extra; strip ends at x=0 and x=30230
    _beam(msp, 0, 6460, 230, 8460)
    _beam(msp, 30000, 6460, 30230, 8690)
    _beam(msp, 11150, 6230, 30230, 6460)
    _tag(msp, "S1", 1500, 3000)
    _tag(msp, "S1", 5700, 3000)
    _tag(msp, "S2", 9000, 3000)
    _tag(msp, "S3", 15000, 7500)
    # S1 sample bars in the first panel: X bars (along the 4000 short span), Y bars (along 6000)
    for y in (2000, 2075):
        msp.add_line((230, y), (4230, y), dxfattribs={"layer": "SLAB STEEL"})
    for x in (2500, 2575):
        msp.add_line((x, 230), (x, 6230), dxfattribs={"layer": "SLAB STEEL"})
    # stacked pair at the crossing: the lower one sits on the X bars, the upper one names the Y bars
    msp.add_text("10#@150c/c", height=150, dxfattribs={"layer": "STEEL TEXT"}).set_placement((900, 2250))
    msp.add_text("10#@200c/c", height=150, dxfattribs={"layer": "STEEL TEXT"}).set_placement((900, 2700))
    # S2: one direction only
    for y in (2000, 2075):
        msp.add_line((8690, y), (10920, y), dxfattribs={"layer": "SLAB STEEL"})
    msp.add_text("8#@200c/c", height=150, dxfattribs={"layer": "STEEL TEXT"}).set_placement((8900, 2250))
    # S3 strip bars
    for y in (7200, 7275):
        msp.add_line((14000, y), (20000, y), dxfattribs={"layer": "SLAB STEEL"})
    for x in (16000, 16075):
        msp.add_line((x, 6460), (x, 8460), dxfattribs={"layer": "SLAB STEEL"})
    msp.add_text("8#@175c/c", height=150, dxfattribs={"layer": "STEEL TEXT"}).set_placement((14500, 7350))
    msp.add_text("8#@125c/c", height=150, dxfattribs={"layer": "STEEL TEXT"}).set_placement((14500, 7800))
    path = str(Path(d) / "s.dxf")
    doc.saveas(path)
    return path


class TwoWayTest(unittest.TestCase):
    def test_tags_spans_specs_and_style(self):
        conv = get_conventions("radisson_site")
        with tempfile.TemporaryDirectory() as d:
            idx = load_dxf(_plan(d))
            box = (-1000, -1000, 31000, 10000)
            plan = read_slab_plan(idx, box)
            mems, rv = two_way_members(idx, box, plan, conv, "S02")
            by = {m.item.split()[0]: m for m in mems}
            text = " | ".join(r.text for r in rv)
            # S1: both tags counted, one member of two 4000 x 6000 panels
            s1 = by["S1"]
            self.assertIn("x 2", s1.item)
            self.assertIn("4000 x 6000", s1.item)
            rows = {r.desc: r for r in s1.rows}
            # main (short span, X) 10@150 over 6000: 41 bars, half straight, half cranked
            self.assertEqual(rows["X (short span) 10#@150 straight"].nbar, 21)
            self.assertEqual(rows["X (short span) 10#@150 cranked"].nbar, 20)
            self.assertAlmostEqual(rows["X (short span) 10#@150 straight"].cut_m, (4000 + 2 * (230 - 25)) / 1000, places=3)
            h = 150 - 25 - 25 - 10
            crank = 4000 + 2 * 205 + 2 * 0.25 * 4000 + 2 * 0.42 * h
            self.assertAlmostEqual(rows["X (short span) 10#@150 cranked"].cut_m, math.ceil(crank) / 1000, delta=0.002)
            self.assertIn("Y (long span) 10#@200 straight", rows)
            self.assertTrue(any(r.desc.startswith("binder 8#@200") for r in s1.rows))
            self.assertEqual(s1.rows[0].nos_members, 2)
            # S2: one direction drawn -> the same spec both ways, flagged
            self.assertIn("S2: bars drawn in one direction only", text)
            # S3: a 2000 x 29770 strip spans one way: long bars straight distribution, mains cranked + laps
            s3 = by["S3"]
            self.assertIn("one-way", s3.description)
            descs = [r.desc for r in s3.rows]
            self.assertTrue(any(x.startswith("Y (short span) 8#@125 cranked") for x in descs))
            self.assertFalse(any("long span" in x and "cranked" in x for x in descs))
            self.assertTrue(any(x.startswith("lap X (long span) 8#@175") for x in descs))
            self.assertIn("Slab panels counted from the slab tags: S1 x 2, S2 x 1, S3 x 1", text)

    def test_one_panel_tagged_twice_is_counted_once(self):
        conv = get_conventions("radisson_site")
        with tempfile.TemporaryDirectory() as d:
            path = _plan(d)
            doc = ezdxf.readfile(path)
            _tag(doc.modelspace(), "S1", 2500, 5000)      # a second S1 tag in the first panel
            doc.saveas(path)
            idx = load_dxf(path)
            box = (-1000, -1000, 31000, 10000)
            mems, rv = two_way_members(idx, box, read_slab_plan(idx, box), conv, "S02")
            text = " | ".join(r.text for r in rv)
            self.assertIn("holds tags S1, S1: counted once as S1", text)
            self.assertIn("S1 x 2", text)


if __name__ == "__main__":
    unittest.main()
