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
from app.services.bbs.extract.column_schedule import column_members, read_schedule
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


if __name__ == "__main__":
    unittest.main()
