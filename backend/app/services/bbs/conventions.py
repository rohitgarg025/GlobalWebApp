"""Bar-bending conventions. Everything that turns a drawn bar into a cut length lives here,
so a site can switch between its own practice and code defaults without touching the code.

All lengths in mm, `d` = bar diameter."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

ELEMENTS = ("beam", "column", "slab", "raft", "footing", "wall")


class ChairRule(BaseModel):
    """Chairs for a foundation zone no deeper than max_depth_mm (the first rule that fits is used)."""
    max_depth_mm: float
    dia: int
    height_mm: float = 0          # 0 = depth - 2 x cover - mesh bar dias (flagged)
    per_m2: float = 1.0
    horizontal_mm: float = 0      # top bar and feet of one chair: cut length = 2 x height + horizontal_mm

# Unit weights used in Global Buildestate site BBS sheets (kg/m)
SITE_UNIT_WEIGHTS = {8: 0.395, 10: 0.62, 12: 0.89, 16: 1.58, 20: 2.47, 25: 3.85, 32: 6.32, 40: 9.8765}


class Conventions(BaseModel):
    name: str = "is_code_default"

    # General
    stock_length_mm: float = 12000            # bars longer than this get laps
    bend_deduction_d: float = 2.0             # deduction per 90-degree bend, in d
    unit_weights: dict[int, float] = Field(default_factory=lambda: dict(SITE_UNIT_WEIGHTS))
    use_d2_by_162: bool = False               # True: weight = d^2/162 instead of the table
    # Per-element values. An element missing from a dict uses the general value above.
    bend_deduction_by_element: dict[str, float] = Field(default_factory=dict)   # e.g. {"raft": 1, "column": 2}
    steel_grade: dict[str, int] = Field(default_factory=dict)       # {"beam": 550, ...}, from the general notes
    concrete_grade: dict[str, int] = Field(default_factory=dict)    # {"raft": 40, "beam": 25, ...}
    ld_rounding: Literal["up", "nearest"] = "up"                    # when Ld comes from is_code.ld_d()
    # How many bars fit in a width W at spacing s, c = cover:
    #   ceil_w2c_plus_one = ROUNDUP((W - 2c) / s) + 1     w_over_s_plus_one = W / s + 1 (rounded up)
    #   ceil_w_over_s = ROUNDUP(W / s)   (the readers' own rule when this is "reader")
    bar_count_rule: Literal["reader", "ceil_w2c_plus_one", "w_over_s_plus_one", "ceil_w_over_s"] = "reader"

    # Beams
    beam_cover_mm: float = 25                 # clear cover to stirrup (ring = b-2c x D-2c)
    beam_cover_top_mm: float = 0              # 0 = beam_cover_mm (BITS: 40 bottom and sides, 25 top)
    beam_lap_d: float = 50                    # lap for bars over stock length
    beam_end_leg: Literal["half_depth", "half_depth_plus", "full_depth", "12d"] = "half_depth"
    beam_end_leg_extra_mm: float = 50         # half_depth_plus: leg = D/2 + this (Radisson: D/2 + 50)
    beam_ring_hook_d: float = 10              # each 135-degree hook
    beam_ring_bends: int = 5                  # 3 corners + 2 hooks
    beam_inner_ring_extra_mm: float = 25      # inner ring width = a/(legs-1) + this
    beam_ring_plus_one_per_zone: bool = False  # True adds 1 ring at the start of every zone
    beam_spacer_bars: bool = True             # spacer bars between bar layers (site practice)
    beam_spacer_dia: int = 25
    beam_spacer_every_mm: float = 1000        # one spacer per layer gap per metre of beam
    # equal_bays: inner ring = a/(legs-1) + extra; spanning_bays: each inner ring spans legs/2-1 bays
    # (4L: a/3, 6L: 2a/5 - Radisson site); fixed: beam_inner_ring_widths_mm[legs]
    beam_inner_ring_rule: Literal["equal_bays", "spanning_bays", "fixed"] = "equal_bays"
    beam_inner_ring_widths_mm: dict[int, float] = Field(default_factory=dict)   # fixed: {legs: inner width}
    beam_side_face_bars: Literal["include", "report_only"] = "include"
    # layer roles for the code-first beam elevation reader (extract/beam_elevations.py): role -> regex on the
    # layer name, replacing that role's default. Roles: bar, extra_top, extra_bottom, leader, beam_edge,
    # support, cross_beam
    layer_roles: dict[str, str] = Field(default_factory=dict)
    # Rings when the drawing says "As per Sch." and no schedule is uploaded (every such row is flagged)
    # rings given without spacing and no rule on the drawing: IS 13920, or the preset's fallback below
    beam_ring_spacing_fallback: Literal["IS", "preset"] = "IS"
    beam_ring_fallback_dia: int = 10
    beam_ring_fallback_end_spacing_mm: float = 100
    beam_ring_fallback_end_zone_xD: float = 2.0   # end zone = this x beam depth from each support face
    beam_ring_fallback_mid_spacing_mm: float = 200

    # Columns
    floor_height_mm: float = 3200
    beam_depth_at_top_mm: float = 600         # for clear height and joint depth
    column_cover_mm: float = 40
    column_lap_d: float = 50
    column_confining_rule: Literal["is13920", "fixed"] = "is13920"
    column_confining_fixed_mm: float = 1250   # each end, when rule = fixed
    column_ties_in_joint: bool = True         # ties continue through beam-column joint depth
    column_ring_hook_d: float = 10
    column_ring_bends: int = 5
    column_link_hook_d: float = 10
    column_link_bends: int = 2
    column_link_every_alternate_bar: bool = True
    # Ties when not drawn (flagged): end-zone spacing, middle spacing, end-zone length
    column_tie_fallback_end_spacing_mm: float = 100
    column_tie_fallback_mid_spacing_mm: float = 200
    column_tie_fallback_end_zone_mm: float = 750
    column_starter_leg_mm: float = 0           # L-leg of starters into a footing (BITS: 300); 0 = reader's rule

    # Slabs
    slab_thickness_mm: float = 150
    slab_cover_mm: float = 25
    slab_cover_top_mm: float = 0              # 0 = slab_cover_mm
    slab_bottom_anchorage_mm: float = 150     # into each support
    slab_top_leg: Literal["two_legs", "none"] = "two_legs"   # legs = t - 2c each end
    slab_chairs_per_m2: float = 0.0           # 0 = do not add chairs
    slab_chair_dia: int = 12
    slab_chair_length_mm: float = 1360
    # Two-way slab bar style (Radisson typical detail): straight bars, or alternate straight and cranked
    slab_bar_style: Literal["straight", "alternate_cranked"] = "straight"
    slab_crank_extension_ratio: float = 0.25   # cranked bar runs this x span past each support face
    slab_binder_dia: int = 0                   # 0 = no binders under the cranks
    slab_binder_spacing_mm: float = 200
    # how a slab plan is read: "drawn" = bars drawn in each panel (compute/slab_panels.py); "tags" = one
    # sample panel per slab type, every panel counted from its tag (compute/two_way.py)
    slab_panel_reader: Literal["drawn", "tags"] = "drawn"
    slab_support_width_mm: float = 230          # support (beam) width when the plan does not show it

    # Foundations (raft, pedestals = coded extra zones / drops under columns, footings, pit walls)
    foundation_cover_mm: float = 50
    raft_min_area_m2: float = 200              # RF2: a foundation outline this large holding 2+ columns is a raft
    raft_lap_d: float = 50                     # laps over stock length in raft / pit / footing bars
    raft_edge_leg: Literal["depth", "fixed"] = "depth"   # depth: leg = D - 2c at a raft edge
    raft_edge_leg_mm: float = 415              # leg when raft_edge_leg = fixed (also the fallback if D is unknown)
    # Separate faces (BITS: bottom 300 fixed, top D - 2c). 0 = use raft_edge_leg for that face.
    raft_edge_leg_bottom_mm: float = 0
    raft_edge_leg_top_mm: float = 0
    chairs_by_depth: list[ChairRule] = Field(default_factory=list)   # foundation chairs per depth zone
    raft_depth_mm: float = 0                   # 0 = read from the drawing
    raft_void_legs: bool = True                # bars ending at a void through the raft get the edge legs (RF3)
    # RF9: bars crossing a deeper zone (D=1650 in a 1200 raft) step down at each edge of the zone by
    # D_zone - c - D_raft + raft_step_extra_mm. raft_step_faces: which mesh faces step ("top", "bottom", "both", "none").
    raft_step_faces: Literal["top", "bottom", "both", "none"] = "top"
    raft_step_extra_mm: float = 300
    foundation_ld_d: float = 50                # development length in d for bent pedestal bars
    pedestal_end_extra_d: float = 10           # + this many d at each end of a pedestal main bar ("Ld + 10d")
    pedestal_run_deduct_mm: float = 100        # main bar flat run = zone side - this
    pedestal_count_covers: int = 2             # bars in a zone = floor((W - k*c)/s) + 1
    pedestal_drop_mm: float = 300              # used when the drawing does not give it (flagged)
    pedestal_main_dia: int = 16                # used when the typical pedestal detail is not read (flagged)
    pedestal_main_spacing_mm: float = 200
    footing_bottom_leg_mm: float = 0           # 0 = D - 2c
    footing_top_leg_mm: float = 0              # 0 = no legs on the top mesh
    wall_cover_mm: float = 40
    wastage_pct: float = 0                     # extra steel added on the Summary sheet

    # Flat slabs read by code (dimension bar zones, drops, shear pins) - see compute/flat_slab.py
    slab_lap_d: float = 44                     # laps in slab bars over stock length
    flat_drop_bottom_dia: int = 12             # bottom mesh of a drop (typical shear-pin section)
    flat_drop_bottom_spacing_mm: float = 100
    flat_drop_bottom_ext_mm: float = 600       # past the drop face, then turned up
    flat_shear_pin_dia: int = 10
    flat_shear_pin_spacing_mm: float = 200     # each way over the drop
    flat_chairs_kg_per_m2: float = 0.0         # 0 = no chairs row
    # Columns read from a schedule table
    column_ring_pitch_mm: float = 100          # one ring set per pitch of storey height
    column_lap_max_dia: int = 0                # 0 = lap every bar each storey; else lap only bars up to this dia

    def bend_d(self, element: str | None = None) -> float:
        """Bend deduction per 90-degree bend, in d, for one element."""
        return self.bend_deduction_by_element.get(element, self.bend_deduction_d) if element else self.bend_deduction_d

    def unit_weight(self, d: int) -> float:
        if self.use_d2_by_162 or d not in self.unit_weights:
            return d * d / 162.0
        return self.unit_weights[d]


PRESETS: dict[str, Conventions] = {
    # Code-based defaults (IS 456 / IS 13920 / SP 34 style)
    "is_code_default": Conventions(),
    # What the Global Buildestate site engineers' BBS sheets do (Westin 6th floor, Dec 2026)
    "gbpl_site": Conventions(
        name="gbpl_site",
        column_lap_d=36,
        beam_lap_d=46,
        column_ties_in_joint=False,
        column_confining_rule="fixed",
        column_confining_fixed_mm=550,
        beam_cover_mm=30,
        slab_chairs_per_m2=0.65,
        # foundations, as in the Sky Port site BBS (Dec 2026): raft bars get 415 mm legs at the raft
        # edge (cut = span - 2c + 2x415), laps 50d, pedestal bars "Ld + 10d" with Ld = 44d,
        # zone bars counted over the full zone side, footing legs 650 bottom / 276 top, +3% steel
        raft_edge_leg="fixed",
        raft_edge_leg_mm=415,
        foundation_ld_d=44,
        pedestal_run_deduct_mm=50,
        pedestal_count_covers=0,
        footing_bottom_leg_mm=650,
        footing_top_leg_mm=276,
        wastage_pct=3,
    ),
    # Commercial-3 (Jagatpura, Vijaytech) site practice, from the site BBS sheets of the steel
    # reconciliation (Nov 2025: 2,658 t claimed vs 2,713 t received). Column bars above 16 mm run a
    # storey without laps (the site laps 12 / 16 mm only); ring sets at 100 c/c; chairs 2.3 kg/m2.
    "gbpl_c3_site": Conventions(
        name="gbpl_c3_site",
        beam_cover_mm=25,
        beam_lap_d=44,
        column_lap_d=44,
        column_lap_max_dia=16,
        column_ring_pitch_mm=100,
        slab_lap_d=44,
        flat_chairs_kg_per_m2=2.3,
        slab_cover_mm=20, slab_cover_top_mm=15, column_cover_mm=40, foundation_cover_mm=50,
        bar_count_rule="w_over_s_plus_one",
        steel_grade={e: 550 for e in ELEMENTS}, concrete_grade={e: 35 for e in ELEMENTS},
    ),
    # BITS Pilani Academic Block (Mahimtura), site practice from the RA-02 site BBS. Raft cover is 50 on
    # site although GN1 says 75 (see bits_designed). Chair heights in deep zones are still to confirm.
    "bits_site": Conventions(
        name="bits_site",
        unit_weights={8: 0.395, 10: 0.617, 12: 0.888, 16: 1.58, 20: 2.47, 25: 3.86, 32: 6.32, 40: 9.86},
        bend_deduction_by_element={"raft": 1, "footing": 1, "column": 2},
        steel_grade={e: 550 for e in ELEMENTS},
        concrete_grade={"raft": 40},
        bar_count_rule="ceil_w2c_plus_one",
        beam_cover_mm=40, beam_cover_top_mm=25, beam_lap_d=40,
        column_cover_mm=40, column_lap_d=40,
        column_tie_fallback_end_spacing_mm=100, column_tie_fallback_mid_spacing_mm=200,
        column_tie_fallback_end_zone_mm=750, column_starter_leg_mm=300,
        slab_cover_mm=20,
        foundation_cover_mm=50, raft_lap_d=40, foundation_ld_d=40,
        raft_edge_leg="depth", raft_edge_leg_bottom_mm=300,
        # RF10: 1 chair per m2 of each depth zone (RA-02 Part D: 804 + 41 nos); the top bar and feet of one
        # chair (1235 mm) are taken from the RA-02 Part D chair total (845 nos, 4.46 t of 16 mm)
        chairs_by_depth=[ChairRule(max_depth_mm=600, dia=12, horizontal_mm=1235),
                         ChairRule(max_depth_mm=1e9, dia=16, horizontal_mm=1235)],
        wastage_pct=0,
    ),
    # Radisson Collection, Kukas (SG Structures): site BBS sheets of Haveli / Palace, rules applied
    # consistently (lap 54d M25 / Fe550D, end leg D/2 + 50, rings 2 x 10d hooks less 6 x 2d).
    # Side-face bars: the site leaves them out, the drawing-checked reference keeps them (include).
    "radisson_site": Conventions(
        name="radisson_site",
        unit_weights={8: 0.395, 10: 0.617, 12: 0.888, 16: 1.58, 20: 2.47, 25: 3.85, 32: 6.31, 40: 9.86},
        steel_grade={e: 550 for e in ELEMENTS},
        concrete_grade={e: 25 for e in ELEMENTS},
        bar_count_rule="w_over_s_plus_one",
        beam_cover_mm=25, beam_lap_d=54, beam_end_leg="half_depth_plus", beam_end_leg_extra_mm=50,
        beam_ring_hook_d=10, beam_ring_bends=6,
        beam_side_face_bars="include", beam_spacer_bars=False,
        beam_inner_ring_rule="spanning_bays", beam_inner_ring_extra_mm=0, beam_ring_spacing_fallback="preset",
        beam_ring_fallback_dia=10, beam_ring_fallback_end_spacing_mm=100,
        beam_ring_fallback_end_zone_xD=2, beam_ring_fallback_mid_spacing_mm=200,
        column_lap_d=54, slab_lap_d=54, raft_lap_d=54,
        slab_bar_style="alternate_cranked", slab_crank_extension_ratio=0.25, slab_panel_reader="tags",
        slab_binder_dia=8, slab_binder_spacing_mm=200,
        wastage_pct=0,
    ),
}
# "As designed" BITS: what the general notes say where the site differs (GN1: raft cover 75)
PRESETS["bits_designed"] = PRESETS["bits_site"].model_copy(update=dict(name="bits_designed", foundation_cover_mm=75))


def get_conventions(preset: str = "is_code_default", overrides: dict | None = None) -> Conventions:
    base = PRESETS.get(preset)
    if base is None:
        raise ValueError(f"unknown conventions preset '{preset}', choose from {sorted(PRESETS)}")
    data = base.model_dump()
    data.update(overrides or {})
    return Conventions(**data)
