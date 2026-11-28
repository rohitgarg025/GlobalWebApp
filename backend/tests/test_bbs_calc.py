"""BBS calculation engine: every formula against hand calculations.

Defaults unless stated: M25, Fe500 deformed, covers beam 25 / column 40 / footing 50 /
slab 20, bend deductions 1d/2d/3d/4d, link hook max(6d, 65), rounding 5 mm, stock 12 m.
Run: python -m unittest discover -s tests
"""
import unittest

from app.services.bbs.calc import BbsSettings, MemberSpec, RebarGroup, SpecError, generate, totals
from app.services.bbs.calc.members import zoned_count
from app.services.bbs.calc.rules import (
    Trace, count_by_spacing, development_length, lap_length, round_to, stock_laps, unit_weight,
)
from app.services.bbs.calc.shapes import SHAPES, get_shape

# The formula tests below pin the values they were hand-calculated with (beam cover 25, slab 20,
# legs D − 2c, 1993 spacing limits); the IS 456 / IS 13920:2016 defaults are tested in DefaultsTests.
LEGACY_COVERS = {"beam": 25, "column": 40, "footing": 50, "raft": 50, "slab": 20, "wall": 25, "staircase": 20,
                 "other": 25}
S = BbsSettings(cover_mm=LEGACY_COVERS, beam_end_anchorage="full_depth", code_edition="IS13920:1993")
D = BbsSettings()  # project defaults


def cut(shape, params, dia, s=S):
    return get_shape(shape).cut_length(params, dia, s, Trace())


class RuleTests(unittest.TestCase):
    def test_unit_weight_table(self):
        for d, w in {8: 0.395, 10: 0.617, 12: 0.889, 16: 1.580, 20: 2.469, 25: 3.858, 32: 6.321}.items():
            self.assertAlmostEqual(unit_weight(d), w, places=3, msg=d)

    def test_development_length(self):
        # τbd = 1.4 × 1.6 = 2.24 ; Ld = 16 × 435 / (4 × 2.24)
        self.assertAlmostEqual(development_length(16, S), 776.786, places=2)
        # compression: τbd × 1.25 = 2.8
        self.assertAlmostEqual(development_length(16, S, compression=True), 621.429, places=2)
        # M20 Fe415: 12 × 361.05 / (4 × 1.92)
        s = BbsSettings(concrete_grade="M20", steel_grade="Fe415")
        self.assertAlmostEqual(development_length(12, s), 564.14, places=1)

    def test_lap_rules(self):
        self.assertAlmostEqual(lap_length(16, S), 776.786, places=2)          # Ld > 30φ
        self.assertAlmostEqual(lap_length(16, S, compression=True), 621.429, places=2)
        flat = BbsSettings(lap_rule={"mode": "flat", "flat_factor": 50})
        self.assertEqual(lap_length(16, flat), 800)
        # minimum governs: very low Ld would still give 30φ
        weak = BbsSettings(lap_rule={"tension_min_d": 60})
        self.assertEqual(lap_length(10, weak), 600)

    def test_counts_and_rounding(self):
        self.assertEqual(count_by_spacing(4131, 200), 22)
        self.assertEqual(count_by_spacing(1000, 100), 11)
        self.assertEqual(round_to(1162, 5), 1160)
        self.assertEqual(round_to(1162.5, 5), 1165)
        self.assertEqual(round_to(5536, 5), 5535)

    def test_zoned_count_no_double_counting(self):
        # 3900 between first and last link, 850 zones at 100, middle 2200 at 150
        n, info = zoned_count(3900, 100, 150, 850)
        self.assertEqual((info["end_count"], info["mid_count"], n), (10, 14, 34))
        # zones overlap → all at the close spacing
        self.assertEqual(zoned_count(1000, 100, 150, 600)[0], 11)

    def test_stock_laps(self):
        self.assertEqual(stock_laps(8000, 12000, 800), (0, [8000]))
        n, pieces = stock_laps(20000, 12000, 768)
        self.assertEqual((n, pieces), (1, [12000, 8768]))


