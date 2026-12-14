"""Phase 3 (NT1-NT8): one bar-notation tokenizer, tested on real strings from the six projects.
RAD / JAG / JWC / DEN strings are taken from their drawings; BITS / COM3 strings from the change list."""
import unittest

from app.services.bbs.dxf.notation import beam_callout, count_note, is_bar_text, parse, spaced


def specs(text):
    return [(s.count, s.dia, s.spacing, s.legs) for s in parse(text).specs]


class SpacingForms(unittest.TestCase):
    def test_every_spacing_form(self):
        cases = {
            "16#@200": (16, 200), "#12@150": (12, 150), "T12@150": (12, 150), "16T@150": (16, 150),   # BITS
            "10mm#@150c/c": (10, 150), "10@125": (10, 125), "#25@100C/C": (25, 100),
            "12mm# @ 150c/c": (12, 150), "8mm@150c/c": (8, 150),                                       # RAD slabs
            "8mm#@ 200 C/C": (8, 200), "16#@200mm c/c Thru.": (16, 200),                               # DEN
            "8@190C/C": (8, 190), "#10@200 C/C B/W": (10, 200),                                        # JAG
            "#12@135C/C Dowels at Bottom": (12, 135), "#10@100C/C(ring)": (10, 100),                   # JWC
            "8# RINGS @100": (8, 100),
        }
        for text, (dia, sp) in cases.items():
            self.assertEqual(spaced(text), [(dia, sp)], text)

    def test_glyph_codes_are_mapped_first(self):                                                   # NT2, BITS
        self.assertEqual(spaced("16%%127@150%%128"), [(16, 150)])
        self.assertEqual(spaced("16\x7f@150\x80"), [(16, 150)])
        self.assertEqual(spaced("{\\H0.8x;#25@125C/C\\P  EXT. AT TOP}"), [(25, 125)])                # MTEXT codes (NT5)
        self.assertEqual(spaced("#8@200C/C B/W [measured 4990]"), [(8, 200)])                       # dimension override

    def test_legs(self):                                                                             # NT6
        self.assertEqual(specs("6L-#10@100C/C"), [(None, 10, 100, 6)])                              # JWC
        self.assertEqual(specs("4L#10@100C/C"), [(None, 10, 100, 4)])
        self.assertEqual(specs("6L-10@100C/C"), [(None, 10, 100, 6)])
        n = parse("[6-L] 10# As per Sch. [measured 37880]")                                         # RAD
        self.assertEqual([(s.dia, s.legs, s.per_schedule, s.role) for s in n.specs], [(10, 6, True, "ring")])


class CountForms(unittest.TestCase):
    def test_runs(self):
        self.assertEqual(specs("2-12#"), [(2, 12, None, None)])
        self.assertEqual(specs("2-20"), [(2, 20, None, None)])                                      # RAD, no '#'
        self.assertEqual(specs("1-12 #"), [(1, 12, None, None)])
        self.assertEqual(specs("4#20"), [(4, 20, None, None)])                                      # BITS
        self.assertEqual(specs("+4#16"), [(4, 16, None, None)])                                     # JAG
        self.assertEqual(specs("5#10 Ext. at Equal Spacing"), [(5, 10, None, None)])                # COM3
        self.assertEqual(specs("2 No'S 12mm#"), [(2, 12, None, None)])                              # RAD
        self.assertEqual(count_note("3 NO. 16mm"), (3, 16))

    def test_several_specs_in_one_callout(self):                                                    # NT4
        self.assertEqual(specs("2-25+2-20# Cont."), [(2, 25, None, None), (2, 20, None, None)])     # JAG
        self.assertEqual(specs("4-25#+4-20#"), [(4, 25, None, None), (4, 20, None, None)])          # RAD
        self.assertEqual(specs("+1-16+1-12# Extra"), [(1, 16, None, None), (1, 12, None, None)])    # JAG
        self.assertEqual(spaced("32#@200+25#@200c/c"), [(32, 200), (25, 200)])                      # DEN
        self.assertEqual(beam_callout("2-16+1-12# Cont."), ([(2, 16), (1, 12)], "CONT"))            # JWC
        self.assertEqual(beam_callout("+2-16# Extra"), ([(2, 16)], "EXT"))
        self.assertEqual(beam_callout("2-25+2-20 Thru."), ([(2, 25), (2, 20)], "CONT"))             # RAD
        self.assertIsNone(beam_callout("#10@200C/C AT TOP"))

    def test_faces_and_roles(self):                                                                 # NT6
        s = parse("2X4-10# S.F.R").specs[0]                                                         # JWC
        self.assertEqual((s.count, s.dia, s.faces, s.role), (4, 10, 2, "side_face"))
        self.assertEqual(parse("2-12# SIDE FACE BAR").role, "side_face")                           # RAD
        self.assertEqual([(s.dia, s.role) for s in parse("#10mm Dia.Shear Pin").specs], [(10, "pin")])  # JWC
        self.assertEqual([(s.dia, s.role) for s in parse("#10 shear pin").specs], [(10, "pin")])    # COM3
        self.assertEqual([(s.dia, s.role) for s in parse("25 MM DIA. SPACER BAR").specs], [(25, "spacer")])
        self.assertEqual([(s.dia, s.role) for s in parse("Distribution Bar 8mm#").specs], [(8, "distribution")])
        self.assertEqual(parse("#8@100 C/C U-FORK").role, "u_fork")                                # JAG
        self.assertEqual(parse("#8@200 C/C TIE BAR").role, "tie")

    def test_face_and_both_ways(self):
        n = parse("#12@150 C/C B/W MAIN REINF. AT TOP &BOTTOM")                                    # JAG
        self.assertEqual((n.face, n.both_ways, n.role), ("both", True, "main"))
        self.assertEqual(parse("32#@200 c/c Bottom Extra.").face, "bottom")                        # DEN
        self.assertEqual(parse("#10@200C/C AT TOP").face, "top")                                   # JWC
        self.assertEqual(parse("2-12# TOP & BOTT.").face, "both")


