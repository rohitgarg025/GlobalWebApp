"""Code readers added with Commercial-3: dimension bar zones, flat-slab drops, column schedule tables,
site BBS workbooks, DWG conversion errors."""
import tempfile
import unittest
from pathlib import Path

import ezdxf
import openpyxl

from app.services.bbs.compute.flat_slab import drop_members, find_drops, zone_rows
from app.services.bbs.conventions import get_conventions
from app.services.bbs.dxf.convert import DwgConvertError, ensure_dxf
from app.services.bbs.dxf.dimbars import associate, bar_counts, collect, parse_spec
from app.services.bbs.extract.column_schedule import column_members, core_details, read_schedule, ring_sets
from app.services.bbs.site_bbs import audit, read_workbook

BOX = (-10000, -10000, 30000, 30000)


def _dot(msp, x, y):
    # a donut, as AutoCAD writes it: 2-vertex polyline, bulge 1, width
    msp.add_lwpolyline([(x - 30, y, 0, 0, 1), (x + 30, y, 0, 0, 1)], format="xyseb", dxfattribs={"layer": "beam1", "const_width": 60})


def _spec_dim(msp, p1, p2, base, text, layer="RING"):
    d = msp.add_aligned_dim(p1=p1, p2=p2, distance=0, dxfattribs={"layer": layer})
    d.dimension.dxf.text = text
    d.dimension.dxf.defpoint = base
    d.render()
    return d


class SpecTest(unittest.TestCase):
    def test_forms(self):
        self.assertEqual(parse_spec("#25@125C/C\\P  EXT. AT TOP")["spacing"], 125)
        self.assertEqual(parse_spec("#25@125C/C EXT. AT TOP")["face"], "top")
        self.assertEqual(parse_spec("5#10 Ext. at Equal Spacing")["count"], 5)
        s = parse_spec("6L-10@100C/C")
        self.assertEqual((s["dia"], s["spacing"], s["legs"]), (10, 100, 6))
        self.assertTrue(parse_spec("#12@300C/C B/W MAIN REINF. AT BOTT.")["bw"])
        self.assertIsNone(parse_spec("T.O.C._+32625"))


class ZoneTest(unittest.TestCase):
    def _doc(self):
        doc = ezdxf.new(); msp = doc.modelspace()
        # two alternate horizontal bars 6425 and 7995 long, crossed by a vertical spec dimension over 5000 @90
        msp.add_lwpolyline([(0, 2000), (6425, 2000)], dxfattribs={"layer": "DROP STEEL"})
        msp.add_lwpolyline([(-1570, 2175), (6425, 2175)], dxfattribs={"layer": "DROP STEEL"})
        _spec_dim(msp, (3000, 0), (3000, 5000), (3000, 0), "#25@90C/C\\P  EXT. AT TOP")
        _dot(msp, 3000, 2000); _dot(msp, 3000, 2175)
        # the same 7995 bar seen through a coarser zone @180 over 6800 (a second dimension line)
        _spec_dim(msp, (-1000, -900), (-1000, 5900), (-1000, -900), "#25@180 C/C EXT. AT TOP")
        _dot(msp, -1000, 2175)
        return doc

    def test_dimension_line_finds_marked_bars(self):
        msp = list(self._doc().modelspace())
        dims, bars, dots = collect(msp, BOX)
        associate(dims, bars, dots)
        g = [g for g in dims if "@90" in g.text][0]
        self.assertEqual(g.count, 56)                       # 5000 / 90 + 1
        self.assertEqual(sorted(round(b.length) for b in g.bars), [6425, 7995])

    def test_bar_in_two_zones_counted_once_with_larger_share(self):
        msp = list(self._doc().modelspace())
        dims, bars, dots = collect(msp, BOX)
        associate(dims, bars, dots)
        got = {round(b.length): n for b, d, n, gs in bar_counts(dims)}
        self.assertEqual(got[6425], 28)                     # half of the @90 zone
        self.assertEqual(got[7995], 38)                     # @180 over 6800 beats 28 from the @90 zone

    def test_zone_rows_both_ways(self):
        doc = ezdxf.new(); msp = doc.modelspace()
        msp.add_lwpolyline([(0, 1000), (20000, 1000)], dxfattribs={"layer": "BEAM STEEL MIN"})
        _spec_dim(msp, (5000, 0), (5000, 15000), (5000, 0), "#12@300C/C B/W MAIN REINF. AT BOTT.")
        _dot(msp, 5000, 1000)
        rows, issues, _ = zone_rows(list(msp), BOX, get_conventions("gbpl_c3_site"), "test", mesh=True)
        self.assertEqual(issues, [])
        self.assertEqual([r.nbar for r in rows], [51, 67])     # 15000/300+1 along, 20000/300+1 across
        self.assertAlmostEqual(rows[0].cut_m, (20000 + 44 * 12) / 1000)   # one lap past 12 m


