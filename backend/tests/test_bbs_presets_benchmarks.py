"""Phase 1 of the BBS change list: per-element preset fields, site BBS layouts, per-mark benchmarks."""
import json
import tempfile
import unittest
from pathlib import Path

import openpyxl
from shapely.geometry import box

from app.services.bbs import is_code
from app.services.bbs.bench_all import main as bench_main
from app.services.bbs.benchmark import load_mark_ref, score_marks, workbook_marks, workbook_tonnes
from app.services.bbs.compute.beams import _leg
from app.services.bbs.compute.raft import raft_members
from app.services.bbs.compute.shapes import cut_length
from app.services.bbs.conventions import PRESETS, get_conventions
from app.services.bbs.excel import write_xlsx
from app.services.bbs.models import BBSMember, BBSResult, BBSRow
from app.services.bbs.site_bbs import audit, benchmark_json, mark_key, marks, read_workbook


class PresetTest(unittest.TestCase):
    def test_new_presets_hold_the_table_values(self):
        bits, rad, c3 = PRESETS["bits_site"], PRESETS["radisson_site"], PRESETS["gbpl_c3_site"]
        self.assertEqual((bits.raft_lap_d, bits.foundation_cover_mm, bits.unit_weight(25)), (40, 50, 3.86))
        self.assertEqual(PRESETS["bits_designed"].foundation_cover_mm, 75)
        self.assertEqual((rad.beam_lap_d, rad.unit_weight(32), rad.slab_binder_dia), (54, 6.31, 8))
        self.assertEqual((c3.slab_cover_mm, c3.slab_cover_top_mm, c3.column_lap_max_dia), (20, 15, 16))
        # presets in use before keep their values
        self.assertEqual(PRESETS["gbpl_site"].raft_edge_leg_mm, 415)
        self.assertEqual(PRESETS["gbpl_site"].bend_d("raft"), 2)

    def test_bend_deduction_per_element(self):
        bits = get_conventions("bits_site")
        self.assertEqual((bits.bend_d("raft"), bits.bend_d("column"), bits.bend_d("beam"), bits.bend_d()), (1, 2, 2, 2))
        cut, basis = cut_length("l_bar", 16, 1000, 300, None, bits, element="raft")
        self.assertEqual(cut, 1300 - 16)
        self.assertIn("1d", basis)
        self.assertEqual(cut_length("l_bar", 16, 1000, 300, None, bits)[0], 1300 - 32)

    def test_beam_end_leg_half_depth_plus(self):
        self.assertEqual(_leg(get_conventions("radisson_site"), 600, 16), 350)
        self.assertEqual(_leg(get_conventions("radisson_site"), 800, 16), 450)
        self.assertEqual(_leg(get_conventions("gbpl_site"), 600, 16), 300)

    def test_raft_edge_legs_split_by_face(self):
        mesh = {("raft", "x"): (16, 200, "both")}
        mems, _ = raft_members(box(0, 0, 8000, 1000), [], mesh, get_conventions("bits_site"), 1200)
        rows = {r.desc.split()[1]: r for r in mems[0].rows}
        self.assertEqual(rows["Bottom"].cut_m, round((8000 - 100 + 600) / 1000, 3))         # 300 each end
        self.assertEqual(rows["Top"].cut_m, round((8000 - 100 + 2 * 1100) / 1000, 3))       # D - 2c each end
        self.assertIn("300 mm bottom / 1100 mm top", mems[0].remark)
        mems, _ = raft_members(box(0, 0, 8000, 1000), [], mesh, get_conventions("gbpl_site"), 1200)
        self.assertEqual(len(mems[0].rows), 1)                    # same leg on both faces: one shared row
        self.assertEqual(mems[0].rows[0].nos_members, 2)

    def test_ld_rounding(self):
        self.assertEqual(is_code.ld_d(25, 500)[0], 49)            # 48.5 up
        self.assertEqual(is_code.ld_d(25, 500, "nearest")[0], 49)
        self.assertEqual(is_code.ld_d(30, 550, "nearest")[0], 50)  # 49.8
        self.assertEqual(is_code.ld_d(35, 500, "nearest")[0], 40)  # 0.87*500/(4*1.7*1.6) = 39.98
        self.assertEqual(is_code.ld_d(20, 415, "up")[0], 48)       # 47.01: up 48, nearest 47
        self.assertEqual(is_code.ld_d(20, 415, "nearest")[0], 47)