class Layers(unittest.TestCase):                                                                    # NT7
    def test_layer_numbers(self):
        self.assertEqual([s.layer for s in parse("4-25# (2ND) LAYER").specs], [2])                 # BITS
        self.assertEqual([s.layer for s in parse("2-32# (3RD) LAYER Extra").specs], [3])
        self.assertEqual([(s.dia, s.layer) for s in parse("32#@200c/c Layer I+25#@200c/c Layer II").specs],
                         [(32, 1), (25, 2)])                                                        # DEN code table


class NotBars(unittest.TestCase):
    def test_hash_as_number_and_sizes(self):                                                        # NT8
        for t in ("BASEMENT #2 T.O.C.LVL. - 9050", "BASEMENT #1 F.F.L. - 4150", "600X750X20 MM THICK MS PLATE",
                  "SECTION 1-1", "SECTION 6-6", "SEC.-AT 1-1", "DATE : 19-09-2026", "SBC=20 MT/Sq.M@4.2M",
                  "B21(230X600)", "B-604A 230X800 200MM INV.", "12 MM", "TYPICAL COLUMN REBARING SECTION OF 12 MM DIA.",
                  "R- (230X1200) FOR 24# BAR", "R- 300X1050 FOR -24#BAR", "AB-16Ø,", "@100mmc/c[4\"]",
                  "CUTOUT AT FLOOR LVL. 150X150MM FOR 100Ø SUMP RISER PIPE", "4-Legged Ring", "RAHUL SHARMA"):
            self.assertFalse(is_bar_text(t), t)
            self.assertEqual(parse(t).issues, [], t)

    def test_diameter_outside_the_list_is_reported(self):                                           # NT3
        n = parse("3-21# Cont.")                                                                    # JAG
        self.assertEqual(n.specs, [])
        self.assertEqual(n.issues, ["3-21#: 21 is not a bar diameter"])
        self.assertIsNone(beam_callout("3-21# Cont."))


if __name__ == "__main__":
    unittest.main()


class MemberMarks(unittest.TestCase):                                                               # NT10, PC1
    def test_every_label_form(self):
        from app.services.bbs.dxf.notation import member_marks
        cases = {
            "B19(450X600)": [("B19", [(450, 600)])], "B3[450X600]": [("B3", [(450, 600)])],         # RAD, older sets
            "B-12AA(900XAS/SECTION)": [("B12AA", [(900, None)])],                                    # JWC
            "B-12AA{900XAS/SECTION}": [("B12AA", [(900, None)])],
            "B-9A 230X800 200MM INV.": [("B9A", [(230, 800)])],                                       # JWC plan
            "S.B-9A 230X600": [("SB9A", [(230, 600)])], "SB-9AA(230X600)": [("SB9AA", [(230, 600)])],  # JAG, JWC
            "PB9": [("PB9", [])], "(B3)": [("B3", [])], "%%UB21(230X600)": [("B21", [(230, 600)])],
            "B9(230X600) MIRROR": [("B9", [(230, 600)])], "PB1 (TYP.)": [("PB1", [])],                # RAD
            "B9/B9A(230X600)": [("B9", [(230, 600)]), ("B9A", [(230, 600)])],                          # RAD Palace
            "B6(600X825)(600X600)": [("B6", [(600, 825), (600, 600)])],
        }
        for text, want in cases.items():
            self.assertEqual([(m.key, m.sizes) for m in member_marks(text)], want, text)
        for text in ("PB 230X450", "BEAM (230X800) 200 MM INV.", "B9 IS SAME", "C-12", "BASEMENT #2", "B21 THRU"):
            self.assertEqual(member_marks(text), [], text)