class ShapeTests(unittest.TestCase):
    def test_straight_with_hooks(self):
        self.assertEqual(cut("straight", {"A": 3000}, 12), 3000)
        self.assertEqual(cut("straight", {"A": 3000, "hooks": 2}, 12), 3000 + 2 * 9 * 12)

    def test_l_and_u(self):
        self.assertEqual(cut("l_bar", {"A": 300, "B": 2000}, 16), 2268)
        self.assertEqual(cut("u_bar", {"A": 300, "B": 5000, "C": 300}, 16), 5536)

    def test_crank(self):
        self.assertAlmostEqual(cut("crank", {"A": 4000, "H": 110, "n": 2}, 10), 4092.4)
        self.assertAlmostEqual(cut("crank", {"A": 4000, "H": 110, "B": 100}, 10), 4092.4 + 200 - 40)

    def test_link_simplified(self):
        # 230×450 beam, c 25, 8φ: a 172, b 392; 2(564) + 2×65 − 3×16 − 2×24
        self.assertEqual(cut("link", {"A": 172, "B": 392}, 8), 1162)

    def test_link_full_form(self):
        s = BbsSettings(link_formula="full")
        # R = 2×8 + 4 = 20 ; 1128 − 160 + 3π·20 + 130
        self.assertAlmostEqual(cut("link", {"A": 172, "B": 392}, 8, s), 1286.496, places=2)

    def test_link_1993_edition_hooks(self):
        s = S.for_edition("IS13920:1993")
        self.assertEqual(cut("link", {"A": 172, "B": 392}, 8, s), 1128 + 160 - 96)

    def test_every_shape_has_a_sketch(self):
        for sh in SHAPES.values():
            p = {k: 100 for k in sh.params}
            self.assertTrue(sh.svg(p).startswith("<svg"), sh.key)


def beam(**kw):
    g = {"width": 230, "depth": 450, "clear_span": 4000, "support_left": 230, "support_right": 230}
    groups = [
        RebarGroup(role="top", dia=12, nos=2),
        RebarGroup(role="bottom", dia=16, nos=3),
        RebarGroup(role="stirrup", dia=8, spacing_mm=150, confinement_spacing_mm=100),
    ]
    return MemberSpec(**{"member_type": "beam", "member_code": "b1", "count": 2, "geometry": g,
                         "groups": groups, **kw})


