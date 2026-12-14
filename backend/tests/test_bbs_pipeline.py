"""End-to-end on a small synthetic drawing, with Claude replaced by saved responses."""
import json
import shutil
import tempfile
import unittest
from pathlib import Path

import ezdxf
import openpyxl

from app.services.bbs import pipeline
from app.services.bbs.dxf.index import load_dxf
from app.services.bbs.dxf.plan_counts import beam_counts
from app.services.bbs.dxf.sheets import find_sheets
from app.services.bbs.llm.client import ClaudeExtractor, Usage
from app.services.bbs.models import (BeamBar, BeamLineExtract, BeamRowExtract, BeamSpan, SheetNotesExtract, StirrupLegendEntry,
                        StirrupZone)

W, H = 90000, 60000


def _sheet(msp, x0, title, drg, h=250):
    msp.add_lwpolyline([(x0, 0), (x0 + W, 0), (x0 + W, H), (x0, H)], close=True)
    tx = x0 + W - 9000
    msp.add_text("DRAWING TITLE:", height=h).set_placement((tx, 9000))
    msp.add_text(title, height=h * 1.5).set_placement((tx, 8000))
    msp.add_text("DRG. NO.", height=h).set_placement((tx, 6000))
    msp.add_text(drg, height=h).set_placement((tx + 1500, 6000))
    msp.add_text("DATE", height=h).set_placement((tx, 4000))
    msp.add_text("03.03.2026", height=h).set_placement((tx + 1500, 4000))
    msp.add_text("R0", height=h).set_placement((tx + 6000, 4000))


def make_dxf(path: Path):
    doc = ezdxf.new()
    msp = doc.modelspace()
    _sheet(msp, 0, "SEVENTH FLOOR BEAM DETAILS", "VC/537/B-3010")
    # one beam elevation, true length horizontally, 4x depth
    y = 40000
    msp.add_lwpolyline([(5000, y), (11000, y), (11000, y + 2800), (5000, y + 2800)], close=True)
    for xx in (4700, 11000):
        msp.add_lwpolyline([(xx, y - 500), (xx + 300, y - 500), (xx + 300, y + 3300), (xx, y + 3300)], close=True)
    msp.add_line((4800, y + 2700), (11200, y + 2700))
    msp.add_line((4800, y + 100), (11200, y + 100))
    msp.add_text("2-20", height=250).set_placement((7000, y + 3600))
    msp.add_text("3-25", height=250).set_placement((7000, y - 700))
    msp.add_text("B1 (300X700)", height=350).set_placement((7000, y - 2500))
    for k in range(20):   # enough callout text for tiling statistics
        msp.add_text(f"{k}-16", height=250).set_placement((20000 + 1500 * k, 20000))
    msp.add_text("C1  10 (2L)@100c/c", height=250).set_placement((60000, 50000))
    _sheet(msp, 100000, "SEVENTH FLOOR FRAMING PLAN", "VC/537/GA-1010")
    for yy in (30000, 40000):     # two B1 beams, labels at both ends, second end offset 600 sideways
        msp.add_text("B1", height=250).set_placement((110000, yy))
        msp.add_text("B1", height=250).set_placement((116000, yy + 600))
        msp.add_line((109000, yy - 150), (117000, yy - 150))
    for k in range(60):
        msp.add_line((105000 + 1000 * k, 10000), (105000 + 1000 * k, 50000))
    doc.saveas(path)


def fixtures(d: Path):
    d.mkdir(parents=True, exist_ok=True)
    notes = SheetNotesExtract(stirrup_legend=[StirrupLegendEntry(code="C1", dia=10, legs=2, spacing_mm=100)], slab_legend=[],
                              default_slab_thickness_mm=None, lap_length_note="", cover_note="", other_relevant_notes=[])
    (d / "F1-S01_notes.json").write_text(notes.model_dump_json())
    row = BeamRowExtract(row_issues=[], lines=[BeamLineExtract(
        marks=["B1"], label_x=7000, label_y=37500, deleted=False, confidence="high", issues=[],
        spans=[BeamSpan(mark="B1", width_mm=300, depth_mm=700, x_start=5000, x_end=11000,
                        stirrup_zones=[StirrupZone(code="C1", dia=None, legs=None, spacing_mm=None, length_mm=None)])],
        bars=[BeamBar(position="top", count=2, dia=20, x_start=4800, x_end=11200, left_end="bent", right_end="bent",
                      left_leg_mm=None, right_leg_mm=None, callout="2-20"),
              BeamBar(position="bottom", count=3, dia=25, x_start=4800, x_end=11200, left_end="straight",
                      right_end="straight", left_leg_mm=None, right_leg_mm=None, callout="3-25")])])
    (d / "F1-S01_beamrow00_00.json").write_text(row.model_dump_json())


def test_sheets_and_counts(tmp_path):
    p = tmp_path / "t.dxf"
    make_dxf(p)
    idx = load_dxf(str(p))
    sheets = find_sheets(idx)
    kinds = sorted((s.kind, s.drawing_no) for s in sheets if s.kind != "other")
    assert ("beam_detail", "VC/537/B-3010") in kinds and ("framing_plan", "VC/537/GA-1010") in kinds
    plan = next(s for s in sheets if s.kind == "framing_plan")
    assert beam_counts(idx, plan.bbox)["B1"]["count"] == 2


def test_end_to_end_mock(tmp_path):
    p = tmp_path / "t.dxf"
    make_dxf(p)
    fx = tmp_path / "fx"
    fixtures(fx)
    llm = ClaudeExtractor(job_dir=tmp_path / "job", usage=Usage(), mock=True, mock_dir=fx)
    opt = pipeline.JobOptions(project="TEST", elements=["beams"])
    res = pipeline.run([str(p)], opt, tmp_path / "job", llm=llm)
    assert len(res.members) == 1 and res.members[0].item == "B1"
    assert res.members[0].rows[0].nos_members == 2
    wb = openpyxl.load_workbook(tmp_path / "job" / "BBS.xlsx")
    assert {"Summary", "Beam Steel", "Review Items", "Sheets"} <= set(wb.sheetnames)
    summary = pipeline.summarise(res, opt)
    # top 2-20: (6400+700-80) mm; bottom 3-25: 6400 mm; rings 61 x (2*(250+650)+200-100) mm @0.62
    expect = 2 * 2 * 7.02 * 2.47 + 2 * 3 * 6.4 * 3.85 + 2 * 61 * 1.9 * 0.62
    assert abs(summary["grand_total_mt"] * 1000 - expect) < 1.0
    assert (tmp_path / "job" / "llm" / "F1-S01_beamrow00_00" / "image_1.png").exists()


class PipelineTests(unittest.TestCase):
    """The checks above, for `python -m unittest discover -s tests`."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_sheets_and_counts(self):
        test_sheets_and_counts(self.tmp)

    def test_end_to_end_mock(self):
        test_end_to_end_mock(self.tmp)