class DropTest(unittest.TestCase):
    def test_drop_found_and_steel(self):
        doc = ezdxf.new(); msp = doc.modelspace()
        msp.add_lwpolyline([(0, 0), (5000, 0), (5000, 5000), (0, 5000)], close=True, dxfattribs={"layer": "Typical Floor Framing (capital)"})
        msp.add_text("D-450", dxfattribs={"insert": (2400, 2500)})
        msp.add_text("D-450", dxfattribs={"insert": (12400, 2500)})       # a second drop with no outline
        texts = [(e.dxf.insert.x, e.dxf.insert.y, e.dxf.text) for e in msp.query("TEXT")]
        caps = find_drops(list(msp), BOX, texts)
        self.assertEqual(len(caps), 2)
        self.assertTrue(caps[1]["assumed"])
        m = drop_members(caps[:1], get_conventions("gbpl_c3_site"), "t")[0]
        self.assertEqual([r.nbar for r in m.rows], [51, 51, 26 * 26])


class ColumnScheduleTest(unittest.TestCase):
    def test_ring_panel_without_cover_outline(self):
        """CL3: a ring panel with no cover outline drawn is read from the steel inside its frame."""
        doc = ezdxf.new(); msp = doc.modelspace()
        msp.add_lwpolyline([(0, 0), (2000, 0), (2000, 1800), (0, 1800)], close=True, dxfattribs={"layer": "FRAMING LINE"})
        msp.add_text("R- (230X900) FOR 18 # BAR", dxfattribs={"insert": (50, 50)})
        msp.add_lwpolyline([(300, 400), (480, 400), (480, 1550), (300, 1550)], close=True, dxfattribs={"layer": "STEEL MIN"})
        for y in (700, 1000, 1300):
            msp.add_lwpolyline([(300, y), (480, y), (480, y + 50)], dxfattribs={"layer": "STEEL MIN"})
        msp.add_lwpolyline([(3000, 400), (3500, 400), (3500, 900)], dxfattribs={"layer": "STEEL MIN"})   # outside the frame
        got = ring_sets(msp)
        self.assertEqual(list(got), [(230, 900, 18)])
        self.assertAlmostEqual(got[(230, 900, 18)], 2 * (180 + 1150) + 3 * 230)

    def test_core_detail(self):
        """A core drawn beside its schedule column: rings (long pieces) and links (short) per row, the
        note beside the row, and the row standing for the two storey cells next to it."""
        doc = ezdxf.new(); msp = doc.modelspace()
        cells = [dict(mark="CORE-1", frm=f, to=t, x=0, y=y, b=300, D=0, ring=8, bars=[(40, 16)])
                 for f, t, y in [("SIXTH FLOOR", "SEVENTH FLOOR", -2160), ("SEVENTH FLOOR", "EIGHTH FLOOR", 0)]]
        for x0 in (2000, 6000):                                      # two wall legs, each one ring piece
            msp.add_lwpolyline([(x0, -2500), (x0 + 3000, -2500), (x0 + 3000, -2300), (x0, -2300)], close=True)
        for k in range(10):                                          # ten links, 300 mm across the wall
            msp.add_lwpolyline([(2100 + 280 * k, -2550), (2100 + 280 * k, -2250), (2150 + 280 * k, -2250)])
        msp.add_text("Ring #10@150 C/C", dxfattribs={"insert": (4000, -1300)})
        msp.add_text("Link #8@100 C/C", dxfattribs={"insert": (6500, -1300)})
        msp.add_text("Ring #8@100 C/C", dxfattribs={"insert": (4000, -9000)})   # another row's note, far off
        d, issues = core_details(msp, cells)
        self.assertEqual(issues, [])
        self.assertEqual(sorted(d), [(0, -2160), (0, 0)])
        ring, link = d[(0, 0)]["ring"], d[(0, 0)]["link"]
        self.assertEqual(ring[:2], (10, 150.0)); self.assertAlmostEqual(ring[2], 2 * 6400)
        self.assertEqual(link[:2], (8, 100.0)); self.assertAlmostEqual(link[2], 10 * 350)
        mems, _ = column_members(cells, {}, [("SEVENTH FLOOR", "EIGHTH FLOOR", 3000, "7-8")],
                                 get_conventions("gbpl_c3_site"), cores=d)
        rows = {r.desc: r for r in mems[0].rows}
        self.assertEqual((rows["Ring sets #10@150"].nbar, rows["Ring sets #10@150"].cut_m), (20, 12.8))
        self.assertEqual(rows["Link sets #8@100"].nbar, 30)
        self.assertFalse(any(r.source == "assumption" for r in mems[0].rows))

    def test_table(self):
        doc = ezdxf.new(); msp = doc.modelspace()
        for k, (mark, size, bars) in enumerate([("C-1", "900X900", ["28-20#"]), ("C-2", "230X1200", ["22-16#", "+6-12#"])]):
            x = 1000 + 3619 * k
            msp.add_text("SIZE", dxfattribs={"insert": (x, 0)}); msp.add_text(size, dxfattribs={"insert": (x + 800, 0)})
            msp.add_text("MIX.", dxfattribs={"insert": (x, -500)}); msp.add_text("M-35", dxfattribs={"insert": (x + 800, -500)})
            msp.add_text("REINF.", dxfattribs={"insert": (x, -1100)})
            for j, b in enumerate(bars):
                msp.add_text(b, dxfattribs={"insert": (x + 800, -1100 - 400 * j)})
            msp.add_text("RINGS", dxfattribs={"insert": (x, -1650)}); msp.add_text("8 MM", dxfattribs={"insert": (x + 800, -1650)})
            msp.add_text(mark, dxfattribs={"insert": (x + 1211, -2400)})
        msp.add_text("SEVENTH FLOOR", dxfattribs={"insert": (-600, -1000), "rotation": 90})
        msp.add_text("EIGHTH FLOOR", dxfattribs={"insert": (-100, -1000), "rotation": 90})
        cells = read_schedule(msp)
        self.assertEqual([(c["mark"], c["frm"], c["to"], c["b"], c["D"]) for c in cells],
                         [("C-1", "SEVENTH FLOOR", "EIGHTH FLOOR", 900, 900), ("C-2", "SEVENTH FLOOR", "EIGHTH FLOOR", 230, 1200)])
        self.assertEqual(cells[1]["bars"], [(22, 16), (6, 12)])
        mems, rv = column_members(cells, {}, [("SEVENTH FLOOR", "EIGHTH FLOOR", 3500, "7-8")], get_conventions("gbpl_c3_site"))
        c1 = mems[0]
        self.assertEqual([r.desc for r in c1.rows][:1], ["Vertical bars 28-20#"])
        self.assertFalse(any("Laps" in r.desc for r in c1.rows))           # 20 mm: no lap in the C-3 site preset
        self.assertTrue(any("Laps" in r.desc for r in mems[1].rows))       # 16 mm and 12 mm are lapped
        self.assertEqual([r.nbar for r in c1.rows if r.desc.startswith("Ring")], [35])