class BeamTests(unittest.TestCase):
    def test_beam_bbs(self):
        rows = {r.bar_mark: r for r in generate([beam()], S)}
        top, bot, stir = rows["B1-1"], rows["B1-2"], rows["B1-3"]
        # run 230 + 4000 + 230 − 50 = 4410, legs 450 − 50 = 400
        self.assertEqual(top.shape_key, "u_bar")
        self.assertEqual(top.params, {"A": 400, "B": 4410, "C": 400})
        self.assertEqual(top.cut_length_mm, 5160)       # 5210 − 48 = 5162 → 5160
        self.assertEqual(top.nos, 4)
        self.assertEqual(top.total_length_m, 20.64)
        self.assertEqual(top.weight_kg, 18.35)
        self.assertEqual(bot.cut_length_mm, 5145)        # 5210 − 64 = 5146 → 5145
        self.assertEqual(bot.weight_kg, 48.78)           # 30.87 m × 1.5802
        self.assertEqual(stir.cut_length_mm, 1160)
        self.assertEqual(stir.nos_per_member, 34)
        self.assertEqual(stir.weight_kg, 31.16)          # 68 × 1.16 m × 0.3951
        self.assertFalse(any(r.flags for r in rows.values()))
        self.assertEqual(totals(list(rows.values()))["total_kg"], 98.29)

    def test_every_row_has_a_trace(self):
        for r in generate([beam()], S):
            rules = [s["rule"] for s in r.trace]
            self.assertIn("Rounding", rules)
            self.assertIn("IS 1786 weight", rules)

    def test_crowded_layer_is_flagged(self):
        b = beam(groups=[RebarGroup(role="bottom", dia=25, nos=5)])
        (row,) = generate([b], S)
        self.assertEqual(row.flags[0]["code"], "bars_fit")

    def test_extra_top_and_straight_ends(self):
        b = beam(groups=[RebarGroup(role="extra_top_left", dia=16, nos=2),
                         RebarGroup(role="top", dia=12, nos=2, end_left="straight", end_right="straight")])
        extra, top = generate([b], S)
        # 230 − 25 + 0.33 × 4000 = 1525, leg 400
        self.assertEqual(extra.params, {"A": 400, "B": 1525})
        self.assertEqual(extra.cut_length_mm, 1895)       # 1925 − 32 = 1893 → 1895
        self.assertEqual((top.shape_key, top.cut_length_mm), ("straight", 4410))

    def test_long_bar_gets_a_lap(self):
        b = beam(geometry={"width": 300, "depth": 600, "clear_span": 14500, "support_left": 300,
                           "support_right": 300},
                 groups=[RebarGroup(role="bottom", dia=16, nos=2, end_left="straight", end_right="straight")])
        (row,) = generate([b], S)
        # 15050 straight → 1 lap of 776.79 → 15826.79 → 15825
        self.assertEqual(row.laps, 1)
        self.assertEqual(row.cut_length_mm, 15825)

    def test_four_legged_needs_inner_width(self):
        b = beam(groups=[RebarGroup(role="stirrup", dia=8, legs=4, spacing_mm=150)])
        outer, inner = generate([b], S)
        self.assertEqual(outer.flags, [])
        self.assertEqual(inner.flags[0]["code"], "inner_link_width")
        b = beam(groups=[RebarGroup(role="stirrup", dia=8, legs=4, spacing_mm=150, inner_link_width_mm=80)])
        self.assertEqual(generate([b], S)[1].flags, [])

    def test_missing_values_are_errors_not_guesses(self):
        b = beam(groups=[RebarGroup(role="top", dia=12), RebarGroup(role="stirrup", dia=8),
                         RebarGroup(role="bottom", dia=14, nos=2)])
        top, stir, bot = generate([b], S)
        self.assertEqual(top.flags[0]["code"], "nos_missing")
        self.assertEqual(stir.flags[0]["code"], "spacing_missing")
        self.assertIn("dia", [f["code"] for f in bot.flags])

    def test_bad_input_is_rejected(self):
        with self.assertRaises(SpecError):
            generate([beam(geometry={"width": 230})], S)
        with self.assertRaises(SpecError):
            generate([beam(groups=[RebarGroup(role="tie", dia=8, spacing_mm=100)])], S)

    def test_links_carry_source_and_confidence(self):
        b = beam(groups=[RebarGroup(role="stirrup", dia=8, legs=4, spacing_mm=150, inner_link_width_mm=80,
                                    confidence=0.5, source_fact_id=7)])
        for row in generate([b], S):
            self.assertEqual(row.source_fact_id, 7)
            self.assertEqual(row.flags[0]["code"], "low_confidence")

    def test_low_confidence_blocks(self):
        b = beam(groups=[RebarGroup(role="top", dia=12, nos=2, confidence=0.5),
                         RebarGroup(role="bottom", dia=12, nos=2, confidence=0.8)])
        low, mid = generate([b], S)
        self.assertEqual(low.flags[0]["severity"], "error")
        self.assertEqual(mid.flags[0]["severity"], "review")


class ContinuousBeamTests(unittest.TestCase):
    def test_continuous_beam_runs_through_and_counts_links_per_span(self):
        # B-1 over 4 spans of 6 m between 450 columns: one run, laps from stock length, no interior bends
        g = {"width": 450, "depth": 750, "clear_span": 4 * 6000 + 3 * 450, "support_left": 450,
             "support_right": 450, "spans": 4, "interior_supports": 3 * 450}
        m = MemberSpec(member_type="beam", member_code="B1", geometry=g, groups=[
            RebarGroup(role="top", dia=16, nos=4, end_left="bend", end_right="bend"),
            RebarGroup(role="stirrup", dia=8, spacing_mm=150, confinement_spacing_mm=100)])
        top, link = generate([m], S)
        self.assertEqual(top.params["B"], 450 + 25350 + 450 - 2 * S.cover("beam"))
        self.assertGreaterEqual(top.laps, 2)                       # 26 m bar from 12 m stock
        single = MemberSpec(member_type="beam", member_code="B1A", geometry={
            "width": 450, "depth": 750, "clear_span": 6000, "support_left": 450, "support_right": 450},
            groups=[RebarGroup(role="stirrup", dia=8, spacing_mm=150, confinement_spacing_mm=100)])
        (one,) = generate([single], S)
        self.assertEqual(link.nos, 4 * one.nos)                    # links in every span, none in the columns


