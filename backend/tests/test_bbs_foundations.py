"""Foundations: raft mesh cut from the outline, lift pits, coded zones / pedestals, footings and
walls. Expected numbers come from the Sky Port site BBS (Dec 2026) where noted; the drawing
itself is not in the repo, so a small synthetic raft plan is built here.

Run: python -m unittest discover -s tests
"""
import math
import shutil
import tempfile
import unittest
from pathlib import Path

import ezdxf
import openpyxl
from shapely.geometry import box

from app.services.bbs import pipeline
from app.services.bbs.compute.footings import footing_members, wall_members
from app.services.bbs.compute.pedestals import pedestal_members
from app.services.bbs.compute.raft import bar_pieces, raft_members
from app.services.bbs.conventions import get_conventions
from app.services.bbs.dxf import outline as O
from app.services.bbs.dxf.index import load_dxf
from app.services.bbs.dxf.sheets import find_sheets
from app.services.bbs.llm.client import ClaudeExtractor, Usage
from app.services.bbs.models import FootingEntryExtract, FoundationBarSet, WallEntryExtract

SITE = get_conventions("gbpl_site")
W, H = 90000, 60000
MARKS = [("A-1", 12000, 30000), ("A-2", 20000, 30000), ("A-3", 28000, 30000), ("B-1", 12000, 20000),
         ("B-2", 20000, 20000), ("B-3", 28000, 20000)]


def _rows(members):
    return [r for m in members for r in m.rows]


def _bars(rows, word):
    return [r for r in rows if word in r.desc and r.desc != "Lap"]


class RaftMeshTests(unittest.TestCase):
    def test_rectangle(self):
        # 10 x 6 m raft, 16@200 T&B: lines from cover to cover, cut = span - 2c + 2 x 415 (site edge legs)
        mems, _ = raft_members(box(0, 0, 10000, 6000), [], {("raft", "x"): (16, 200, "both"), ("raft", "y"): (16, 200, "both")},
                               SITE, None)
        hz = _bars(mems[0].rows, "(Hz)")
        self.assertEqual(len(hz), 1)
        self.assertEqual((hz[0].nos_members, hz[0].nbar, hz[0].cut_m), (2, 30, 10.73))
        vt = _bars(mems[0].rows, "(Vert)")
        self.assertEqual((vt[0].nbar, vt[0].cut_m), (50, 6.73))

    def test_site_full_width_bar(self):
        # Sky Port: raft 37,576 wide -> site cut length 38.306 m, lapped 3 times at 50d
        self.assertEqual(bar_pieces(box(0, 0, 37576, 1000), box(0, 0, 37576, 1000), "x", 200, 50, 415)[0], 38306)
        mems, _ = raft_members(box(0, 0, 37576, 1000), [], {("raft", "x"): (16, 200, "both")}, SITE, None)
        lap = [r for r in mems[0].rows if r.desc == "Lap"][0]
        self.assertEqual((lap.cut_m, lap.nbar / _bars(mems[0].rows, "(Hz)")[0].nbar * 4), (0.8, 3.0))

    def test_bars_stop_at_cover_at_a_pit_and_pit_gets_own_mesh(self):
        raft, pit = box(0, 0, 20000, 4000), box(9000, 1000, 11000, 3000)
        mesh = {("raft", "x"): (16, 200, "both"), ("pit", "x"): (32, 150, "bottom")}
        pieces = bar_pieces(raft.difference(pit), raft, "x", 200, 50, 415)
        # a line through the pit: two pieces, raft-edge end gets the leg, pit end only the cover
        self.assertIn(9000 - 100 + 415, pieces)
        self.assertIn(20000 - 100 + 830, pieces)
        mems, _ = raft_members(raft, [pit], mesh, SITE, None)
        self.assertEqual([m.item for m in mems], ["RAFT", "LIFT PIT 1"])
        p = _bars(mems[1].rows, "Pit")[0]
        self.assertEqual((p.nos_members, p.dia, p.nbar, p.cut_m), (1, 32, 13, 2.73))

    def test_depth_rule_and_missing_depth(self):
        conv = get_conventions("is_code_default")
        self.assertEqual(bar_pieces(box(0, 0, 5000, 300), box(0, 0, 5000, 300), "x", 200, 50, 800 - 100)[0], 5000 - 100 + 1400)
        mems, rv = raft_members(box(0, 0, 5000, 300), [], {("raft", "x"): (12, 200, "top")}, conv, None)
        self.assertTrue(any("Raft depth not found" in r.text for r in rv))


