"""Code-first beam elevation reader (BM1-BM3), plan counts with the elevation's length (PC2) and the
shared callout tokenizer (NT). Drawings are synthetic, in the SG Structures style: label under the
elevation, stirrup dimension chain above the label, horizontal scale 1:1, vertical exaggerated."""
import tempfile
import unittest
from pathlib import Path

import ezdxf

from app.services.bbs.compute.beams import beam_members
from app.services.bbs.conventions import PRESETS
from app.services.bbs.dxf.index import load_dxf
from app.services.bbs.dxf.notation import bar_runs, stirrup
from app.services.bbs.dxf.plan_counts import beam_counts
from app.services.bbs.extract.beam_elevations import read_elevations, roles_of
from app.services.bbs.extract.beam_set import beam_set
from app.services.bbs.models import SheetInfo

H = 300          # text height


def _layers(doc):
    for name in ("BEAM NO", "Ring", "Beam cover", "Steel", "top extra", "bottom extra", "ARROW", "COLUMN", "TEXT", "BEAM"):
        doc.layers.add(name)


def _text(msp, s, x, y, layer="TEXT", rot=0):
    msp.add_text(s, height=H, dxfattribs={"layer": layer, "rotation": rot}).set_placement((x, y))


def _poly(msp, pts, layer):
    msp.add_lwpolyline(pts, dxfattribs={"layer": layer})


def _dim(msp, x0, x1, y, text):
    msp.add_linear_dim(base=(x0, y), p1=(x0, y + 100), p2=(x1, y + 100), text=text,
                       dxfattribs={"layer": "Ring"}).render()


def _callout(msp, s, x, y, tip):
    _text(msp, s, x, y)
    _poly(msp, [(x, y - 50), tip], "ARROW")


def _elevation(msp, ox, oy, mark="B21", L=4540):
    """One beam on two columns: label at oy, stirrups at oy+715, outline oy+1000..oy+2200 (D drawn 1200)."""
    _text(msp, f"{mark}(230X600)", ox + 500, oy, "BEAM NO")
    _dim(msp, ox, ox + L, oy + 715, "[2-L] 8#As per Sch.")
    _poly(msp, [(ox, oy + 1000), (ox + L, oy + 1000), (ox + L, oy + 2200), (ox, oy + 2200), (ox, oy + 1000)], "Beam cover")
    for x in (0, 230, L - 230, L):                                   # column faces above the beam
        msp.add_line((ox + x, oy + 2200), (ox + x, oy + 2800), dxfattribs={"layer": "COLUMN"})
    _poly(msp, [(ox + 25, oy + 1800), (ox + 25, oy + 2125), (ox + L - 25, oy + 2125), (ox + L - 25, oy + 1800)], "Steel")
    _poly(msp, [(ox + 25, oy + 1400), (ox + 25, oy + 1075), (ox + L - 25, oy + 1075), (ox + L - 25, oy + 1400)], "Steel")
    _poly(msp, [(ox + 35, oy + 1800), (ox + 35, oy + 2050), (ox + 1200, oy + 2050)], "top extra")
    _callout(msp, "2-16# Thru.", ox + 2000, oy + 2500, (ox + 2000, oy + 2125))
    _callout(msp, "2-12#", ox + 500, oy + 2500, (ox + 500, oy + 2050))
    _callout(msp, "2-16# Thru.", ox + 2000, oy + 800, (ox + 2000, oy + 1075))


class BeamReaderTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def _load(self, build):
        doc = ezdxf.new()
        _layers(doc)
        build(doc.modelspace())
        path = str(Path(self.tmp.name) / "t.dxf")
        doc.saveas(path)
        return load_dxf(path)

    def test_roles_default_and_override(self):
        r = roles_of(["Steel", "top extra", "ARROW", "Beam cover", "COLUMN", "crose beam", "MY BARS"])
        self.assertEqual(r["bar"], {"Steel"})
        self.assertEqual(r["cross_beam"], {"crose beam"})
        r = roles_of(["Steel", "MY BARS"], {"bar": r"^MY BARS$"})
        self.assertEqual(r["bar"], {"MY BARS"})
        # a plain 'BEAM' layer is the outline only when no outline layer of its own is there
        self.assertEqual(roles_of(["BEAM", "Beam cover"])["beam_edge"], {"Beam cover"})
        self.assertEqual(roles_of(["BEAM", "Main Reinf.", "EXT.STEEL"])["beam_edge"], {"BEAM"})
        self.assertEqual(roles_of(["Main Reinf.", "EXT.STEEL", "Basement Column", "Cross-Beam"])["extra"], {"EXT.STEEL"})

    def test_one_beam(self):
        idx = self._load(lambda m: _elevation(m, 0, 0))
        beams, rep = read_elevations(idx, (-1000, -1000, 6000, 4000))
        self.assertEqual(rep["roles"]["bar"], ["Steel"])
        self.assertEqual(len(beams), 1)
        b = beams[0]
        self.assertEqual(b.mark, "B21")
        self.assertAlmostEqual(b.total_mm, 4540, delta=1)
        line = b.line
        self.assertEqual(len(line.spans), 1)
        self.assertAlmostEqual(line.spans[0].x_end - line.spans[0].x_start, 4080, delta=1)
        self.assertEqual((line.spans[0].stirrup_zones[0].legs, line.spans[0].stirrup_zones[0].dia), (2, 8))
        bars = sorted((x.position, x.count, x.dia, round(x.x_end - x.x_start), x.left_end, x.right_end) for x in line.bars)
        self.assertEqual(bars, [("bottom", 2, 16, 4490, "bent", "bent"),
                                ("top", 2, 12, 1165, "bent", "straight"),
                                ("top", 2, 16, 4490, "bent", "bent")])
        conv = PRESETS["radisson_site"]
        mems, _ = beam_members([line], [], {"B21": 2}, conv)
        top = next(r for r in mems[0].rows if r.desc.startswith("Top Main") and r.dia == 16)
        self.assertAlmostEqual(top.cut_m, (4490 + 2 * 350 - 2 * 2 * 16) / 1000, places=2)   # legs D/2+50, 2d per bend
        rings = [r for r in mems[0].rows if r.desc.startswith("Ring")]
        self.assertTrue(rings and all(r.source == "assumption" for r in rings))
        # 2D = 1200 at 100 c/c from each support face, 200 c/c between: 12 + 1 + 9 + 12
        self.assertEqual(sum(r.nbar for r in rings), 34)

    def test_span_by_span_labels_join_into_one_beam(self):
        """BM2, span-by-span style: P.B-1A / P.B-1B each label one span with its own leg-less stirrup
        dimension ('#8@200C/C'), broken at the middle column; the main bar runs the whole beam and its
        'Cont.' callout is written at both spans. One beam PB1 of two spans, one through bar per face."""
        def build(m):
            spans = [(0, 4000), (4300, 8300)]                       # column 4000..4300 between them
            for (a, b), k in zip(spans, "AB"):
                _text(m, f"P.B-1{k}(230X450)", a + 500, 0, "BEAM NO")
                _dim(m, a, b, 715, "#8@200C/C")
                _callout(m, "2-12# Cont.", a + 1500, 2500, (a + 1500, 2125))
                _callout(m, "2-12# Cont.", a + 1500, 800, (a + 1500, 1075))
            for x0, x1 in ((-300, 0), (4000, 4300), (8300, 8600)):
                _poly(m, [(x0, 2200), (x0, 2800), (x1, 2800), (x1, 2200)], "COLUMN")
            _poly(m, [(-300, 1000), (8600, 1000), (8600, 2200), (-300, 2200), (-300, 1000)], "Beam cover")
            _poly(m, [(-275, 1800), (-275, 2125), (8575, 2125), (8575, 1800)], "Steel")
            _poly(m, [(-275, 1400), (-275, 1075), (8575, 1075), (8575, 1400)], "Steel")
        idx = self._load(build)
        beams, _ = read_elevations(idx, (-2000, -1000, 11000, 4000))
        read = [b for b in beams if b.line]
        self.assertEqual([b.mark for b in read], ["PB1"])
        line = read[0].line
        self.assertEqual([sp.mark for sp in line.spans], ["PB1A", "PB1B"])
        self.assertEqual(sorted((x.position, x.count, x.dia) for x in line.bars), [("bottom", 2, 12), ("top", 2, 12)])
        # the bars are drawn on into the end columns past the stirrup dimensions (0..8300): taken as drawn
        self.assertTrue(all(round(x.x_end - x.x_start) == 8850 for x in line.bars))
        self.assertTrue(any("2 legs taken" in n for n in read[0].notes))
        self.assertTrue(any("repeated at each span" in n for n in read[0].notes))

    def test_zones_of_one_span_and_unbracketed_label(self):
        """A span dimensioned in stirrup zones ('#10@100C/C' 1200 at each end, '#10@150C/C' between) with no
        support at the joints is one span with three zones; the label carries its size without brackets."""
        def build(m):
            _text(m, "B-5A 230X450", 500, 0, "BEAM NO")
            for a, b, t in ((0, 1200, "#10@100C/C"), (1200, 4800, "#10@150C/C"), (4800, 6000, "#10@100C/C")):
                _dim(m, a, b, 715, t)
            for x0, x1 in ((-300, 0), (6000, 6300)):
                _poly(m, [(x0, 2200), (x0, 2800), (x1, 2800), (x1, 2200)], "COLUMN")
            _poly(m, [(-300, 1000), (6300, 1000), (6300, 2200), (-300, 2200), (-300, 1000)], "Beam cover")
            _poly(m, [(-275, 1800), (-275, 2125), (6275, 2125), (6275, 1800)], "Steel")
            _poly(m, [(-275, 1400), (-275, 1075), (6275, 1075), (6275, 1400)], "Steel")
            _callout(m, "2-16# Cont.", 3000, 2500, (3000, 2125))
            _callout(m, "2-16# Cont.", 3000, 800, (3000, 1075))
        idx = self._load(build)
        beams, _ = read_elevations(idx, (-2000, -1000, 9000, 4000))
        line = beams[0].line
        self.assertEqual(beams[0].mark, "B5A")
        self.assertEqual(len(line.spans), 1)
        self.assertEqual([(z.spacing_mm, z.length_mm) for z in line.spans[0].stirrup_zones], [(100, 1200), (150, 3600), (100, 1200)])

    def test_claude_rows_take_the_elevation_above_tight_labels(self):
        """Rows packed tight (the next row's elevation just under this row's labels): the Claude reader's row
        band follows the stirrup dimensions, which sit between a label row and its own elevation."""
        from app.services.bbs.extract.beams import find_rows
        def build(m):
            _elevation(m, 0, 0, "B21")
            _elevation(m, 0, -3000, "B22")
            for x in (1000, 2500, 3500, 4200):                  # B22's top callouts, just under B21's labels
                _text(m, "2-12# Cont.", x, -500)
        idx = self._load(build)
        sheet = SheetInfo(id="S1", kind="beam_detail", title="", bbox=(-1000, -4000, 6000, 3500), text_height=H)
        bands = find_rows(idx, sheet)
        self.assertEqual(len(bands), 2)
        (b0, lab0), (b1, lab1) = bands
        self.assertGreaterEqual(b0[3], 2200)          # B21's elevation (up to y=2200) is inside its band
        self.assertLessEqual(b0[1], 0)
        self.assertGreaterEqual(b1[3], -3000 + 2200 - 1)

    def test_stirrup_without_legs_takes_two(self):
        from app.services.bbs.models import BeamLineExtract, BeamSpan, StirrupZone
        ln = BeamLineExtract(marks=["B1"], label_x=0, label_y=0, deleted=False, confidence="high", issues=[], bars=[],
                             spans=[BeamSpan(mark="B1", width_mm=230, depth_mm=450, x_start=0, x_end=4000,
                                             stirrup_zones=[StirrupZone(code=None, dia=8, legs=None, spacing_mm=200, length_mm=None)])])
        mems, rv = beam_members([ln], [], {"B1": 1}, PRESETS["radisson_site"])
        self.assertTrue(any(r.desc.startswith("Ring") and r.nbar > 0 for r in mems[0].rows))
        self.assertTrue(any("2 legs taken" in r.text for r in rv))

    def test_bar_size_that_does_not_exist_is_not_taken_off(self):
        from app.services.bbs.models import BeamBar, BeamLineExtract, BeamSpan, StirrupZone
        bar = lambda d: BeamBar(position="top", count=3, dia=d, x_start=0, x_end=4000, left_end="straight", right_end="straight",  # noqa: E731
                                left_leg_mm=None, right_leg_mm=None, callout=f"3-{d}# Cont.")
        ln = BeamLineExtract(marks=["B1"], label_x=0, label_y=0, deleted=False, confidence="high", issues=[], bars=[bar(21), bar(12)],
                             spans=[BeamSpan(mark="B1", width_mm=230, depth_mm=450, x_start=0, x_end=4000,
                                             stirrup_zones=[StirrupZone(code=None, dia=8, legs=2, spacing_mm=200, length_mm=None)])])
        mems, rv = beam_members([ln], [], {"B1": 1}, PRESETS["radisson_site"])
        self.assertEqual({r.dia for r in mems[0].rows if "Main" in r.desc}, {12})
        self.assertTrue(any("21 mm, not a bar diameter" in r.text for r in rv))

    def test_two_sections_share_the_drawn_bar(self):
        def build(m):
            _text(m, "B6(600X825)", 2000, 0, "BEAM NO")
            _text(m, "B6(600X600)", 12000, 60, "BEAM NO")
            _dim(m, 0, 10000, 715, "[8-L] 10#As per Sch.")
            _dim(m, 10000, 18000, 715, "[4-L] 10#As per Sch.")
            _poly(m, [(0, 1000), (18000, 1000), (18000, 2400), (0, 2400), (0, 1000)], "Beam cover")
            for x in (0, 600, 9700, 10300, 17400, 18000):
                m.add_line((x, 2400), (x, 3000), dxfattribs={"layer": "COLUMN"})
            _poly(m, [(25, 2000), (25, 2325), (17975, 2325), (17975, 2000)], "Steel")
            _poly(m, [(25, 1400), (25, 1075), (17975, 1075), (17975, 1400)], "Steel")
            _callout(m, "8-25 Thru.", 4000, 2700, (4000, 2325))
            _callout(m, "4-25 Thru.", 14000, 2700, (14000, 2325))
            _callout(m, "4-20 Thru.", 9000, 800, (9000, 1075))
        idx = self._load(build)
        beams, _ = read_elevations(idx, (-1000, -1000, 20000, 4000))
        self.assertEqual(len(beams), 1)
        line = beams[0].line
        self.assertEqual([(s.width_mm, s.depth_mm) for s in line.spans][0], (600, 825))
        self.assertEqual(line.spans[-1].depth_mm, 600)
        top = sorted((x.count, x.dia, round(x.x_end - x.x_start)) for x in line.bars if x.position == "top")
        # 4 bars run the whole beam; the left section's callout adds 4 more over its own section only
        self.assertEqual(top, [(4, 25, 9975), (4, 25, 17950)])
        self.assertTrue(any("shares the drawn through bar" in n for n in beams[0].notes))

    def test_second_elevation_and_plan_counts(self):
        def build(m):
            _elevation(m, 0, 0, "B21", 8000)
            _elevation(m, 0, 6000, "B21", 8000)                 # same mark drawn again
            # framing plan far away: B21 labelled at both ends of one 8 m beam, then once on a second beam
            for x0, x1 in ((100000, 108000), (108000, 116000)):
                m.add_line((x0, 50000), (x1, 50000), dxfattribs={"layer": "BEAM"})
            _text(m, "B21(230x600)", 100200, 50100, "BEAM NO")
            _text(m, "B21(230x600)", 106500, 50100, "BEAM NO")
            _text(m, "B21(230x600) MIRROR", 108200, 50100, "BEAM NO")
        idx = self._load(build)
        det = SheetInfo(id="S1", bbox=(-1000, -1000, 10000, 10000), kind="beam_detail", title="TOC +2175 DETAILS")
        plan = SheetInfo(id="S2", bbox=(90000, 40000, 130000, 60000), kind="framing_plan", title="TOC +2175 PLAN")
        mems, review, info = beam_set(idx, PRESETS["radisson_site"], det, plan)
        self.assertEqual(len(mems), 1)
        dup = [r.text for r in review if "two different elevations" in r.text]
        self.assertEqual(len(dup), 1)                           # BM6: both weights listed
        self.assertRegex(dup[0], r"B21: .* kg \(used\) and .* kg per member")
        self.assertEqual(info["counts"]["B21"], 2)
        # without the elevation's length the continuous line joins all three labels
        self.assertEqual(beam_counts(idx, plan.bbox)["B21"]["count"], 1)
        self.assertEqual(beam_counts(idx, plan.bbox, lengths={"B21": 20000})["B21"]["count"], 1)