class AssumptionTests(unittest.TestCase):
    def test_estimated_values_flag_their_rows_and_change_no_numbers(self):
        plain = {r.bar_mark: r for r in generate([beam()], S)}
        b = beam(assumptions={"clear_span": "scaled from grid 3-4"})
        b.groups[1] = RebarGroup(role="bottom", dia=16, nos=3, assumed="typical section on this sheet")
        rows = {r.bar_mark: r for r in generate([b], S)}
        for mark, r in rows.items():
            self.assertEqual(r.cut_length_mm, plain[mark].cut_length_mm)
            codes = [f["code"] for f in r.flags]
            self.assertIn("assumed_geometry", codes)
            self.assertIn("clear_span = 4000 mm (scaled from grid 3-4)", next(
                f["message"] for f in r.flags if f["code"] == "assumed_geometry"))
            self.assertEqual("assumed" in codes, r.role == "bottom")


class ColumnTests(unittest.TestCase):
    def test_column_bbs(self):
        c = MemberSpec(member_type="column", member_code="C1",
                       geometry={"width": 300, "depth": 450, "height": 3000, "beam_depth": 450},
                       groups=[RebarGroup(role="vertical", dia=16, nos=6),
                               RebarGroup(role="tie", dia=8, spacing_mm=150, confinement_spacing_mm=100)])
        vert, tie = generate([c], S)
        self.assertEqual(vert.cut_length_mm, 3775)       # 3000 + 776.79
        # a = 300 − 80 − 8 = 212, b = 362 ; 2(574) + 130 − 96 = 1182 → 1180
        self.assertEqual(tie.params, {"A": 212, "B": 362})
        self.assertEqual(tie.cut_length_mm, 1180)
        # hc 2550, lo 450 ; 2450 between ends ; zones 400 → 5 + 5 + 10, joint ⌈450/100⌉ = 5
        self.assertEqual(tie.nos_per_member, 25)

    def test_top_storey_and_minimums(self):
        c = MemberSpec(member_type="column", member_code="C2",
                       geometry={"width": 230, "depth": 230, "height": 3000, "lap_above": 0, "beam_depth": 450},
                       groups=[RebarGroup(role="vertical", dia=10, nos=3)])
        (v,) = generate([c], S)
        # Ld 10φ = 485.5 ; 450 − 40 = 410 inside the roof beam ; leg = max(75.5, 12φ = 120)
        self.assertEqual(v.params, {"A": 120, "B": 2960})
        self.assertEqual({f["code"] for f in v.flags}, {"min_bars", "min_dia"})


class FootingSlabTests(unittest.TestCase):
    def test_footing_mesh(self):
        f = MemberSpec(member_type="footing", member_code="F1",
                       geometry={"length": 1500, "width": 1500, "depth": 450},
                       groups=[RebarGroup(role="bottom_x", dia=12, spacing_mm=150)])
        (row,) = generate([f], S)
        self.assertEqual(row.nos_per_member, 11)          # ⌈1400/150⌉ + 1
        self.assertEqual(row.params, {"A": 350, "B": 1400, "C": 350})
        self.assertEqual(row.cut_length_mm, 2050)          # 2100 − 48 = 2052

    def test_slab_alternate_cranks(self):
        sl = MemberSpec(member_type="slab", member_code="S1",
                        geometry={"span_x": 3000, "span_y": 4500, "depth": 125, "support_x": 230},
                        groups=[RebarGroup(role="bottom_x", dia=10, spacing_mm=150, alternate_cranked=True)])
        crank, straight = generate([sl], S)
        self.assertEqual((crank.nos_per_member, straight.nos_per_member), (16, 15))
        self.assertEqual(crank.params, {"A": 3420, "H": 75, "n": 2})
        self.assertEqual(crank.cut_length_mm, 3485)        # 3420 + 2 × 0.42 × 75 = 3483
        self.assertEqual(straight.cut_length_mm, 3420)

    def test_slab_spacing_limit(self):
        sl = MemberSpec(member_type="slab", member_code="S2",
                        geometry={"span_x": 3000, "span_y": 4500, "depth": 100},
                        groups=[RebarGroup(role="bottom_x", dia=10, spacing_mm=350)])
        (row,) = generate([sl], S)
        self.assertEqual(row.flags[0]["code"], "spacing_limit")