class SiteBBSTest(unittest.TestCase):
    def _wb(self, path):
        wb = openpyxl.Workbook()
        for name, rows, total in (("8th slab", [("Cap-1", "Bottom", 1, 1, 51, 12, 6730), (None, "Top", 1, 1, 28, 25, 6450)], 900.0),
                                  ("8th slab copy", [("Cap-1", "Bottom", 1, 1, 51, 12, 6730), (None, "Top", 1, 1, 28, 25, 6450)], None)):
            ws = wb.create_sheet(name)
            ws.append(["GLOBAL", None, None, None, None, None, None, None, "8MM"])
            if total:
                ws.append([None, None, None, None, None, None, "WEGHT (Kg)", None, 0, 0, total])
            ws.append([None, "ITEM", "DESCRIPTION", "TOTAL ITEM", "NOS", None, "DIA", "C L"])
            for it, d, tot, nos, n, dia, cl in rows:
                ws.append([None, it, d, tot, nos, n, dia, cl])
            for _ in range(5):
                ws.append([None, None, "Bottom", 1, 1, 10.5, 12, 30])
        del wb["Sheet"]
        wb.save(path)

    def test_read_and_audit(self):
        with tempfile.TemporaryDirectory() as d:
            p = str(Path(d) / "site.xlsx"); self._wb(p)
            sheets = read_workbook(p)
            self.assertEqual(len(sheets["8th slab"]["rows"]), 7)
            self.assertAlmostEqual(sheets["8th slab"]["rows"][0]["kg"], 51 * 6.73 * 0.89, places=3)
            checks = {(f["sheet"], f["check"]) for f in audit(sheets)}
            self.assertIn(("8th slab", "total"), checks)
            self.assertIn(("8th slab copy", "copy"), checks)
            self.assertIn(("8th slab", "fraction"), checks)
            self.assertIn(("8th slab", "length"), checks)