def _frame(msp, x0, title, drg, w=90000, h=60000):
    msp.add_lwpolyline([(x0, 0), (x0 + w, 0), (x0 + w, h), (x0, h)], close=True)
    tx = x0 + w - 9000
    for txt, y in (("DRAWING TITLE:", 9000), (title, 8000), ("DRG. NO.", 6000), ("DATE", 4000)):
        msp.add_text(txt, height=250).set_placement((tx, y))
    msp.add_text(drg, height=250).set_placement((tx + 1500, 6000))
    msp.add_text("03.03.2026", height=250).set_placement((tx + 1500, 4000))


class _NoClaude:
    from app.services.bbs.llm.client import Usage
    usage = Usage()

    def __getattr__(self, k):
        raise AssertionError(f"Claude was called ({k}) for a sheet the code reader reads")


class WebJobTest(unittest.TestCase):
    def test_code_read_sheet_needs_no_claude(self):
        from app.services.bbs import pipeline
        with tempfile.TemporaryDirectory() as d:
            doc = ezdxf.new()
            _layers(doc)
            msp = doc.modelspace()
            _frame(msp, 0, "TOC +2175 BEAM DETAILS", "SG/01")
            for k in range(4):
                _elevation(msp, 5000 + 12000 * k, 20000, f"B{k + 1}", 8000)
            for k in range(20):            # enough callout text for the sheet to read as beam details
                _text(msp, f"{k % 4 + 2}-16#", 5000 + 3000 * k, 40000)
            _frame(msp, 100000, "TOC +2175 FRAMING PLAN", "SG/02")
            for k in range(4):
                y = 10000 + 8000 * k
                msp.add_line((110000, y), (118000, y), dxfattribs={"layer": "BEAM"})
                msp.add_line((120000, y), (128000, y), dxfattribs={"layer": "BEAM"})
                _text(msp, f"B{k + 1}(230x600)", 110300, y + 100, "BEAM NO")
                _text(msp, f"B{k + 1}(230x600)", 120300, y + 100, "BEAM NO")
            for k in range(60):
                msp.add_line((105000 + 1000 * k, 5000), (105000 + 1000 * k, 45000), dxfattribs={"layer": "GRID"})
            path = Path(d) / "sg.dxf"
            doc.saveas(path)
            opt = pipeline.JobOptions(elements=["beams"], conventions_preset="radisson_site")
            res = pipeline.run([str(path)], opt, Path(d) / "out", progress=lambda m, f: None, llm=_NoClaude())
            self.assertEqual(sorted(m.item for m in res.members), ["B1", "B2", "B3", "B4"])
            self.assertTrue(any("read in code" in r.text for r in res.review))
            self.assertTrue(all(r.nos_members == 2 for m in res.members for r in m.rows))   # 2 beams per mark
            self.assertEqual(pipeline.estimate(*pipeline.select_sheets(res.sheets, opt)[:1],
                                               {"F1": load_dxf(str(path))}, opt)["claude_calls"], 0)