class DefaultsTests(unittest.TestCase):
    """Project defaults: IS 456 moderate exposure, Fe500D, IS 13920:2016."""

    def test_code_covers_and_grades(self):
        self.assertEqual((D.concrete_grade, D.steel_grade, D.exposure), ("M25", "Fe500D", "moderate"))
        self.assertEqual(D.cover_mm, {"beam": 30, "slab": 30, "staircase": 30, "other": 30, "column": 40,
                                      "footing": 50, "raft": 50, "pedestal": 50, "pit": 50,
                                      "wall": 40})
        severe = BbsSettings(exposure="severe")
        self.assertEqual((severe.cover("beam"), severe.cover("column"), severe.cover("footing")), (45, 45, 50))
        self.assertEqual(D.shape_codes["u_bar"], "U")

    def test_beam_end_anchorage_ld_plus_10d(self):
        (top,) = generate([beam(groups=[RebarGroup(role="top", dia=12, nos=2)])], D)
        # Ld = 12 × 435 / 8.96 = 582.6 ; + 10φ = 702.6 ; support 230 − 30 = 200 → leg 502.6
        self.assertEqual(top.params, {"A": 502.6, "B": 4400, "C": 502.6})
        # 502.6 + 4400 + 502.6 − 2 × 24 = 5357.2 → 5355
        self.assertEqual(top.cut_length_mm, 5355)
        # a wide support needs only the minimum 8φ leg
        wide = beam(geometry={"width": 230, "depth": 450, "clear_span": 4000, "support_left": 800,
                              "support_right": 800}, groups=[RebarGroup(role="top", dia=12, nos=2)])
        self.assertEqual(generate([wide], D)[0].params["A"], 96)

    def test_missing_support_width_is_flagged(self):
        b = beam(geometry={"width": 230, "depth": 450, "clear_span": 4000, "support_left": 0, "support_right": 230},
                 groups=[RebarGroup(role="top", dia=12, nos=2)])
        (top,) = generate([b], D)
        self.assertEqual(top.params["A"], 702.6)
        self.assertEqual([f["code"] for f in top.flags], ["support_width"])

    def test_is13920_2016_link_spacing(self):
        # d = 450 − 30 − 8 − 6 = 406 ; end zones ≤ min(d/4 = 101.5, 6 × 12 = 72, 100) = 72
        ok = beam(groups=[RebarGroup(role="top", dia=12, nos=2),
                          RebarGroup(role="stirrup", dia=8, spacing_mm=150, confinement_spacing_mm=70)])
        self.assertEqual(generate([ok], D)[1].flags, [])
        wide = beam(groups=[RebarGroup(role="top", dia=12, nos=2),
                            RebarGroup(role="stirrup", dia=8, spacing_mm=250, confinement_spacing_mm=100)])
        codes = [f["message"] for f in generate([wide], D)[1].flags]
        self.assertEqual(len(codes), 2)
        self.assertIn("exceeds 72 mm", codes[0])
        self.assertIn("exceeds 203 mm", codes[1])    # d/2

    def test_column_confining_ties_2016(self):
        c = MemberSpec(member_type="column", member_code="C1", geometry={"width": 300, "depth": 450, "height": 3000},
                       groups=[RebarGroup(role="vertical", dia=16, nos=6),
                               RebarGroup(role="tie", dia=8, spacing_mm=150, confinement_spacing_mm=100)])
        tie = generate([c], D)[1]
        # ≤ min(300/4 = 75, 6 × 16 = 96, 100) = 75
        self.assertIn("exceeds 75 mm", tie.flags[0]["message"])

    def test_top_storey_column_anchors_ld(self):
        c = MemberSpec(member_type="column", member_code="C9",
                       geometry={"width": 300, "depth": 300, "height": 3000, "lap_above": 0, "beam_depth": 300},
                       groups=[RebarGroup(role="vertical", dia=16, nos=4)])
        (v,) = generate([c], D)
        # Ld 16φ = 776.8 ; 300 − 40 = 260 in the beam ; leg 516.8
        self.assertEqual(v.params, {"A": 516.8, "B": 2960})

    def test_lap_table_and_grade_per_member_type(self):
        s = BbsSettings(lap_rule={"mode": "table", "table": {"M-25": 49, "M30": 46}},
                        concrete_grade_by_type={"wall": "M30"})
        self.assertEqual(lap_length(16, s, member_type="raft"), 784)
        self.assertEqual(lap_length(16, s, member_type="wall"), 736)
        # a grade missing from the table falls back to IS 456
        s2 = BbsSettings(lap_rule={"mode": "table", "table": {"M30": 46}})
        self.assertAlmostEqual(lap_length(16, s2), 776.786, places=2)
        # Ld with the wall's own grade: τbd 1.5 × 1.6 = 2.4 → 16 × 435 / 9.6
        self.assertAlmostEqual(development_length(16, s, member_type="wall"), 725, places=1)

    def test_raft_mesh_matches_site_practice(self):
        # 24640 × 6760 strip, 450 thick, 16φ @ 200, legs 200, lap 49d (drawing table for M25)
        s = BbsSettings(lap_rule={"mode": "table", "table": {"M25": 49}}, mesh_end_leg_mm=200)
        r = MemberSpec(member_type="raft", member_code="R1", geometry={"length": 24640, "width": 6760, "depth": 450},
                       groups=[RebarGroup(role="bottom_x", dia=16, spacing_mm=200)])
        (row,) = generate([r], s)
        self.assertEqual(row.params, {"A": 200, "B": 24540, "C": 200})
        # ⌈6660 / 200⌉ + 1 = 35 ; 24940 − 64 = 24876 > 12000 → ⌈12876 / 11216⌉ = 2 laps of 784
        self.assertEqual((row.nos, row.laps), (35, 2))
        # 24876 + 1568 = 26444 → 26445
        self.assertEqual(row.cut_length_mm, 26445)

    def test_slab_bar_larger_than_d_over_8(self):
        sl = MemberSpec(member_type="slab", member_code="S3", geometry={"span_x": 3000, "span_y": 4000, "depth": 100},
                        groups=[RebarGroup(role="bottom_x", dia=16, spacing_mm=150)])
        self.assertIn("slab_dia", [f["code"] for f in generate([sl], D)[0].flags])