class PedestalTests(unittest.TestCase):
    def test_site_a13_zone(self):
        # Sky Port A13: 3150 x 3600, code F (32@200 Layer I + II), pedestal D=300, main bars 16@200 "Ld+10d"
        z = O.Zone(poly=box(0, 0, 3150, 3600), code="F", name="A-13", width=3150, height=3600)
        mems, _ = pedestal_members([z], {"F": [(32, 200), (32, 200)]}, [True], SITE, 300, (16, 200))
        got = {(r.desc.split(" 32@")[0].split(" 16@")[0], r.dia): (r.nbar, r.cut_m) for r in mems[0].rows}
        self.assertEqual(got[("Bottom extra code F Layer I along X", 32)], (19, 3.05))
        self.assertEqual(got[("Bottom extra code F Layer II along Y", 32)], (16, 3.5))
        self.assertEqual(got[("Pedestal main bar along X", 16)], (19, 5.535))   # site 5.536
        self.assertEqual(got[("Pedestal main bar along Y", 16)], (16, 5.985))   # site 5.986

    def test_zone_without_drop_and_defaults_flagged(self):
        z = O.Zone(poly=box(0, 0, 2000, 2000), code="D", name="B-4", width=2000, height=2000)
        mems, rv = pedestal_members([z, z], {"D": [(32, 200)]}, [False, True], SITE, None, None)
        self.assertEqual(len(mems), 2)
        self.assertTrue(any("depth not read" in r.text for r in rv) and any("main bars not read" in r.text for r in rv))


class FootingWallTests(unittest.TestCase):
    def test_site_f2(self):
        # Sky Port F-2: 2400 x 2400, D=600, bottom 12@150 B/W, top 12@200 B/W, 15 nos
        sets = [FoundationBarSet(role="bottom", direction="other", dia=12, spacing_mm=150, count=None, bar_length_mm=None,
                                 legs="both", leg_mm=None, faces=1, callout="12#@150 B/W"),
                FoundationBarSet(role="top", direction="other", dia=12, spacing_mm=200, count=None, bar_length_mm=None,
                                 legs="none", leg_mm=None, faces=1, callout="12#@200 B/W")]
        e = FootingEntryExtract(marks=["F-2"], kind="isolated", shape="flat", length_mm=2400, width_mm=2400, depth_mm=600,
                                edge_depth_mm=None, bar_sets=sets, confidence="high", issues=[])
        mems, _ = footing_members([(e, "S1")], {"F2": 15}, SITE)
        rows = mems[0].rows
        bottom = [r for r in rows if r.desc.startswith("Bottom")]
        top = [r for r in rows if r.desc.startswith("Top")]
        self.assertEqual({(r.nos_members, r.nbar, r.cut_m) for r in bottom}, {(15, 16, 3.6)})   # site: 15 x 16 x 3.600
        self.assertEqual({r.cut_m for r in top}, {2.852})                                       # site: 2.852

    def test_wall(self):
        sets = [FoundationBarSet(role="vertical", direction="vertical", dia=16, spacing_mm=200, count=None, bar_length_mm=None,
                                 legs="one", leg_mm=300, faces=2, callout="16#@200 EF"),
                FoundationBarSet(role="horizontal", direction="horizontal", dia=10, spacing_mm=200, count=None, bar_length_mm=None,
                                 legs="none", leg_mm=None, faces=2, callout="10#@200 EF")]
        w = WallEntryExtract(name="Lift pit wall", thickness_mm=230, length_mm=3160, count=2, height_mm=2500, embed_mm=600,
                             bar_sets=sets, confidence="high", issues=[])
        mems, _ = wall_members([(w, "S1")], SITE)
        v = [r for r in mems[0].rows if r.desc.startswith("Vertical")][0]
        h = [r for r in mems[0].rows if r.desc.startswith("Horizontal")][0]
        self.assertEqual((v.nos_members, v.nbar, v.cut_m), (2, 2 * 16, 3.36))   # 2500 + 600 - 40 + 300
        self.assertEqual((h.nbar, h.cut_m), (2 * 13, 3.08))


# ----------------------------------------------------------------------------- synthetic raft drawing
def _sheet(msp, x0, title, drg, h=250):
    msp.add_lwpolyline([(x0, 0), (x0 + W, 0), (x0 + W, H), (x0, H)], close=True)
    tx = x0 + W - 9000
    msp.add_text("DRG. TITLE:-", height=h).set_placement((tx, 9000))      # this consultant's anchor
    msp.add_text(title, height=h * 1.5).set_placement((tx, 8000))
    msp.add_text("DRG. NO.", height=h).set_placement((tx, 6000))
    msp.add_text(drg, height=h).set_placement((tx + 1500, 6000))
    msp.add_text("DATE", height=h).set_placement((tx, 4000))
    msp.add_text("06.07.2026", height=h).set_placement((tx + 1500, 4000))
    msp.add_text("R1", height=h).set_placement((tx + 6000, 4000))