class NotationTest(unittest.TestCase):
    def test_bar_runs(self):
        c = bar_runs("2-16# Thru.")
        self.assertTrue(c.thru)
        self.assertEqual([(r.count, r.dia) for r in c.runs], [(2, 16)])
        self.assertEqual([(r.count, r.dia) for r in bar_runs("4-25#+4-20#").runs], [(4, 25), (4, 20)])
        self.assertEqual([(r.count, r.dia) for r in bar_runs("2-25+2-20#").runs], [(2, 25), (2, 20)])
        self.assertTrue(bar_runs("2X4-10# S.F.R").side)
        for s in ("BASEMENT #2", "B21(230X600)", "6L-10@100C/C"):
            self.assertIsNone(bar_runs(s), s)

    def test_stirrup(self):
        self.assertEqual(stirrup("[2-L] 8#As per Sch."), {"legs": 2, "dia": 8, "spacing": None, "per_schedule": True})
        self.assertEqual(stirrup("[2-L] 10#@150")["spacing"], 150)
        self.assertEqual(stirrup("6L-10@100C/C")["legs"], 6)


if __name__ == "__main__":
    unittest.main()


class PlanRegionsTest(unittest.TestCase):
    def test_two_plans_on_one_sheet_are_counted_apart(self):
        """SH6: without beam lines one label per end is assumed; labels of two plans that share a grid line
        must not be taken for the two ends of one beam."""
        from app.services.bbs.dxf.regions import plan_regions
        with tempfile.TemporaryDirectory() as d:
            doc = ezdxf.new()
            msp = doc.modelspace()
            for x0 in (0, 60000):                       # two plans, 30 m apart
                for k in range(60):
                    msp.add_line((x0 + 500 * k, 0), (x0 + 500 * k, 20000), dxfattribs={"layer": "GRID"})
                msp.add_text("B7", height=300).set_placement((x0 + 5000, 10000))
            path = str(Path(d) / "p.dxf")
            doc.saveas(path)
            idx = load_dxf(path)
            box = (-5000, -8000, 95000, 28000)
            regs = plan_regions(idx, box)
            self.assertEqual(len(regs), 2)
            self.assertNotEqual(regs.at(5000, 10000), regs.at(65000, 10000))
            bc = beam_counts(idx, box)["B7"]
            self.assertEqual(bc["count"], 2)
            self.assertEqual(sorted(bc["by_region"].values()), [1, 1])