class ConvertTest(unittest.TestCase):
    def test_dxf_passes_through_and_bad_input_fails_clearly(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "a.dxf"; ezdxf.new().saveas(p)
            self.assertEqual(ensure_dxf(p), str(p))
            q = Path(d) / "a.pdf"; q.write_bytes(b"%PDF")
            with self.assertRaises(DwgConvertError):
                ensure_dxf(q)


class DwgReadFallbackTest(unittest.TestCase):
    """IN2: dwg2dxf loses the drawing -> the DXF is rebuilt from `dwgread -O JSON`."""
    DUMP = {"OBJECTS": [
        {"object": "LAYER", "handle": [0, 1, 16], "name": "0"},
        {"object": "LAYER", "handle": [0, 1, 99], "name": "Steel"},
        {"object": "BLOCK_HEADER", "handle": [0, 1, 40], "name": "*Model_Space"},
        {"object": "BLOCK_HEADER", "handle": [0, 1, 50], "name": "ARW", "base_pt": [0, 0, 0]},
        {"entity": "LINE", "handle": [0, 2, 60], "entmode": 0, "ownerhandle": [4, 1, 50, 50], "layer": [5, 1, 16, 16],
         "start": [0, 0, 0], "end": [1, 0, 0]},
        {"entity": "INSERT", "handle": [0, 2, 61], "entmode": 2, "layer": [5, 1, 99, 99], "ins_pt": [5, 5, 0],
         "scale": [2, 2, 1], "rotation": 0, "block_header": [5, 1, 50, 50]},
        {"entity": "TEXT", "handle": [0, 2, 62], "entmode": 2, "layer": [5, 1, 99, 99], "ins_pt": [100, 200],
         "height": 100, "text_value": "2-16# THRU", "rotation": 0},
        {"entity": "LWPOLYLINE", "handle": [0, 2, 63], "entmode": 2, "layer": [5, 1, 99, 99], "flag": 512,
         "points": [[0, 0], [4000, 0], [4000, 600]], "bulges": []},
        {"entity": "DIMENSION_LINEAR", "handle": [0, 2, 64], "entmode": 2, "layer": [5, 1, 16, 16],
         "xline1_pt": [0, 0, 0], "xline2_pt": [4000, 0, 0], "def_pt": [4000, -500, 0], "text_midpt": [2000, -500],
         "dim_rotation": 0, "user_text": "", "act_measurement": 4000.0},
        {"entity": "SPLINE", "handle": [0, 2, 65], "entmode": 2, "layer": [5, 1, 16, 16], "degree": 3},
    ]}

    def test_rebuilt_from_json(self):
        import json
        from app.services.bbs.dxf.dwgjson import json_to_dxf
        from app.services.bbs.dxf.index import load_dxf
        with tempfile.TemporaryDirectory() as d:
            js, out = Path(d) / "a.json", Path(d) / "a.dxf"
            js.write_text(json.dumps(self.DUMP))
            info = json_to_dxf(js, out)
            idx = load_dxf(str(out))
        self.assertEqual((info["model"], info["blocks"]), (4, 1))
        self.assertEqual(info["skipped"], {"SPLINE (no points)": 1})
        self.assertEqual([t.text for t in idx.texts], ["2-16# THRU"])
        self.assertEqual([round(x.value) for x in idx.dims], [4000])
        self.assertIn("Steel", idx.layers)

    def test_ensure_dxf_falls_back_to_dwgread(self):
        import json, os, stat
        from unittest import mock
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            dwg = d / "a.dwg"; dwg.write_bytes(b"AC1018" + b"\0" * 100)
            empty = d / "empty.dxf"; ezdxf.new().saveas(empty)
            (d / "dump.json").write_text(json.dumps(self.DUMP | {"OBJECTS": self.DUMP["OBJECTS"] * 1}))
            fake2dxf = d / "dwg2dxf"; fake2dxf.write_text(f"#!/bin/sh\ncp {empty} \"$3\"\n")
            fakeread = d / "dwgread"; fakeread.write_text(f"#!/bin/sh\ncp {d / 'dump.json'} \"$4\"\n")
            for f in (fake2dxf, fakeread):
                f.chmod(f.stat().st_mode | stat.S_IEXEC)
            with mock.patch.dict(os.environ, {"BBS_DWG2DXF": str(fake2dxf), "BBS_DWGREAD": str(fakeread)}):
                out = ensure_dxf(dwg, d / "out", min_entities=3)
            self.assertEqual(len(list(ezdxf.readfile(out).modelspace())), 4)
            with mock.patch.dict(os.environ, {"BBS_DWG2DXF": str(fake2dxf), "BBS_DWGREAD": str(fakeread)}):
                with self.assertRaises(DwgConvertError) as cm:
                    ensure_dxf(dwg, d / "out", min_entities=50)
            self.assertIn("dwgread fallback found only 4", str(cm.exception))


if __name__ == "__main__":
    unittest.main()


class FloorLevelTest(unittest.TestCase):
    def test_storey_heights_from_levels(self):
        """CL5: storey height = level of the floor above less its own, from the level table on the drawing."""
        from app.services.bbs.dxf.levels import floor_key, floor_levels, storey_height
        self.assertEqual(floor_key("SEVENTH FLOOR"), floor_key("Seventh FL."))
        self.assertEqual(floor_key("7th floor"), "SEVENTH")
        lv, notes = floor_levels(["Seventh FL. Level FFL +29200mm", "EighthFL. Level FFL +32700mm",
                                  "Service FL. Level FFL +9300mm", "First FL. Level FFL +5800mm",
                                  "Second FL. Level FFL +11.700", "Seventh FL. Level FFL +29200mm",
                                  "Seventh FL. Level FFL +29250mm", "LVL+166 MM"])
        self.assertEqual(lv["EIGHTH"], 32700)
        self.assertEqual(lv["SECOND"], 11700)                  # metres with three decimals
        self.assertEqual(len(notes), 1)                        # seventh given two levels: the commoner kept
        self.assertEqual(storey_height(lv, "SEVENTH FLOOR", "EIGHTH FLOOR")[0], 3500)
        self.assertEqual(storey_height(lv, "FIRST FLOOR")[0], 3500)       # next floor up is the service floor
        self.assertIsNone(storey_height(lv, "NINTH FLOOR", "TENTH FLOOR")[0])

    def test_job_column_height(self):
        from types import SimpleNamespace
        from app.services.bbs.pipeline import _column_height
        conv = get_conventions("gbpl_c3_site")
        ix_ = SimpleNamespace(texts=[SimpleNamespace(text=t) for t in ("Sixth FL. Level FFL +25700mm", "Seventh FL. Level FFL +29200mm")])
        c2, how = _column_height(conv, SimpleNamespace(conventions={}, column_band="6th floor (band 5TH TO 7TH FLOOR)"), {"f": ix_})
        self.assertEqual(c2.floor_height_mm, 3500)
        self.assertIn("from levels", how)
        c3, how = _column_height(conv, SimpleNamespace(conventions={}, column_band="9th floor"), {"f": ix_})
        self.assertEqual(c3.floor_height_mm, conv.floor_height_mm)
        self.assertIn("not found", how)


class MainMeshNoteTest(unittest.TestCase):
    def test_tb_main_mesh_counts_as_frame(self):
        """A main mesh written '#10@300 C/C B/W AT T/B' (no 'MAIN REINF') marks the framing plan; an extra is not."""
        from app.services.bbs.dxf.paperspace import classify
        doc = ezdxf.new(); msp = doc.modelspace()
        msp.add_linear_dim(base=(0, 500), p1=(0, 0), p2=(30000, 0), text="#10@300 C/C B/W AT T/B").render()
        kind, score = classify(list(msp), (-1000, -1000, 31000, 2000))
        self.assertEqual(kind, "frame")
        doc2 = ezdxf.new(); m2 = doc2.modelspace()
        m2.add_linear_dim(base=(0, 500), p1=(0, 0), p2=(3000, 0), text="#16@100 C/C EXT. AT TOP & BOTT.").render()
        self.assertNotEqual(classify(list(m2), (-1000, -1000, 31000, 2000))[0], "frame")