def make_raft_dxf(path: Path) -> None:
    doc = ezdxf.new()
    msp = doc.modelspace()
    for k, (x0, title, drg, shift) in enumerate([(0, "RAFT TOP 'n' BOTTOM THRU.", "SKP/04", 0),
                                                  (100000, "RAFT BOTTOM EXTRA", "SKP/05", -2440)]):
        _sheet(msp, x0, title, drg)
        ox = x0 + shift          # the plan sits at another place in the second frame
        for name, x, y in MARKS:
            msp.add_text(name, height=250).set_placement((ox + x, y))
        if k == 0:
            msp.add_lwpolyline([(ox + 10000, 15000), (ox + 40000, 15000), (ox + 40000, 45000), (ox + 10000, 45000)],
                               close=True, dxfattribs={"layer": "FOOTING_SGS"})
            # lift pit drawn as an open rectangle (last side never closed), as on the site drawing
            msp.add_lwpolyline([(ox + 30000, 35000), (ox + 36000, 35000), (ox + 36000, 41000), (ox + 30000, 41000)],
                               dxfattribs={"layer": "RCC_WALL"})
            for y, lab, val in [(52000, 'Raft R/F Thru Top/Bott.@ "X" Dir.', "16#@200c/c THRU."),
                                (51000, 'Raft R/F Thru Top/Bott.@ "Y" Dir.', "16#@200c/c THRU."),
                                (50000, 'Lift Pit R/F Thru Top/Bott.@ "X" Dir.', "25#@200c/c THRU."),
                                (49000, 'Lift Pit R/F Thru Top/Bott.@ "Y"Dir.', "32#@150c/c THRU.")]:
                msp.add_text(lab, height=300).set_placement((ox + 50000, y))
                msp.add_text(val, height=300).set_placement((ox + 62000, y))
        else:
            msp.add_text("CODE", height=600).set_placement((ox + 50000, 53000))
            for y, code, val in [(51500, "D", "32#@200c/c"), (50000, "F", "32#@200c/c Layer I+32#@200c/c Layer II")]:
                msp.add_text(code, height=400).set_placement((ox + 50500, y))
                msp.add_text(val, height=400).set_placement((ox + 52500, y))
                msp.add_text("BOTTOM EXTRA", height=400).set_placement((ox + 62000, y))
            for (name, x, y), code in zip(MARKS[:2], ["F", "D"]):
                msp.add_lwpolyline([(ox + x - 1575, y - 1800), (ox + x + 1575, y - 1800), (ox + x + 1575, y + 1800), (ox + x - 1575, y + 1800)],
                                   close=True, dxfattribs={"layer": "COVER"})
                msp.add_text(code, height=400).set_placement((ox + x, y - 1000))
        for i in range(30):      # enough drawing for sheet detection
            msp.add_line((x0 + 2000 + 500 * i, 2000), (x0 + 2000 + 500 * i, 8000))
    doc.saveas(path)


class SyntheticRaftTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cls.dxf = cls.tmp / "raft.dxf"
        make_raft_dxf(cls.dxf)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_geometry_and_tables(self):
        idx = load_dxf(str(self.dxf))
        sheets = {s.kind: s for s in find_sheets(idx)}
        self.assertIn("raft_mesh", sheets)
        self.assertIn("raft_bottom_extra", sheets)
        self.assertEqual(sheets["raft_mesh"].title, "RAFT TOP 'n' BOTTOM THRU.")
        ms, be = sheets["raft_mesh"], sheets["raft_bottom_extra"]
        geo = O.raft_outline(idx, ms.bbox)
        self.assertEqual(geo.outline_layer, "FOOTING_SGS")
        self.assertEqual(len(geo.pits), 1)
        self.assertEqual(O.mesh_legend(idx, ms.bbox), {("raft", "x"): (16, 200, "both"), ("raft", "y"): (16, 200, "both"),
                                                       ("pit", "x"): (25, 200, "both"), ("pit", "y"): (32, 150, "both")})
        self.assertEqual(O.code_table(idx, be.bbox), {"D": [(32, 200)], "F": [(32, 200), (32, 200)]})
        off = O.shift_between(idx, ms.bbox, be.bbox)
        self.assertAlmostEqual(off[0], 100000 - 2440, delta=1)
        zones, _ = O.coded_zones(idx, be.bbox, {"D": [], "F": []}, O.moved(geo.outline, off))
        self.assertEqual(sorted((z.code, z.name) for z in zones), [("D", "A-2"), ("F", "A-1")])

    def test_pipeline_mock(self):
        fx = self.tmp / "fx"
        fx.mkdir(exist_ok=True)          # no fixtures: Claude reads nothing, code-read parts still work
        llm = ClaudeExtractor(job_dir=self.tmp / "job", usage=Usage(), mock=True, mock_dir=fx)
        opt = pipeline.JobOptions(project="TEST", elements=["raft", "pedestals", "footings"], conventions_preset="gbpl_site")
        res = pipeline.run([str(self.dxf)], opt, self.tmp / "job", llm=llm)
        items = {m.item for m in res.members}
        self.assertIn("RAFT", items)
        self.assertIn("LIFT PIT 1", items)
        self.assertEqual(len([m for m in res.members if m.element == "pedestal"]), 2)
        wb = openpyxl.load_workbook(self.tmp / "job" / "BBS.xlsx")
        self.assertTrue({"Summary", "Raft Steel", "Pedestal Steel", "Review Items"} <= set(wb.sheetnames))
        summ = pipeline.summarise(res, opt)
        # raft 30 x 30 m less a 6 x 6 m pit, 16@200 T&B: roughly area / 0.2 x 2 dirs x 2 layers x 1.58 kg/m
        rough = (900 - 36) / 0.2 * 2 * 2 * 1.58
        self.assertLess(abs(summ["totals_kg"]["raft"]["16"] - rough) / rough, 0.1)
        self.assertEqual(summ["wastage_pct"], 3)
        self.assertTrue(math.isclose(summ["grand_total_with_wastage_mt"], summ["grand_total_mt"] * 1.03, rel_tol=1e-3))


class UnmarkedEntryTests(unittest.TestCase):
    """Claude can return a schedule entry without a mark (production run, Dec 2026: 'list index out of range')."""

    def test_unmarked_column_entry_is_reported_not_fatal(self):
        from app.services.bbs.compute.columns import column_members
        from app.services.bbs.models import BarGroup, ColumnEntryExtract
        e = ColumnEntryExtract(marks=[], shape="wall", b_mm=230, d_mm=1200, bars=[BarGroup(count=8, dia=16)], bars_along_b=None,
                               bars_along_d=None, tie_legend_id=None, tie_text="8@150", band_label="FDN TO B3", confidence="medium", issues=[])
        ok = ColumnEntryExtract(marks=["C1"], shape="rectangular", b_mm=450, d_mm=750, bars=[BarGroup(count=12, dia=20)], bars_along_b=None,
                                bars_along_d=None, tie_legend_id=None, tie_text="8@150", band_label="FDN TO B3", confidence="high", issues=[])
        mems, rv = column_members([(e, "S1"), (ok, "S1")], {}, {}, SITE)
        self.assertEqual([m.item for m in mems], ["C1"])
        self.assertTrue(any("without a mark" in r.text for r in rv))

    def test_unmarked_footing_is_reported_not_fatal(self):
        e = FootingEntryExtract(marks=[], kind="isolated", shape="flat", length_mm=2400, width_mm=2400, depth_mm=600,
                                edge_depth_mm=None, bar_sets=[], confidence="low", issues=[])
        mems, rv = footing_members([(e, "S1")], {}, SITE)
        self.assertEqual(mems, [])
        self.assertTrue(any("without a mark" in r.text for r in rv))


class SkyPortCalibrationTests(unittest.TestCase):
    """Rules from the first production run on Sky Port (Dec 2026)."""

    def test_grid_style_column_marks(self):
        from app.services.bbs.dxf.plan_counts import COL_MARK
        for mk in ("A-13", "B-2", "PA-10", "PB-6", "C12", "SW-1"):
            self.assertTrue(COL_MARK.match(mk), mk)
        for mk in ("F-2", "S11", "FTG-1"):
            self.assertFalse(COL_MARK.match(mk), mk)

    def test_wall_without_size_is_reported_not_negative(self):
        sets = [FoundationBarSet(role="vertical", direction="vertical", dia=16, spacing_mm=150, count=None, bar_length_mm=None,
                                 legs="none", leg_mm=None, faces=2, callout="16#@150")]
        w = WallEntryExtract(name="Retaining wall section Z-Z", thickness_mm=0, length_mm=0, count=1, height_mm=0, embed_mm=None,
                             bar_sets=sets, confidence="low", issues=[])
        mems, rv = wall_members([(w, "S1")], SITE)
        self.assertEqual(mems, [])
        self.assertTrue(any("size not read" in r.text for r in rv))


