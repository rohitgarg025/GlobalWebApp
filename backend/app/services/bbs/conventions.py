"""Bar-bending conventions. Everything that turns a drawn bar into a cut length lives here,
so a site can switch between its own practice and code defaults without touching the code.

All lengths in mm, `d` = bar diameter."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

# Unit weights used in Global Buildestate site BBS sheets (kg/m)
SITE_UNIT_WEIGHTS = {8: 0.395, 10: 0.62, 12: 0.89, 16: 1.58, 20: 2.47, 25: 3.85, 32: 6.32, 40: 9.8765}


class Conventions(BaseModel):
    name: str = "is_code_default"

    # General
    stock_length_mm: float = 12000            # bars longer than this get laps
    bend_deduction_d: float = 2.0             # deduction per 90-degree bend, in d
    unit_weights: dict[int, float] = Field(default_factory=lambda: dict(SITE_UNIT_WEIGHTS))
    use_d2_by_162: bool = False               # True: weight = d^2/162 instead of the table

    # Beams
    beam_cover_mm: float = 25                 # clear cover to stirrup (ring = b-2c x D-2c)
    beam_lap_d: float = 50                    # lap for bars over stock length
    beam_end_leg: Literal["half_depth", "full_depth", "12d"] = "half_depth"
    beam_ring_hook_d: float = 10              # each 135-degree hook
    beam_ring_bends: int = 5                  # 3 corners + 2 hooks
    beam_inner_ring_extra_mm: float = 25      # inner ring width = a/(legs-1) + this
    beam_ring_plus_one_per_zone: bool = False  # True adds 1 ring at the start of every zone
    beam_spacer_bars: bool = True             # spacer bars between bar layers (site practice)
    beam_spacer_dia: int = 25
    beam_spacer_every_mm: float = 1000        # one spacer per layer gap per metre of beam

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

    # Slabs
    slab_thickness_mm: float = 150
    slab_cover_mm: float = 25
    slab_bottom_anchorage_mm: float = 150     # into each support
    slab_top_leg: Literal["two_legs", "none"] = "two_legs"   # legs = t - 2c each end
    slab_chairs_per_m2: float = 0.0           # 0 = do not add chairs
    slab_chair_dia: int = 12
    slab_chair_length_mm: float = 1360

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
    ),
}


def get_conventions(preset: str = "is_code_default", overrides: dict | None = None) -> Conventions:
    base = PRESETS.get(preset)
    if base is None:
        raise ValueError(f"unknown conventions preset '{preset}', choose from {sorted(PRESETS)}")
    data = base.model_dump()
    data.update(overrides or {})
    return Conventions(**data)
