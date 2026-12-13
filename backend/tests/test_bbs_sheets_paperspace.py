"""Phase 2 of the BBS change list: sheets in paper space (SH1, SH3, SH4), stale model-space copies (SH8),
frames before islands (SH6), copied titles (SH5) and copies judged by content (IN3)."""
import tempfile
import unittest
from pathlib import Path

import ezdxf

from app.services.bbs import pipeline
from app.services.bbs.dxf.index import TextItem, load_dxf
from app.services.bbs.dxf.paperspace import paper_sheets
from app.services.bbs.dxf.sheets import classify_sheet
from app.services.bbs.models import SheetInfo


def _model_plan(msp, x0, y0, label, n=120, step=100):
    """A block of drawing at (x0, y0): beam marks and grid lines, n entities or more."""
    for k in range(n // 2):
        msp.add_line((x0 + k * step, y0), (x0 + k * step, y0 + 5000))
        msp.add_text(f"B{k + 1}", height=60).set_placement((x0 + k * step, y0 + 2500))
    msp.add_text(label, height=300).set_placement((x0, y0 - 500))


def _title_block(lay, x, y, title_lines, drg, date="08/12/2025"):
    """Vijaytech style: 'SHEET TITLE:' with the title under it, then the drawing number, revision and date."""
    lay.add_text("SHEET TITLE:", height=2.5).set_placement((x, y))
    for k, t in enumerate(title_lines):
        lay.add_text(t, height=3).set_placement((x + 20, y - 8 - 5 * k))
    lay.add_text("DATE             -    " + date, height=2).set_placement((x, y - 28))
    lay.add_text("DRG.\tNO.       -       " + drg, height=2).set_placement((x, y - 33))
    lay.add_text("REVISION      -          00", height=2).set_placement((x, y - 38))


class PaperSpaceSheetsTest(unittest.TestCase):
    def _doc(self, path):
        doc = ezdxf.new()
        msp = doc.modelspace()
        _model_plan(msp, 0, 0, "PLAN ONE")
        _model_plan(msp, 50000, 0, "PLAN TWO")
        _model_plan(msp, 200000, 200000, "OLD COPY", n=300)          # in no viewport: a stale copy
        lay = doc.layouts.new("SHEETS")
        # two sheets side by side, each viewport (scale 100) with its title column on its right
        for k, (cx, title, drg) in enumerate(((0, ["SEVENTH FLOOR", "FRAMING PLAN-1"], "ST-01A"),
                                              (600, ["SEVENTH FLOOR BOTTOM HORIZONTAL", "EXTRA REINF. PLAN-1"], "ST-03A"))):
            lay.add_viewport(center=(cx + 200, 300), size=(400, 300), view_center_point=(k * 50000 + 3000, 2500), view_height=30000)
            _title_block(lay, cx + 405, 400, title, drg)
        doc.saveas(path)

    def test_titles_kinds_and_off_sheet_copy(self):
        with tempfile.TemporaryDirectory() as d:
            p = str(Path(d) / "a.dxf"); self._doc(p)
            idx = load_dxf(p)
            ps = paper_sheets(idx)
            self.assertEqual([(s.drawing_no, s.revision, s.date) for s in ps], [("ST-01A", "R0", "08.12.2025"), ("ST-03A", "R0", "08.12.2025")])
            self.assertEqual(ps[0].title, "SEVENTH FLOOR FRAMING PLAN-1")
            self.assertEqual([s.kind for s in ps], ["framing_plan", "slab_bottom_extra"])
            self.assertEqual(ps[0].scale, 100.0)
            self.assertLess(ps[0].bbox[0], 0 + 1)                         # the model box behind the viewport
            self.assertGreater(ps[0].bbox[2], 5900)
            sheets = pipeline.file_sheets(idx)
            off = [s for s in sheets if s.off_sheet]
            self.assertEqual(len(off), 1)
            self.assertGreater(off[0].bbox[0], 190000)
            sel, review = pipeline.select_sheets(sheets, pipeline.JobOptions())
            chosen = {s.id for v in sel.values() for s in v}
            self.assertNotIn(off[0].id, chosen)
            self.assertTrue(any("no paper-space sheet" in r.text for r in review))

    def test_model_space_file_has_no_paper_sheets(self):
        with tempfile.TemporaryDirectory() as d:
            p = str(Path(d) / "m.dxf")
            doc = ezdxf.new(); _model_plan(doc.modelspace(), 0, 0, "PLAN"); doc.saveas(p)
            self.assertEqual(paper_sheets(load_dxf(p)), [])


class CopiesAndTitlesTest(unittest.TestCase):
    def _s(self, i, sig):
        return SheetInfo(id=i, bbox=(0, 0, 1, 1), kind="framing_plan", drawing_no="ST-ID-HK-BB-04A", title="TOC +2175 PART-3 SHUTTERING",
                         date="10.04.2026", content_sig=sig, n_entities=100)

    def test_same_number_and_title_different_content_are_both_kept(self):
        sel, review = pipeline.select_sheets([self._s("A", "x1"), self._s("B", "x2")], pipeline.JobOptions())
        self.assertEqual(len([s for v in sel.values() for s in v]), 2)
        sel, review = pipeline.select_sheets([self._s("A", "x1"), self._s("B", "x1")], pipeline.JobOptions())
        self.assertEqual(len([s for v in sel.values() for s in v]), 1)
        self.assertTrue(any("2 copies" in r.text for r in review))

    def test_copied_framing_title_over_beam_elevations(self):
        elev = [TextItem("T", 0, 0, t, 100, 0) for t in ["2-16# Thru.", "2-20#", "1-12#"] * 15 + ["B12 (230X600)", "B13 (230X600)", "THRU"]]
        self.assertEqual(classify_sheet("TOC +2175 PART-3 SHUTTERING", elev), ("beam_detail", "content (title says framing)"))
        plan = [TextItem("T", 0, 0, f"B{k} (230X600)", 100, 0) for k in range(60)] + [TextItem("T", 0, 0, "2-20 Thru.", 100, 0)] * 8
        self.assertEqual(classify_sheet("BEAM LAYOUT", plan)[0], "framing_plan")


class FramesFirstTest(unittest.TestCase):
    def test_framed_sheet_is_not_part_of_the_island_around_it(self):
        """Palace GF roof: the layout plan's island used to swallow the framed beam-details sheet."""
        with tempfile.TemporaryDirectory() as d:
            p = str(Path(d) / "f.dxf")
            doc = ezdxf.new(); msp = doc.modelspace()
            _model_plan(msp, 0, 0, "LAYOUT", n=400, step=19)            # x 0 .. 3800
            # a framed details sheet right next to the plan, close enough to join one island
            x0, y0, w, h = 4100, -1000, 8000, 5600
            msp.add_lwpolyline([(x0, y0), (x0 + w, y0), (x0 + w, y0 + h), (x0, y0 + h)], close=True)
            msp.add_text("DRAWING TITLE", height=60).set_placement((x0 + w - 1500, y0 + 900))
            msp.add_text("BEAM DETAILS", height=60).set_placement((x0 + w - 1400, y0 + 750))
            msp.add_text("DRG. NO.", height=60).set_placement((x0 + w - 1500, y0 + 300))
            msp.add_text("RC-07", height=60).set_placement((x0 + w - 1000, y0 + 300))
            for k in range(150):
                msp.add_text(f"2-16# Thru.", height=60).set_placement((x0 + 200 + (k % 10) * 600, y0 + 1500 + (k // 10) * 250))
            doc.saveas(p)
            from app.services.bbs.dxf.sheets import find_sheets
            ss = find_sheets(load_dxf(p))
            det = [s for s in ss if "DETAIL" in s.title]
            self.assertEqual(len(det), 1)
            others = [s for s in ss if s is not det[0]]
            self.assertTrue(others)
            for s in others:                                            # no other sheet reaches into the frame
                self.assertLess(s.bbox[2], x0 + 0.2 * w)


if __name__ == "__main__":
    unittest.main()


class TwoIssuesTest(unittest.TestCase):
    """IN4: the same drawing in two uploads is used once, the later issue, and both are named."""
    def _s(self, sid, date, rev="R0", no="302P-1", title="BASEMENT-1 FLOOR FRAMING PLAN (PART-1)"):
        return SheetInfo(id=sid, bbox=(0, 0, 1, 1), kind="framing_plan", title=title, drawing_no=no,
                         revision=rev, date=date, content_sig=sid)

    def test_later_issue_used_and_both_named(self):
        sheets = [self._s("F1-P08", "30.12.2024"), self._s("F2-P03", "07.05.2025"), self._s("F2-P04", "07.05.2025"),
                  self._s("F1-P02", "30.12.2024", no="301P-1", title="BASEMENT-2 FLOOR FRAMING PLAN (PART-1)")]
        sel, review = pipeline.select_sheets(sheets, pipeline.JobOptions())
        self.assertEqual(sorted(s.id for s in sel["framing_plan"]), ["F1-P02", "F2-P03", "F2-P04"])
        msg = [r.text for r in review if "uploads" in r.text]
        self.assertEqual(len(msg), 1)
        self.assertIn("F1: R0 30.12.2024", msg[0])
        self.assertIn("Used F2 (latest", msg[0])

    def test_same_revision_and_date_is_flagged(self):
        sheets = [self._s("F1-P01", "07.05.2025"), self._s("F2-P01", "07.05.2025")]
        sel, review = pipeline.select_sheets(sheets, pipeline.JobOptions())
        self.assertEqual([s.id for s in sel["framing_plan"]], ["F2-P01"])
        self.assertTrue(any("cannot tell which is current" in r.text for r in review))


class LevelsTest(unittest.TestCase):
    """IN5: 'Nth floor framing' is the site's '(N-1)th floor roof'; sheets are matched by level."""
    def test_titles_and_site_names(self):
        from app.services.bbs.dxf.levels import describe, framing_level, same_level, site_level, toc
        self.assertEqual(framing_level("SEVENTH FLOOR FRAMING PLAN-1"), 7)
        self.assertEqual(framing_level("PALACE BLOCK GROUND FLOOR ROOF BEAM DETAILS"), 1)   # SG names the roof
        self.assertEqual(framing_level("BASEMENT-2 FLOOR FRAMING PLAN (PART-1)"), -2)
        self.assertEqual(framing_level("TERRACE FLOOR BEAM DETAILS"), "T")
        self.assertIsNone(framing_level("COLUMN SCHEDULE"))
        self.assertEqual(site_level("6th Floor Roof Slab"), 7)
        self.assertEqual(site_level("GF Roof"), 1)
        self.assertEqual(site_level("Haveli LG roof"), 0)
        self.assertIsNone(site_level("7th floor slab"))          # on the 7th, or its framing? ask
        self.assertEqual(toc("TOC +2175 PART-3 SHUTTERING"), 2175)
        self.assertEqual(toc("T.O.C. LVL +3.150"), 3150)
        self.assertTrue(same_level("FIRST FLOOR FRAMING PLAN", "GROUND FLOOR ROOF BEAM DETAILS"))
        self.assertFalse(same_level("TOC +2175 PART-3 SHUTTERING", "TOC -1325 PART-3 SHUTTERING"))
        self.assertIn("6th floor roof", describe("SEVENTH FLOOR BEAM DETAILS"))

    def test_mixed_levels_flagged(self):
        sheets = [SheetInfo(id="F1-P01", bbox=(0, 0, 1, 1), kind="framing_plan", title="SEVENTH FLOOR FRAMING PLAN"),
                  SheetInfo(id="F1-P02", bbox=(0, 0, 1, 1), kind="framing_plan", title="EIGHTH FLOOR FRAMING PLAN")]
        _, review = pipeline.select_sheets(sheets, pipeline.JobOptions())
        self.assertTrue(any("several levels" in r.text for r in review))
        _, review = pipeline.select_sheets(sheets[:1], pipeline.JobOptions())
        self.assertFalse(any("several levels" in r.text for r in review))

    def test_detail_paired_with_plan_of_its_level(self):
        from app.services.bbs.extract.beam_set import pair_sheets
        s = lambda i, k, t: SheetInfo(id=i, bbox=(0, 0, 1, 1), kind=k, title=t)      # noqa: E731
        pairs = pair_sheets([s("D1", "beam_detail", "GROUND FLOOR ROOF BEAM DETAILS"),
                             s("P0", "framing_plan", "GROUND FLOOR FRAMING PLAN"),
                             s("P1", "framing_plan", "FIRST FLOOR FRAMING PLAN")])
        self.assertEqual([(d.id, p.id) for d, p in pairs], [("D1", "P1")])


class MissingReinforcementTest(unittest.TestCase):
    """IN6: a shuttering / framing plan with no reinforcement drawing of its level names what is missing."""
    def test_plan_without_details_of_its_level(self):
        s = lambda i, k, t: SheetInfo(id=i, bbox=(0, 0, 1, 1), kind=k, title=t, level=t[:12])   # noqa: E731
        sel = {"framing_plan": [s("P7", "framing_plan", "SEVENTH FLOOR FRAMING PLAN"),
                                s("P8", "framing_plan", "EIGHTH FLOOR FRAMING PLAN"),
                                s("PX", "framing_plan", "SHUTTERING PLAN")],
               "beam_detail": [s("D8", "beam_detail", "EIGHTH FLOOR BEAM DETAILS")],
               "slab_bottom_extra": [s("S7", "slab_bottom_extra", "SEVENTH FLOOR BOTTOM EXTRA REINF. PLAN")]}
        opt = pipeline.JobOptions(elements=["beams", "slab"])
        items = pipeline._missing_reinforcement(sel, opt, slab_on_plan=set())
        got = sorted((r.ref, r.element) for r in items)
        self.assertEqual(got, [("P7", "beam"), ("P8", "slab")])      # PX names no level: not judged
        items = pipeline._missing_reinforcement(sel, opt, slab_on_plan={"P8"})
        self.assertEqual(sorted((r.ref, r.element) for r in items), [("P7", "beam")])


class SplitPlanTest(unittest.TestCase):
    """SH7: one plan over two sheets whose views overlap is read once, over the union of both views."""
    def _s(self, sid, x0, x1, title, kind="framing_plan"):
        return SheetInfo(id=sid, bbox=(x0, 0, x1, 50000), kind=kind, title=title, content_sig=sid)

    def test_overlapping_parts_merge(self):
        sheets = [self._s("F1-P01", 0, 70000, "EIGHTH FLOOR FRAMING PLAN-1"),
                  self._s("F1-P02", 63000, 130000, "EIGHTH FLOOR FRAMING PLAN-2"),
                  self._s("F1-P03", 0, 70000, "EIGHTH FLOOR TOP EXTRA REINF. PLAN-1", "slab_top_extra"),
                  self._s("F1-P04", 200000, 260000, "EIGHTH FLOOR TOP EXTRA REINF. PLAN-2", "slab_top_extra")]
        sel, review = pipeline.select_sheets(sheets, pipeline.JobOptions())
        fp = sel["framing_plan"]
        self.assertEqual([s.id for s in fp], ["F1-P01+P02"])
        self.assertEqual(fp[0].bbox, (0, 0, 130000, 50000))
        self.assertEqual(fp[0].title, "EIGHTH FLOOR FRAMING PLAN")
        self.assertTrue(any("overlapping up to 7000" in r.text for r in review))
        # parts that do not overlap are two areas of the floor: kept apart
        self.assertEqual(sorted(s.id for s in sel["slab_top_extra"]), ["F1-P03", "F1-P04"])


class BlockPlanTest(unittest.TestCase):
    """SH9: a plan stored as one big block insert is indexed entity by entity; small symbol blocks stay whole."""
    def test_big_block_exploded(self):
        import tempfile, os, ezdxf
        from app.services.bbs.dxf.index import load_dxf
        doc = ezdxf.new()
        big = doc.blocks.new("PLAN")
        for i in range(120):
            big.add_line((i * 100, 0), (i * 100, 5000))                 # layer 0: takes the insert's layer
        big.add_text("B-1(230X600)", dxfattribs={"height": 100}).set_placement((50, 2500))
        sym = doc.blocks.new("ARROW")
        for i in range(3):
            sym.add_line((0, 0), (10, i))
        msp = doc.modelspace()
        msp.add_blockref("PLAN", (1000, 1000), dxfattribs={"layer": "BEAM SS"})
        msp.add_blockref("ARROW", (0, 0))
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "b.dxf")
            doc.saveas(p)
            idx = load_dxf(p)
        self.assertEqual(idx.exploded, 1)
        self.assertEqual(len(idx.ents), 120 + 1 + 1)                      # plan lines + its text + the arrow
        self.assertEqual(sum(1 for la in idx.layers if la == "BEAM SS"), 121)
        self.assertEqual(len(idx.vsegs), 120)
        self.assertEqual([t.text for t in idx.texts], ["B-1(230X600)"])
        self.assertAlmostEqual(min(idx.vsegs[:, 0]), 1000)


class ArchLayersTest(unittest.TestCase):
    """SH10: architectural background is not indexed; cut-outs named after services stay."""
    def test_furniture_dropped_cutouts_kept(self):
        import tempfile, os, ezdxf
        from app.services.bbs.dxf.index import load_dxf
        doc = ezdxf.new()
        msp = doc.modelspace()
        for la in ("SS_FURNITURE", "I-FURN-FREE", "SS_DOOR", "GLASS"):
            msp.add_line((0, 0), (1000, 0), dxfattribs={"layer": la})
        msp.add_text("1200X1500", dxfattribs={"layer": "SS_WINDOW", "height": 100})
        for la in ("BEAM SS", "PLUMBING PIPE CUT OUT_SS", "Plumbing Shaft", "RCC WALL"):
            msp.add_line((0, 0), (1000, 0), dxfattribs={"layer": la})
        furn = doc.blocks.new("SOFA")
        for i in range(150):
            furn.add_line((i, 0), (i, 10))
        msp.add_blockref("SOFA", (0, 0), dxfattribs={"layer": "SS_FURNITURE"})
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "a.dxf")
            doc.saveas(p)
            idx = load_dxf(p)
        self.assertEqual(sorted(idx.layers), ["BEAM SS", "PLUMBING PIPE CUT OUT_SS", "Plumbing Shaft", "RCC WALL"])
        self.assertEqual(idx.texts, [])
        self.assertEqual(idx.ignored["SS_FURNITURE"], 2)                   # the line and the whole sofa insert
        self.assertEqual(idx.exploded, 0)


class ArrowClampTest(unittest.TestCase):
    """SH11: a symbol block inserted at a huge scale is drawn at a few text heights, about its insertion point."""
    def test_big_arrow_clamped(self):
        import tempfile, os, ezdxf
        from ezdxf import bbox as ezbbox
        from app.services.bbs.dxf.index import load_dxf
        from app.services.bbs.dxf.render import _clamp_symbols, render_region
        doc = ezdxf.new()
        arrow = doc.blocks.new("ARW")
        arrow.add_solid([(0, 0), (-1, 0.3), (-1, -0.3)])
        msp = doc.modelspace()
        msp.add_blockref("ARW", (5000, 5000), dxfattribs={"xscale": 4000, "yscale": 4000})
        msp.add_blockref("ARW", (2000, 2000), dxfattribs={"xscale": 150, "yscale": 150})
        msp.add_text("2-16# THRU", dxfattribs={"height": 100}).set_placement((1000, 1000))
        msp.add_line((0, 0), (10000, 10000))
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "r.dxf")
            doc.saveas(p)
            idx = load_dxf(p)
        region = (0, 0, 10000, 10000)
        ents = _clamp_symbols(idx, idx.ents_in(*region, max_rel_size=1e9), region)
        sizes = sorted(round(max(ezbbox.extents([e]).size.x, ezbbox.extents([e]).size.y)) for e in ents if e.dxftype() == "INSERT")
        self.assertEqual(sizes, [150, 300])                                  # the small one untouched, the big one at 3 x 100
        big = [e for e in ents if e.dxftype() == "INSERT" and e.dxf.insert.x == 5000]
        self.assertEqual(len(big), 1)
        self.assertEqual([e.dxf.xscale for e in idx.ents if e.dxftype() == "INSERT" and e.dxf.insert.x == 5000], [4000])
        self.assertTrue(render_region(idx, region, long_edge_px=400).startswith(b"\x89PNG"))


class ViewportBoxTest(unittest.TestCase):
    """SH2: the model box behind a viewport includes the target, the twist and a clip boundary (flagged)."""
    def test_plain_twisted_and_clipped(self):
        import ezdxf
        from app.services.bbs.dxf.paperspace import model_box
        doc = ezdxf.new()
        ps = doc.layout("Layout1")
        plain = ps.add_viewport(center=(200, 150), size=(400, 300), view_center_point=(10000, 5000), view_height=30000)
        box, note = model_box(plain, doc)
        self.assertEqual([round(v) for v in box], [-10000, -10000, 30000, 20000])
        self.assertEqual(note, "")
        tw = ps.add_viewport(center=(200, 150), size=(400, 300), view_center_point=(10000, 5000), view_height=30000)
        tw.dxf.view_twist_angle = 90
        box, note = model_box(tw, doc)
        self.assertEqual([round(v) for v in box], [-5000, -15000, 25000, 25000])     # 40000 wide view stood on end
        self.assertIn("twisted 90", note)
        cl = ps.add_viewport(center=(200, 150), size=(400, 300), view_center_point=(10000, 5000), view_height=30000)
        poly = ps.add_lwpolyline([(0, 0), (200, 0), (200, 150), (100, 300), (0, 300)], close=True)
        cl.dxf.clipping_boundary_handle = poly.dxf.handle
        box, note = model_box(cl, doc)
        self.assertEqual([round(v) for v in box], [-10000, -10000, 10000, 20000])      # left half only
        self.assertIn("clipped", note)


class AttdefTextTest(unittest.TestCase):
    """NT9: orphan ATTDEFs in model space are text; the tag stands in for an empty value."""
    def test_tags_indexed(self):
        import tempfile, os, ezdxf
        from app.services.bbs.dxf.index import load_dxf
        doc = ezdxf.new()
        msp = doc.modelspace()
        msp.add_attdef("S5", (1000, 2000), text="", dxfattribs={"layer": "Slab Text", "height": 150})
        msp.add_attdef("150", (1000, 1700), text="", dxfattribs={"layer": "Slab Text", "height": 150})
        msp.add_attdef("TAG", (0, 0), text="S7", dxfattribs={"layer": "Slab Text", "height": 150})
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "a.dxf")
            doc.saveas(p)
            idx = load_dxf(p)
        self.assertEqual(sorted((t.text, t.source) for t in idx.texts), [("150", "ATTDEF"), ("S5", "ATTDEF"), ("S7", "ATTDEF")])
        self.assertEqual([round(t.y) for t in idx.texts if t.text == "S5"], [2000])