class OutlineByContentTests(unittest.TestCase):
    def test_rafts_footings_and_building_line(self):
        """RF1 / RF2: outlines are chosen by what they hold; a dotted building line is never the raft; two
        rafts are both kept; a small outline round one column is a footing."""
        from app.services.bbs.dxf import outline as O
        from app.services.bbs.dxf.index import load_dxf
        with tempfile.TemporaryDirectory() as d:
            doc = ezdxf.new()
            msp = doc.modelspace()
            box = [(0, 0), (90000, 0), (90000, 60000), (0, 60000)]
            msp.add_lwpolyline(box, close=True, dxfattribs={"layer": "DOTE LINE"})        # building line
            for x0 in (5000, 45000):                                                    # two 30 x 30 m rafts
                msp.add_lwpolyline([(x0, 5000), (x0 + 30000, 5000), (x0 + 30000, 35000), (x0, 35000)], close=True,
                                   dxfattribs={"layer": "RAFT"})
                for i in range(3):
                    msp.add_text(f"C{i + 1}", height=250).set_placement((x0 + 5000 + 8000 * i, 20000))
            msp.add_lwpolyline([(10000, 45000), (12500, 45000), (12500, 47500), (10000, 47500)], close=True,
                               dxfattribs={"layer": "FOOTING"})                          # one column: a footing
            msp.add_text("C9", height=250).set_placement((11000, 46000))
            path = str(Path(d) / "r.dxf")
            doc.saveas(path)
            geo = O.raft_outline(load_dxf(path), (-1000, -1000, 200000, 120000))
            self.assertEqual(sorted(round(g.area / 1e6) for g in geo.outlines), [900, 900])
            self.assertEqual(len(geo.footings), 1)
            self.assertTrue(any("1 footing" in n for n in geo.notes))
            self.assertTrue(any("2 separate outlines" in n for n in geo.notes))


class LooseOutlineVoidTests(unittest.TestCase):
    def test_loose_raft_and_voids(self):
        """RF3: a raft drawn as four loose lines (one corner missing by 3 mm) is closed; a box with an X
        and a box labelled VOID are openings, deducted from the mesh."""
        from app.services.bbs.compute.raft import raft_members
        from app.services.bbs.conventions import get_conventions
        from app.services.bbs.dxf import outline as O
        from app.services.bbs.dxf.index import load_dxf
        with tempfile.TemporaryDirectory() as d:
            doc = ezdxf.new()
            msp = doc.modelspace()
            pts = [(0, 0), (30000, 0), (30000, 20000), (0, 20000)]
            for a, b in zip(pts, pts[1:] + [(3, 0)]):
                msp.add_line(a, b, dxfattribs={"layer": "RAFT OUTLINE"})
            for i in range(3):
                msp.add_text(f"C{i + 1}", height=250).set_placement((5000 + 8000 * i, 15000))
            msp.add_lwpolyline([(4000, 4000), (7000, 4000), (7000, 7000), (4000, 7000)], close=True, dxfattribs={"layer": "S-MISC"})
            msp.add_line((4000, 4000), (7000, 7000), dxfattribs={"layer": "S-MISC"})
            msp.add_line((4000, 7000), (7000, 4000), dxfattribs={"layer": "S-MISC"})
            msp.add_lwpolyline([(15000, 4000), (17000, 4000), (17000, 6000), (15000, 6000)], close=True, dxfattribs={"layer": "S-MISC"})
            msp.add_text("VOID", height=200).set_placement((15500, 5000))
            msp.add_lwpolyline([(22000, 4000), (24000, 4000), (24000, 6000), (22000, 6000)], close=True, dxfattribs={"layer": "S-MISC"})
            path = str(Path(d) / "r.dxf")
            doc.saveas(path)
            geo = O.raft_outline(load_dxf(path), (-1000, -1000, 60000, 40000))
            self.assertIsNotNone(geo.outline)
            self.assertAlmostEqual(geo.outline.area / 1e6, 600, delta=1)
            self.assertTrue(any("loose lines" in n for n in geo.notes))
            self.assertEqual(sorted(round(g.area / 1e6) for g in geo.voids), [4, 9])
            conv = get_conventions("is_code_default")
            mesh = {("raft", "x"): (16, 200, "both"), ("raft", "y"): (16, 200, "both")}
            m0, _ = raft_members(geo.outline, [], mesh, conv, 1000)
            m1, _ = raft_members(geo.outline, [], mesh, conv, 1000, voids=geo.voids)
            run = lambda m: sum(r.nbar * r.cut_m for r in m[0].rows)
            self.assertLess(run(m1), run(m0))
            self.assertIn("2 void(s)", m1[0].remark)


