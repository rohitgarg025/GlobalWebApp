"""Column schedules written as a text table, read in code (CL1, CL2)."""
import tempfile
import unittest
from pathlib import Path

import ezdxf

from app.services.bbs.dxf.index import load_dxf
from app.services.bbs.extract.column_table import band_range, detail_ref, pick_band, read_text_table, resolve_detail_ties, table_entries
from app.services.bbs.models import ColumnEntryExtract
from app.services.bbs.models import SheetInfo

BANDS = [("FOOTING FLOOR", "GROUND FLOOR"), ("GROUND FLOOR", "FIRST FLOOR"), ("FIRST FLOOR", "SECOND FLOOR")]


def _t(msp, s, x, y, h=80, rot=0):
    msp.add_text(s, height=h, rotation=rot).set_placement((x, y))


def _schedule(path):
    """Two marks x three bands; band lines written turned 90 deg; marks in a row under the table;
    the section sketch's face labels (2#16) sit right of the values and are not totals."""
    doc = ezdxf.new()
    msp = doc.modelspace()
    W, H = 1600, 1100
    for j, (lo, hi) in enumerate(BANDS):
        y = -j * H
        _t(msp, lo, -900, y - 700, rot=90)
        _t(msp, "TO", -750, y - 500, rot=90)
        _t(msp, hi, -600, y - 700, rot=90)
        for i in range(2):
            x = i * W
            _t(msp, "SIZE", x, y, 64)
            _t(msp, "230X600" if i == 0 else "300X900", x + 400, y)
            _t(msp, "MIX.", x, y - 270, 64)
            _t(msp, "M-30", x + 500, y - 270)
            _t(msp, "REINF.", x, y - 540, 64)
            _t(msp, f"{4 + 2 * j}#16", x + 550, y - 480)
            _t(msp, "+6#12", x + 500, y - 590)
            _t(msp, "2#16", x + 1100, y - 500)          # sketch face label
            _t(msp, "RINGS", x, y - 820, 64)
            _t(msp, "8@150C/C", x + 380, y - 810, 65)
    _t(msp, "COLUMN", -900, -3 * H - 300)
    _t(msp, "C-01", 400, -3 * H - 300)
    _t(msp, "C-02/C-05", W + 400, -3 * H - 300)
    doc.saveas(path)


class ColumnTableTest(unittest.TestCase):
    def test_cells_bands_and_marks(self):
        with tempfile.TemporaryDirectory() as d:
            p = str(Path(d) / "c.dxf")
            _schedule(p)
            idx = load_dxf(p)
            box = (-2000, -4000, 4000, 500)
            cells, issues = read_text_table(idx, box)
            self.assertEqual(len(cells), 6)
            self.assertEqual(issues, [])
            c = next(c for c in cells if c.marks == ["C-02", "C-05"] and c.band.startswith("GROUND"))
            self.assertEqual(c.size, (300, 900))
            self.assertEqual([(g.count, g.dia) for g in c.bars], [(6, 16), (6, 12)])
            self.assertEqual(c.rings, "8@150C/C")
            self.assertEqual(c.band, "GROUND FLOOR TO FIRST FLOOR")
            self.assertEqual(band_range(c.band), (0.0, 1.0))
            low, how = pick_band(cells, "")
            self.assertTrue(all(x.band.startswith("FOOTING") for x in low) and "lowest" in how)
            mid, how = pick_band(cells, "1st floor")
            self.assertTrue(all(x.band == "FIRST FLOOR TO SECOND FLOOR" for x in mid), how)
            sheet = SheetInfo(id="S1", bbox=box, kind="column_schedule", title="COLUMN SCHEDULE")
            entries, notes, bands, ids = table_entries(idx, [sheet], "GROUND FLOOR TO FIRST FLOOR")
            self.assertEqual(ids, ["S1"])
            self.assertEqual(sorted(tuple(e.marks) for e, _ in entries), [("C-01",), ("C-02", "C-05")])
            self.assertEqual(entries[0][0].tie_text, "8@150C/C")

    def test_not_a_text_table(self):
        with tempfile.TemporaryDirectory() as d:
            p = str(Path(d) / "n.dxf")
            doc = ezdxf.new()
            _t(doc.modelspace(), "C-01", 0, 0)
            doc.saveas(p)
            self.assertIsNone(read_text_table(load_dxf(p), (-100, -100, 1000, 1000)))


if __name__ == "__main__":
    unittest.main()


class ScheduleVsLayoutTest(unittest.TestCase):
    def test_zero_padding_and_unscheduled_marks(self):
        from app.services.bbs.compute.columns import column_members
        from app.services.bbs.conventions import get_conventions
        from app.services.bbs.models import BarGroup, ColumnEntryExtract
        e = ColumnEntryExtract(marks=["C01", "C-02"], shape="rectangular", b_mm=300, d_mm=600,
                               bars=[BarGroup(count=8, dia=16)], bars_along_b=None, bars_along_d=None,
                               tie_legend_id=None, tie_text="8@150", band_label="GF", confidence="high", issues=[])
        mems, rv = column_members([(e, "S1")], [], {"C1": 3, "C2": 2, "SW5": 1}, get_conventions())
        self.assertEqual(mems[0].rows[0].nos_members, 5)
        self.assertFalse(any("no layout count" in r.text or "not found" in r.text for r in rv))
        self.assertTrue(any("in no schedule entry" in r.text and "SW5" in r.text for r in rv))


class DetailTiesTest(unittest.TestCase):
    def test_ties_by_detail_reference(self):
        """CL8: a schedule cell saying 'As Per Detail "A"' takes the spacings written on Detail A."""
        self.assertEqual(detail_ref('As Per Detail "A"'), "A")
        self.assertIsNone(detail_ref("8@150C/C"))
        with tempfile.TemporaryDirectory() as d:
            p = str(Path(d) / "t.dxf")
            doc = ezdxf.new(); msp = doc.modelspace()
            _t(msp, 'TYPICAL DETAIL"A" OF RING', 0, 0)
            _t(msp, "8mm#@ 100 C/C", 500, 4000); _t(msp, "8mm#@ 100 C/C", 500, 12000)
            _t(msp, "8mm#@200 C/C", -1500, 8000)
            _t(msp, "10#@150 C/C", 60000, 8000)                     # another detail, out of reach
            doc.saveas(p)
            idx = load_dxf(p)
            mk = lambda txt: ColumnEntryExtract(marks=["C1"], shape="rectangular", b_mm=300, d_mm=600, bars=[], bars_along_b=None,  # noqa: E731
                                                bars_along_d=None, tie_legend_id=None, tie_text=txt, band_label="", confidence="high", issues=[])
            ents = [(mk('As Per Detail "A"'), "f-S1"), (mk("8@150"), "f-S1"), (mk('As per detail "B"'), "f-S1")]
            legend = {}
            notes = resolve_detail_ties(ents, legend, idx, [(-5000, -5000, 5000, 20000)])
            lg = legend["DETAILA"]
            self.assertEqual((lg.end_zone_dia, lg.end_zone_spacing_mm, lg.mid_zone_spacing_mm), (8, 100, 200))
            self.assertEqual([e.tie_legend_id for e, _ in ents], ["DETAILA", None, None])
            self.assertTrue(any('detail "B"' in n and "not taken off" in n for n in notes))