class GridLocationTest(unittest.TestCase):
    def _plan(self, d, bubble_blocks=False):
        doc = ezdxf.new()
        msp = doc.modelspace()
        if bubble_blocks:
            blk = doc.blocks.new("BUB")
            blk.add_circle((0, 0), 400)
            blk.add_attdef("N", (-150, -150), dxfattribs={"height": 300})

        def bubble(name, x, y):
            if bubble_blocks:
                msp.add_blockref("BUB", (x, y)).add_auto_attribs({"N": name})
            else:
                msp.add_circle((x, y), 400)
                msp.add_text(name, height=300).set_placement((x, y), align=ezdxf.enums.TextEntityAlignment.MIDDLE_CENTER)
        for k, name in enumerate("ABCD"):            # vertical grids every 5 m, bubbles along the top
            bubble(name, 5000 * k, 16000)
            msp.add_line((5000 * k, 0), (5000 * k, 15000))
        for k in range(1, 4):                         # horizontal grids 1-3, bubbles on the left
            bubble(str(k), -1500, 5000 * (k - 1))
            msp.add_line((0, 5000 * (k - 1)), (15000, 5000 * (k - 1)))
        msp.add_text("B4(230X450)", height=300).set_placement((7200, 5100))   # between B and C on grid 2
        msp.add_text("PB1(230X600)", height=300).set_placement((10100, 100))  # on C/1
        msp.add_text("PB1", height=300).set_placement((14000, 9000))          # sizeless, stacked
        msp.add_text("PB1", height=300).set_placement((14000, 7900))
        path = str(Path(d) / "g.dxf")
        doc.saveas(path)
        return load_dxf(path)

    def test_grid_names_and_count_checks(self):
        """PC3: each counted member is placed by grid name; PC2: a sizeless pair stacked across a line is
        counted once and listed for checking, never settled silently."""
        from app.services.bbs.dxf.grids import read_grids
        for blocks in (False, True):
            with tempfile.TemporaryDirectory() as d:
                idx = self._plan(d, bubble_blocks=blocks)
                box = (-3000, -2000, 18000, 18000)
                g = read_grids(idx, box)
                self.assertEqual([n for n, _ in g.vertical], list("ABCD"))
                self.assertEqual([n for n, _ in g.horizontal], ["1", "2", "3"])
                self.assertEqual(g.at(10000, 0), "C/1")
                self.assertEqual(g.at(7500, 5000), "B-C/2")
                bc = beam_counts(idx, box)
                self.assertEqual(bc["B4"]["labels_at"][0]["grid"], "B-C/2")
                self.assertEqual(bc["PB1"]["count"], 2)
                checks = " | ".join(bc["PB1"]["check"])
                self.assertIn("without a size", checks)
                self.assertIn("stacked", checks)
                self.assertEqual(bc["B4"]["check"], [])

    def test_no_bubbles_no_grids(self):
        from app.services.bbs.dxf.grids import read_grids
        with tempfile.TemporaryDirectory() as d:
            doc = ezdxf.new()
            doc.modelspace().add_text("A", height=300).set_placement((0, 0))
            path = str(Path(d) / "n.dxf")
            doc.saveas(path)
            self.assertFalse(read_grids(load_dxf(path), (-1000, -1000, 1000, 1000)))