class ElementTests(unittest.TestCase):
    """Pedestals, walls, pits / sumps, rings, chairs and site-style bar rows (made-up sizes,
    hand calculated; IS 456 Ld/laps for M25 Fe500D unless a lap table is set)."""

    def test_pedestal_interior_and_edge(self):
        s = BbsSettings(lap_rule={"mode": "table", "table": {"M25": 50}})
        geo = {"size_x": 4000, "size_y": 4000, "raft_depth": 400, "drop": 500, "top_height": 300,
               "edge_projection": 150}
        m = MemberSpec(member_type="pedestal", member_code="P1", geometry=geo,
                       groups=[RebarGroup(role="bottom_x", dia=16, spacing_mm=200),
                               RebarGroup(role="top_x", dia=12, spacing_mm=200),
                               RebarGroup(role="slope_tie", dia=16)])
        bottom, top, tie = generate([m], s)
        # flat 4000 − 2×500 = 3000 → a 2900; rise 500 + 400 − 100 − 16 = 784 → slope 1109; Ld 50φ = 800
        self.assertEqual(bottom.params, {"A": 2900, "B": 3818, "C": 0, "N90": 0, "N45": 4})
        self.assertEqual((bottom.shape_code, bottom.cut_length_mm, bottom.nos), ("PD", 6655, 16))  # 6654
        # legs to raft bottom 300 + 400 − 100 = 600 ; 2900 + 1200 − 48 = 4052
        self.assertEqual((top.params["A"], top.cut_length_mm), (600, 4050))
        # 3 per sloped face × 4 faces ; a = 3000 + 500 − 100 = 3400, legs 200 → 3800 − 64
        self.assertEqual((tie.nos, tie.cut_length_mm), (12, 3735))
        edge = MemberSpec(member_type="pedestal", member_code="P2", geometry={**geo, "edge_e": 1},
                          groups=[RebarGroup(role="bottom_x", dia=16, spacing_mm=200),
                                  RebarGroup(role="slope_tie", dia=16)])
        b2, t2 = generate([edge], s)
        # flat 3000 + (500 + 150) = 3650 → a 3550 ; one slope 1909 ; up-leg 500 + 400 − 100 = 800
        self.assertEqual(b2.params, {"A": 3550, "B": 1909, "C": 800, "N90": 1, "N45": 2})
        self.assertEqual(b2.cut_length_mm, 6195)                      # 6259 − 32 − 32
        self.assertEqual(t2.nos, 9)                                   # 3 sloped faces

    def test_wall_lifts_and_return_anchorage(self):
        m = MemberSpec(member_type="wall", member_code="W1",
                       geometry={"length": 10000, "height": 3000, "base_depth": 400, "base_cover": 50,
                                 "top_cover": 25},
                       groups=[RebarGroup(role="vertical", dia=12, spacing_mm=150, laps=1),
                               RebarGroup(role="horizontal", dia=10, spacing_mm=200)])
        v, h = generate([m], D)
        # a = 3000 + 400 − 50 − 25 = 3325, legs 300 ; + 1 lap 582.6 ; 3325 + 600 − 48 + 582.6
        self.assertEqual((v.params, v.laps, v.cut_length_mm), ({"A": 300, "B": 3325, "C": 300}, 1, 4460))
        self.assertEqual(v.nos, 136)                                  # (⌈9920/150⌉ + 1) × 2 faces
        # a = 10000 − 80 ; legs Ld 10φ = 485.5 into the returns ; 9920 + 971 − 40
        self.assertEqual((h.cut_length_mm, h.nos), (10850, 32))        # (⌈2920/200⌉ + 1) × 2

    def test_pit_base_verticals_and_rings(self):
        m = MemberSpec(member_type="pit", member_code="SUMP",
                       geometry={"length": 3000, "width": 2000, "wall_thickness": 200, "base_thickness": 400,
                                 "wall_height": 2400},
                       groups=[RebarGroup(role="base_bottom_x", dia=16, spacing_mm=200),
                               RebarGroup(role="outer_vertical", dia=12, spacing_mm=150),
                               RebarGroup(role="ring", dia=10, spacing_mm=200)])
        base, vert, ring = generate([m], D)
        self.assertEqual((base.params, base.cut_length_mm, base.nos), ({"A": 300, "B": 2900, "C": 300}, 3435, 11))
        # perimeter 10000, closed loop: ⌈10000/150⌉ = 67 ; a 2400 − 100, leg 400 − 100 → 2600 − 24
        self.assertEqual((vert.nos, vert.cut_length_mm), (67, 2575))
        # centre-line perimeter 2(2800 + 1800) = 9200 + one closing lap 485.5
        self.assertEqual((ring.shape_code, ring.laps, ring.cut_length_mm, ring.nos), ("RG", 1, 9685, 11))

    def test_chairs_added_for_raft_top_mat(self):
        m = MemberSpec(member_type="raft", member_code="R1", geometry={"length": 20000, "width": 10000, "depth": 450},
                       groups=[RebarGroup(role="bottom_x", dia=16, spacing_mm=200),
                               RebarGroup(role="top_x", dia=16, spacing_mm=200)])
        chair = generate([m], D)[-1]
        # 200 m² at 1 m → 200 ; height 450 − 100 − 32 = 318 ; 300 + 636 + 300 − 4 × 24
        self.assertEqual((chair.shape_code, chair.nos, chair.dia_mm, chair.cut_length_mm), ("CH", 200, 12, 1140))
        self.assertEqual(chair.flags[0]["code"], "auto_chairs")
        no_chairs = generate([m], BbsSettings(auto_chairs=False))
        self.assertEqual(len(no_chairs), 2)

    def test_site_style_bar_row(self):
        m = MemberSpec(member_type="raft", member_code="R2", geometry={"length": 5000, "width": 3000, "depth": 450},
                       groups=[RebarGroup(role="bars", dia=12, length_mm=5000, run_covers=2, spacing_mm=200,
                                          distribution_mm=3000, distribution_covers=0, plus_one=False)])
        (row,) = generate([m], D)
        self.assertEqual((row.params, row.nos), ({"A": 4900}, 15))


class DeterminismTests(unittest.TestCase):
    def test_same_input_same_output(self):
        a = [r.model_dump() for r in generate([beam()], S)]
        b = [r.model_dump() for r in generate([beam()], S)]
        self.assertEqual(a, b)


if __name__ == "__main__":
    unittest.main()