class SiteLayoutTest(unittest.TestCase):
    def _wb(self, path):
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Beams Part-1"
        ws.append(["RADISSON COLLECTION"])
        ws.append(["S.No.", "MEMBER", "BAR DESCRIPTION", "NO. OF MEMBERS", "NO. OF BARS", "DIA (mm)", "CUT LENGTH (m)"])
        ws.append([1, "B-12 (230x600)", "Bottom thru", 2, 3, 20, 6.45])
        ws.append([2, None, "Rings", 2, 40, 8, 1.6])
        ws.append([3, "PB5", "Top thru", 4, 2, 16, 5.2])
        ws2 = wb.create_sheet("Slab")
        ws2.append(["MARK", "DESCRIPTION", "NOS", "DIA", "CUT"])          # header over two rows
        ws2.append([None, None, None, None, "LENGTH"])
        ws2.append(["S5", "main straight", 31, 8, 4210])
        wb.save(path)

    def test_header_words_metres_and_two_row_header(self):
        with tempfile.TemporaryDirectory() as d:
            p = str(Path(d) / "rad.xlsx"); self._wb(p)
            sheets = read_workbook(p)
            rows = sheets["Beams Part-1"]["rows"]
            self.assertEqual(len(rows), 3)
            self.assertEqual(sheets["Beams Part-1"]["length_scale"], 1000)
            self.assertEqual((rows[0]["member"], rows[0]["tot"], rows[0]["bars"], rows[0]["cl"]), ("B-12 (230x600)", 2, 3, 6450))
            self.assertAlmostEqual(rows[0]["kg"], 2 * 3 * 6.45 * 2.47, places=3)
            self.assertEqual(rows[1]["member"], "B-12 (230x600)")       # the member carries down
            slab = sheets["Slab"]["rows"]
            self.assertEqual((slab[0]["bars"], slab[0]["cl"]), (31, 4210))   # NOS is the bar count here
            bj = benchmark_json(sheets)
            self.assertEqual(bj["marks"]["Beams Part-1"]["B12"]["nos"], 2)
            self.assertAlmostEqual(bj["marks"]["Beams Part-1"]["PB5"]["kg"], round(4 * 2 * 5.2 * 1.58, 1))

    def test_radisson_layout_blocks_own_weights_and_total_range(self):
        """Radisson site sheets: member name on its own row, one block per member, the sheet's own unit
        weights and per-dia totals in the footer, and a footer SUM that can stop short."""
        with tempfile.TemporaryDirectory() as d:
            p = str(Path(d) / "rad.xlsx")
            wb = openpyxl.Workbook(); ws = wb.active; ws.title = "PART-1 BEAM"
            ws.append(["Global Buildestate Projects Pvt Ltd"])
            ws.append(["BAR BENDING SCEHEDULE - PART-1 ROOF"])
            ws.append(["S. No.", "Dia. of Bar", " Bar size", "Spacing", "Nos of Bars", "Cutting Length", None, None,
                       "Cutting \nLength (mm)", "Total \nLength (m)", "DIAMETER"])
            ws.append([None] * 5 + ["A", "B", "C", None, None, "8mm", "16mm", "25mm"])
            ws.append(["HORIZONTAL BEAMS"])
            for _ in range(2):                                             # two B3 beams: two blocks
                ws.append(["B3 (230X600)"])
                ws.append([" Bottom ms", 16, 8039, None, 2, 350, 8039, 350, 8659])
                ws.append(["Ring(180X550) ", 8, None, 100, 25, 180, 550, 180, 1524])
            ws.append(["B25 (230X600)"])
            ws.append([" Bottom ms", 16, 636, None, 2, None, 636, None, 636])
            ws.append(["BOTTOM EXTRA", 16, 4976, None, 12, None, 4976, None, 4976])
            ws.append(["Ring(180X550) ", 8, None, 100, 25, 180, 550, 180, 1524])
            ws.append(["Raft reinforcement Total Length is=", None, None, None, None, None, None, None, None, None,
                       "=SUM(K12:K14)", "=SUM(L12:L14)", "=SUM(M12:M14)"])
            ws.append(["Standard Unit Weight is"] + [None] * 9 + [0.395, 1.58, 3.85])
            ws.append(["Total Weight in Kgs="] + [None] * 9 + ["=ROUND((K16*K17),3)", "=ROUND((L16*L17),3)", "=ROUND((M16*M17),3)"])
            wb.save(p)
            sh = read_workbook(p)["PART-1 BEAM"]
            self.assertEqual(sh["columns"]["label"], 0)
            self.assertEqual(sh["columns"]["cl"], 8)                       # "Cutting Length (mm)", not the A-E group
            self.assertEqual(sh["unit_weights"][16], 1.58)                 # the sheet's own unit weights
            b3 = marks(sh)["B3"]
            self.assertEqual(b3["nos"], 2)
            self.assertAlmostEqual(b3["kg"], round(2 * (2 * 8.659 * 1.58 + 25 * 1.524 * 0.395), 1))
            checks = {f["check"]: f for f in audit({"PART-1 BEAM": sh})}
            self.assertIn("B25", checks["short main"]["text"])
            self.assertIn("rows 12-14 only", checks["total range"]["text"])

    def test_mark_key(self):
        self.assertEqual(mark_key("B-12AA(900XAS/SECTION)"), "B12AA")
        self.assertEqual(mark_key("S.B-3"), "SB3")
        self.assertEqual(mark_key(None), "")
        self.assertEqual(mark_key("Slab No (S5)"), "S5")
        self.assertEqual(mark_key("F-2 AT C-1"), "F2")
        self.assertEqual(mark_key("HORIZONTAL BEAMS"), "")
        self.assertEqual(mark_key("B33 (230X600)(600X800)"), "B33")