class RotatedRaftTests(unittest.TestCase):
    def test_mesh_follows_a_turned_grid(self):
        """RF8: a 20 x 10 m raft turned 35 deg takes the same mesh as the same raft on X / Y."""
        from shapely import affinity
        from shapely.geometry import box
        from app.services.bbs.compute.raft import grid_angle, raft_members
        from app.services.bbs.conventions import get_conventions
        conv = get_conventions("is_code_default")
        mesh = {("raft", "x"): (16, 200, "both"), ("raft", "y"): (16, 200, "both")}
        flat = box(0, 0, 20000, 10000)
        turned = affinity.rotate(flat, 35, origin=(0, 0))
        self.assertAlmostEqual(grid_angle(turned), 35.0, delta=0.5)
        self.assertEqual(grid_angle(flat), 0.0)
        kg = []
        for g in (flat, turned):
            mems, rv = raft_members(g, [], mesh, conv, 600, "S1")
            kg.append(sum(r.kg(conv) for m in mems for r in m.rows))
        self.assertAlmostEqual(kg[1], kg[0], delta=0.01 * kg[0])
        self.assertTrue(any("turned 35.0 deg" in r.text for r in rv))


class RaftFaceSheetTests(unittest.TestCase):
    def _sheet(self, d):
        doc = ezdxf.new()
        msp = doc.modelspace()
        msp.add_lwpolyline([(0, 0), (30000, 0), (30000, 20000), (0, 20000)], close=True, dxfattribs={"layer": "RAFT"})
        for i in range(3):
            msp.add_text(f"C{i + 1}", height=250).set_placement((5000 + 8000 * i, 15000))
        msp.add_text("PROVIDE 16%%127@200%%128", height=250).set_placement((12000, -1500))
        msp.add_text("@BTM IN X DIRN.", height=250).set_placement((12000, -1000))
        # one extra zone: the bar, its callout under it, the distribution dimension across it
        msp.add_lwpolyline([(5000, 8150), (5200, 8000), (11000, 8000), (11200, 8150)], dxfattribs={"layer": "STEEL"})
        msp.add_text("20%%127@150%%128(2ND)", height=200).set_placement((7500, 7500))
        dim = msp.add_linear_dim(base=(8000, 8000), p1=(8100, 6500), p2=(8100, 9500), angle=90,
                                 dxfattribs={"layer": "STEEL DIRRECTION"})
        dim.render()
        # a bar with no callout near it is reported, not guessed
        msp.add_lwpolyline([(20000, 4000), (26000, 4000)], dxfattribs={"layer": "STEEL"})
        msp.add_linear_dim(base=(23000, 4000), p1=(23100, 3000), p2=(23100, 5000), angle=90,
                           dxfattribs={"layer": "STEEL DIRRECTION"}).render()
        path = str(Path(d) / "f.dxf")
        doc.saveas(path)
        return path

    def test_title_gives_face_and_direction(self):
        from app.services.bbs.dxf.sheets import classify_title
        from app.services.bbs.extract.raft_faces import face_of_title
        self.assertEqual(face_of_title("BOTTOM REINFORCEMENT DETAILS- Y DIRECTION AND FOOTING SCHEDULE"), ("bottom", "y"))
        self.assertEqual(face_of_title("TOP REINFORCEMENT DETAILS -X DIRECTION 1:150"), ("top", "x"))
        self.assertEqual(classify_title("TOP REINFORCEMENT DETAILS -Y DIRECTION 1:150 AUG 2026"), "raft_face")
        self.assertNotEqual(classify_title("SEVENTH FLOOR SLAB TOP REINFORCEMENT X DIRECTION"), "raft_face")
        # SH5: BITS column bar placing sheets and COM3's ring / core detail sheets belong to the column schedule
        self.assertEqual(classify_title("COLUMN BAR PLACING (PART-1) 1:100 AUG 2026"), "column_schedule")
        self.assertEqual(classify_title("CORE DETAIL"), "column_schedule")
        self.assertEqual(classify_title("BEAM RING DETAIL"), "beam_detail")

    def test_face_sheet_read_by_code(self):
        """RF6: the mesh note goes to the raft; the zone is bar + callout + distribution dimension."""
        from app.services.bbs.extract.raft_faces import face_rafts
        from app.services.bbs.models import SheetInfo
        conv = get_conventions("is_code_default")
        with tempfile.TemporaryDirectory() as d:
            idx = load_dxf(self._sheet(d))
            sh = SheetInfo(id="P04", bbox=(-15000, -10000, 50000, 35000), title="BOTTOM REINFORCEMENT DETAILS- X DIRECTION")
            mems, rv, info = face_rafts(idx, [sh], conv, depth=1000)
        mesh = [m for m in mems if m.description == "Raft through mesh"]
        self.assertEqual(len(mesh), 1)
        self.assertTrue(all("Bottom" in r.desc and "(Hz)" in r.desc for r in mesh[0].rows if r.desc != "Lap"))
        self.assertTrue(all(r.dia == 16 for r in mesh[0].rows))
        ext = [r for m in mems if m.description != "Raft through mesh" for r in m.rows]
        self.assertEqual([(r.nbar, r.dia, r.cut_m) for r in ext], [(21, 20, 6.2)])
        self.assertIn("LAYER 2", [m.item for m in mems if m.description != "Raft through mesh"][0])
        self.assertTrue(any("no callout near it" in r.text for r in rv))
        self.assertEqual(info["P04"]["zones"], 1)

    def test_bars_at_a_void_get_legs(self):
        conv = get_conventions("is_code_default")
        raft, void = box(0, 0, 30000, 20000), box(10000, 5000, 20000, 15000)
        mesh = {("raft", "x"): (16, 200, "bottom")}
        on, _ = raft_members(raft, [], mesh, conv, 1000, voids=[void], directions=("x",))
        off, _ = raft_members(raft, [], mesh, conv.model_copy(update={"raft_void_legs": False}), 1000, voids=[void], directions=("x",))
        run = lambda m: sum(r.nbar * r.cut_m for r in m[0].rows)
        n_cut = int(10000 // 200) + 1                       # bars cut by the void, each with 2 more legs
        self.assertAlmostEqual(run(on) - run(off), 2 * n_cut * conv.raft_edge_leg_mm / 1000 if conv.raft_edge_leg == "fixed"
                               else 2 * n_cut * (1000 - 2 * conv.foundation_cover_mm) / 1000, delta=2.0)
        self.assertFalse(any("Vert" in r.desc for r in on[0].rows))


class RaftDepthTests(unittest.TestCase):
    def test_depth_layout_zones_steps_and_chairs(self):
        """RF4 / RF9 / RF10: 'RAFT DEPTH=1200' and a 'D=1650' tag just outside its zone; top bars step
        into the zone at each edge; chairs counted per m2 of each depth."""
        from app.services.bbs.compute.raft import chair_members, step_rows
        from app.services.bbs.extract.raft_depths import depth_layout
        conv = get_conventions("bits_site")
        with tempfile.TemporaryDirectory() as d:
            doc = ezdxf.new()
            msp = doc.modelspace()
            msp.add_lwpolyline([(0, 0), (30000, 0), (30000, 20000), (0, 20000)], close=True, dxfattribs={"layer": "RAFT"})
            for i in range(3):
                msp.add_text(f"C{i + 1}", height=250).set_placement((5000 + 8000 * i, 15000))
            msp.add_text("RAFT DEPTH=1200", height=250).set_placement((15000, 18000))
            msp.add_lwpolyline([(4000, 4000), (8000, 4000), (8000, 8000), (4000, 8000)], close=True, dxfattribs={"layer": "Footing"})
            msp.add_text("D=1650", height=250).set_placement((5000, 8600))            # above the zone, not in it
            msp.add_lwpolyline([(4900, 8500), (6900, 8500), (6900, 9000), (4900, 9000)], close=True, dxfattribs={"layer": "DEPTH C"})
            msp.add_text("D=1200", height=250).set_placement((20000, 5000))           # same as the raft: no zone
            path = str(Path(d) / "dl.dxf")
            doc.saveas(path)
            idx = load_dxf(path)
            geo = O.raft_outline(idx, (-10000, -10000, 50000, 35000))
            lay = depth_layout(idx, (-10000, -10000, 50000, 35000), geo.outlines or [geo.outline])[0]
        self.assertEqual(lay["depth"], 1200)
        self.assertEqual([(round(z.area / 1e6), dz) for z, dz in lay["zones"]], [(16, 1650)])
        rows, _ = step_rows(lay["outline"], lay["zones"], 1200, "top", "x", 16, 200, conv)
        n_bars = len([v for v in range(50, 20000 - 50 + 1, 200) if 4000 <= v <= 8000])
        self.assertEqual(rows[0].nbar, 2 * n_bars)
        self.assertAlmostEqual(rows[0].cut_m, (1650 - 50 - 1200 + 300) / 1000)
        self.assertEqual(step_rows(lay["outline"], lay["zones"], 1200, "bottom", "x", 16, 200, conv)[0], [])
        mems, _ = chair_members(lay["outline"], 1200, lay["zones"], [16, 16, 16, 16], conv, "Raft")
        rows = mems[0].rows
        self.assertEqual([r.nbar for r in rows], [584, 16])          # 600 - 16 m2 body, 16 m2 zone, 1 per m2
        self.assertEqual(rows[0].dia, 16)
        self.assertAlmostEqual(rows[0].cut_m, (2 * (1200 - 100 - 64) + 1235) / 1000)
        self.assertEqual(mems[0].element, "chair")


class MeshFootingTests(unittest.TestCase):
    def test_combined_footing_drawn_as_raft(self):
        """RF11: outline + mark + depth tags + main mesh dimension, and an extra plan (a copy of the
        outline) whose extra zones are distribution dimensions crossed by a drawn bar."""
        import ezdxf
        from app.services.bbs.conventions import get_conventions
        from app.services.bbs.dxf.index import load_dxf
        from app.services.bbs.extract.mesh_footings import mesh_footing_members, mesh_footings
        with tempfile.TemporaryDirectory() as d:
            p = str(Path(d) / "cf.dxf")
            doc = ezdxf.new(); msp = doc.modelspace()
            for oy in (0, -30000):                                   # footing plan, then the extra plan
                msp.add_lwpolyline([(0, oy), (20000, oy), (20000, oy + 10000), (0, oy + 10000)], close=True, dxfattribs={"layer": "FOOTING L"})
                msp.add_lwpolyline([(2000, oy + 2000), (7000, oy + 2000), (7000, oy + 7000), (2000, oy + 7000)], close=True,
                                   dxfattribs={"layer": "FOOTING L"})
            msp.add_text("CF-1", dxfattribs={"insert": (10000, 9000), "height": 200})
            msp.add_text("D-1500", dxfattribs={"insert": (12000, 5000), "height": 200})
            msp.add_text("D-2100", dxfattribs={"insert": (3000, 6000), "height": 200})
            msp.add_linear_dim(base=(0, 8000), p1=(0, 8000), p2=(20000, 8000),
                               text="#25@200 C/C B/W AT TOP & BOTT. MAIN REINFORCEMENT", dxfattribs={"layer": "DIM"}).render()
            # extra zone: bars run in y across the 5000 zone, spread over x by the dimension
            msp.add_linear_dim(base=(2000, -26000), p1=(2000, -26000), p2=(7000, -26000), angle=0,
                               text="#32@100 C/C EXT. At Bottom", dxfattribs={"layer": "DIM"}).render()
            msp.add_line((4500, -28000), (4500, -23000), dxfattribs={"layer": "STEEL M"})
            msp.add_linear_dim(base=(15000, -24000), p1=(15000, -27000), p2=(15000, -24000), angle=90,
                               text="#20@100 C/C EXT. AT TOP", dxfattribs={"layer": "DIM"}).render()   # no bar drawn
            doc.saveas(p)
            idx = load_dxf(p)
            found = mesh_footings(idx, (-5000, -40000, 40000, 20000))
            self.assertEqual(len(found), 1)
            f = found[0]
            self.assertEqual((f["mark"], f["mesh"], f["depth"]), ("CF-1", (25, 200), 1500))
            self.assertEqual([D for _, D in f["zones"]], [2100])
            self.assertEqual([(e.position, e.direction, e.dia, e.spacing_mm, e.bar_length_mm, e.distribution_mm) for e in f["extras"]],
                             [("bottom", "y", 32, 100, 5000, 5000)])
            self.assertTrue(any("no drawn bar" in n for n in f["notes"]))
            mems, rv = mesh_footing_members(found, get_conventions("gbpl_c3_site"), "S1")
            self.assertTrue(mems and all(m.element == "footing" and m.item.startswith("CF-1") for m in mems))
            self.assertEqual(sorted({r.dia for m in mems for r in m.rows}), [25, 32])
