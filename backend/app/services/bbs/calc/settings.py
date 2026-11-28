"""Project BBS settings the engine reads. Every rule value lives here, so a project can
change it and the run stores a snapshot of exactly what was used."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

MEMBER_TYPES = ("beam", "column", "footing", "slab", "wall", "staircase", "other")

# IS 456:2000 cl. 26.2.1.1 — design bond stress for plain bars in tension (N/mm²).
# Deformed bars (IS 1786) +60 %, bars in compression +25 %.
TAU_BD_PLAIN = {"M15": 1.0, "M20": 1.2, "M25": 1.4, "M30": 1.5, "M35": 1.7, "M40": 1.9,
                "M45": 1.9, "M50": 1.9}
STEEL_FY = {"Fe250": 250, "Fe415": 415, "Fe415D": 415, "Fe500": 500, "Fe500D": 500,
            "Fe550": 550, "Fe550D": 550, "Fe600": 600}
STANDARD_DIAS = [8, 10, 12, 16, 20, 25, 32]


class LapRule(BaseModel):
    # is456: tension max(Ld, 30φ), compression max(Ld,c, 24φ). flat: flat_factor × φ.
    mode: Literal["is456", "flat"] = "is456"
    flat_factor: float = 50
    tension_min_d: float = 30
    compression_min_d: float = 24


class HookRules(BaseModel):
    hook_180_d: float = 9          # 180° hook allowance on a straight bar end
    link_hook_ext_d: float = 6     # 135° stirrup / tie hook extension (IS 13920:2016)
    link_hook_min_mm: float = 65


# Hook extension per edition of IS 13920; applied by `BbsSettings.for_edition`.
EDITION_HOOKS = {
    "IS13920:2016": {"link_hook_ext_d": 6, "link_hook_min_mm": 65},
    "IS13920:1993": {"link_hook_ext_d": 10, "link_hook_min_mm": 75},
}


class BbsSettings(BaseModel):
    concrete_grade: str = "M25"
    steel_grade: str = "Fe500"
    deformed_bars: bool = True
    cover_mm: dict[str, float] = Field(default_factory=lambda: {
        "beam": 25, "column": 40, "footing": 50, "slab": 20, "wall": 25, "staircase": 20, "other": 25})
    lap_rule: LapRule = Field(default_factory=LapRule)
    hooks: HookRules = Field(default_factory=HookRules)
    bend_deductions_d: dict[str, float] = Field(
        default_factory=lambda: {"45": 1, "90": 2, "135": 3, "180": 4})
    code_edition: Literal["IS13920:2016", "IS13920:1993"] = "IS13920:2016"
    stock_length_mm: float = 12000
    rounding_mm: float = 5
    # simplified: 2(a+b) + 2·hook − 3·2d − 2·3d ; full: centreline arcs at bend_radius_d
    link_formula: Literal["simplified", "full"] = "simplified"
    bend_radius_d: float = 2
    allowed_dias: list[int] = Field(default_factory=lambda: list(STANDARD_DIAS))
    # beams: extra top bars run this fraction of the clear span beyond the support face
    extra_top_fraction: float = 0.33
    first_link_offset_mm: float = 50
    min_clear_spacing_mm: float = 25
    shape_codes: dict[str, str] = Field(default_factory=lambda: {
        "straight": "00", "l_bar": "11", "u_bar": "21", "crank": "41", "link": "51"})
    # confidence thresholds (Phase 2 learning loop); below `review` blocks, below `auto` needs review
    confidence_auto: float = 0.9
    confidence_review: float = 0.6

    @field_validator("concrete_grade")
    @classmethod
    def _grade(cls, v: str) -> str:
        v = v.strip().upper()
        if v not in TAU_BD_PLAIN:
            raise ValueError(f"Concrete grade must be one of {', '.join(TAU_BD_PLAIN)}")
        return v

    @field_validator("steel_grade")
    @classmethod
    def _steel(cls, v: str) -> str:
        v = v.strip()
        v = v[:2].capitalize() + v[2:].upper() if v.lower().startswith("fe") else v
        if v not in STEEL_FY:
            raise ValueError(f"Steel grade must be one of {', '.join(STEEL_FY)}")
        return v

    @field_validator("stock_length_mm")
    @classmethod
    def _stock(cls, v: float) -> float:
        if not 3000 <= v <= 18000:
            raise ValueError("Stock length should be between 3 m and 18 m")
        return v

    @field_validator("rounding_mm")
    @classmethod
    def _round(cls, v: float) -> float:
        if not 0 < v <= 50:
            raise ValueError("Rounding should be between 1 and 50 mm")
        return v

    def cover(self, member_type: str) -> float:
        return float(self.cover_mm.get(member_type, self.cover_mm.get("other", 25)))

    @property
    def fy(self) -> float:
        return float(STEEL_FY[self.steel_grade])

    def for_edition(self, edition: str) -> "BbsSettings":
        """Copy with the hook rules of another IS 13920 edition."""
        hooks = self.hooks.model_copy(update=EDITION_HOOKS[edition])
        return self.model_copy(update={"code_edition": edition, "hooks": hooks})