class BenchmarkTest(unittest.TestCase):
    def _bbs(self, path, preset="radisson_site"):
        conv = get_conventions(preset)
        res = BBSResult(project="T", members=[
            BBSMember(element="beam", item="B12", rows=[BBSRow(desc="Bottom", nos_members=2, nbar=3, dia=20, cut_m=6.45),
                                                        BBSRow(desc="Rings", nos_members=2, nbar=40, dia=8, cut_m=1.6)]),
            BBSMember(element="beam", item="PB5", rows=[BBSRow(desc="Top", nos_members=2, nbar=2, dia=32, cut_m=5.2)])])
        write_xlsx(res, conv, path)

    def test_unit_weights_come_from_the_workbook(self):
        with tempfile.TemporaryDirectory() as d:
            p = str(Path(d) / "bbs.xlsx"); self._bbs(p)
            t = workbook_tonnes(p)["Beam Steel"]
            self.assertAlmostEqual(t[32], 2 * 2 * 5.2 * 6.31 / 1000, places=6)     # radisson 6.31, not 6.32

    def test_per_mark_scores_show_offsetting_errors(self):
        with tempfile.TemporaryDirectory() as d:
            p = str(Path(d) / "bbs.xlsx"); self._bbs(p)
            run = workbook_marks(p)
            self.assertEqual(run["B12"]["nos"], 2)
            b12 = 2 * 3 * 6.45 * 2.47 + 2 * 40 * 1.6 * 0.395
            ref = load_mark_ref({"beams": {"roof": {"B12": {"nos": 2, "kg_each": round(b12 / 2, 1)},
                                                    "PB5": {"nos": 4, "kg_each": 2 * 5.2 * 6.31},
                                                    "B7A": {"nos": 1, "kg_each": 100}}}}, "roof")
            text, summ = score_marks(run, ref)
            self.assertEqual(summ["within"], 1)
            self.assertEqual(summ["outside"], 1)            # PB5 counted 2 against 4
            self.assertEqual(summ["missing"], ["B7A"])
            self.assertIn("count differs", text)
            # a mark whose reference is known to be wrong is listed with the reason, not scored
            text, summ = score_marks(run, ref, waivers={"PB5": "plan shows 2"})
            self.assertEqual((summ["within"], summ["outside"]), (1, 0))
            self.assertEqual(summ["waived"]["PB5"]["reason"], "plan shows 2")
            self.assertIn("waived: plan shows 2", text)
            # a mark the reference lacks altogether can be waived too: its run kg leaves the adjusted total
            text, summ = score_marks(run, ref, waivers={"B7A": "not drawn"})
            self.assertEqual(summ["missing"], [])
            self.assertEqual(summ["waived"]["B7A"]["run_kg"], 0.0)
            self.assertIn("not in the run; waived: not drawn", text)

    def test_bench_all_scores_records_and_skips(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "bbs.xlsx"; self._bbs(str(p))
            t = workbook_tonnes(str(p))["Beam Steel"]
            (Path(d) / "site.json").write_text(json.dumps({"elements": {"Beam": {str(k): v for k, v in t.items()}},
                                                           "map": {"Beam Steel": "Beam"}}))
            (Path(d) / "m.json").write_text(json.dumps({"benchmarks": [
                {"name": "ok", "kind": "workbook", "workbook": "bbs.xlsx", "site": "site.json"},
                {"name": "no drawings", "kind": "code_run", "floors": ["missing.dwg"], "site": "site.json"}]}))
            rec = Path(d) / "scores.jsonl"
            code = bench_main([str(Path(d) / "m.json"), "--record", str(rec)])
            lines = [json.loads(x) for x in rec.read_text().splitlines()]
            self.assertEqual([x["status"] for x in lines], ["pass", "skipped"])
            self.assertEqual(code, 1)                       # a skipped benchmark is not a pass
            self.assertEqual(lines[0]["elements"]["Beam"]["pct"], 0.0)


if __name__ == "__main__":
    unittest.main()
