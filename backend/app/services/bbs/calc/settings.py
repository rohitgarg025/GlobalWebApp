"""Project BBS settings the engine reads. Every rule value lives here, so a project can
change it and each run stores a snapshot of exactly what was used.

Defaults follow the Indian codes; where a code leaves a choice open, the default is the
usual practice on Indian sites and the drawing's general notes should override it:

  Covers        IS 456 cl. 26.4.2 + Table 16 for the exposure (moderate by default),
                columns ≥ 40 (26.4.2.1), footings / rafts ≥ 50 (26.4.2.2),
                earth-face walls ≥ 40
  Grades        M25 (IS 456 Table 5 minimum for moderate exposure), Fe500D (IS 1786)
  Ld, laps      IS 456 cl. 26.2.1, 26.2.5.1: tension max(Ld, 30φ), compression max(Ld,c, 24φ);
                or the drawing's lap table by concrete grade (e.g. 49d M25, 46d M30)
  Bends         IS 2502 / SP 34 deductions 1d (45°), 2d (90°), 3d (135°), 4d (180°)
  Links         IS 13920:2016 cl. 6.3.2 / 8.1: 135° hooks, extension 6d ≥ 65 mm;
                first link 50 mm from the face (cl. 6.3.5)
  Beam ends     IS 13920:2016 cl. 6.2.5: bars anchored Ld + 10φ beyond the inner face of an
                end support, with a 90° bend
  Stock         12 m TMT bars
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

MEMBER_TYPES = ("beam", "column", "footing", "raft", "pedestal", "pit", "slab", "wall", "staircase", "other")

# IS 456:2000 cl. 26.2.1.1 — design bond stress for plain bars in tension (N/mm²).
# Deformed bars (IS 1786) +60 %, bars in compression +25 %.
TAU_BD_PLAIN = {"M15": 1.0, "M20": 1.2, "M25": 1.4, "M30": 1.5, "M35": 1.7, "M40": 1.9,
                "M45": 1.9, "M50": 1.9}
STEEL_FY = {"Fe250": 250, "Fe415": 415, "Fe415D": 415, "Fe500": 500, "Fe500D": 500,
            "Fe550": 550, "Fe550D": 550, "Fe600": 600}
STANDARD_DIAS = [8, 10, 12, 16, 20, 25, 32]

# IS 456 Table 16: nominal cover (mm) by exposure
EXPOSURE_COVER = {"mild": 20, "moderate": 30, "severe": 45, "very_severe": 50, "extreme": 75}


def covers_for(exposure: str) -> dict[str, float]:
    """Nominal cover per member type for an exposure (IS 456 Table 16 and cl. 26.4.2)."""
    base = EXPOSURE_COVER[exposure]
    return {
        "beam": base, "slab": base, "staircase": base, "other": base,
        "column": max(base, 40),             # cl. 26.4.2.1
        "footing": max(base, 50),            # cl. 26.4.2.2
        "raft": max(base, 50),
        "pedestal": max(base, 50),           # part of the raft / footing
        "pit": max(base, 50),                # lift pits, sumps: earth and water faces
        "wall": max(base, 40),               # earth-retaining face
    }


class LapRule(BaseModel):
    # is456: tension max(Ld, 30φ), compression max(Ld,c, 24φ)
    # table: factor × φ by concrete grade, as given in the drawing's general notes
    # flat:  flat_factor × φ everywhere
    mode: Literal["is456", "table", "flat"] = "is456"
    flat_factor: float = 50
    table: dict[str, float] = Field(default_factory=dict)   # {"M25": 49, "M30": 46}
    tension_min_d: float = 30
    compression_min_d: float = 24

    @field_validator("table")
    @classmethod
    def _table(cls, v: dict) -> dict:
        return {k.strip().upper().replace("-", ""): float(f) for k, f in v.items()}


class HookRules(BaseModel):
    hook_180_d: float = 9          # 180° hook allowance on a straight bar end (IS 2502)
    link_hook_ext_d: float = 6     # 135° stirrup / tie hook extension (IS 13920:2016)
    link_hook_min_mm: float = 65


# Hook extension per edition of IS 13920; applied by `BbsSettings.for_edition`.
EDITION_HOOKS = {
    "IS13920:2016": {"link_hook_ext_d": 6, "link_hook_min_mm": 65},
    "IS13920:1993": {"link_hook_ext_d": 10, "link_hook_min_mm": 75},
}


class BbsSettings(BaseModel):
    concrete_grade: str = "M25"
    # e.g. {"wall": "M30", "column": "M30"} when members differ from the project grade
    concrete_grade_by_type: dict[str, str] = Field(default_factory=dict)
    steel_grade: str = "Fe500D"
    deformed_bars: bool = True
    exposure: Literal["mild", "moderate", "severe", "very_severe", "extreme"] = "moderate"
    cover_mm: dict[str, float] = Field(default_factory=lambda: covers_for("moderate"))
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
    # beams: end-support anchorage leg. ld_plus_10d: IS 13920 cl. 6.2.5 (Ld + 10φ beyond the
    # inner face, at least an 8φ leg); full_depth: leg = D − 2c (common site practice)
    beam_end_anchorage: Literal["ld_plus_10d", "full_depth"] = "ld_plus_10d"
    # beams and slabs: extra top bars run this fraction of the clear span past the support face
    extra_top_fraction: float = 0.33
    # footing / raft mesh end legs; None = D − 2c (bent up/down through the full depth)
    mesh_end_leg_mm: float | None = None
    first_link_offset_mm: float = 50
    # walls: bottom L-leg into the raft and top bend into the slab (drawing edge details; site 300)
    wall_leg_mm: float = 300
    # chairs under raft / footing top mats (site practice, not on drawings)
    auto_chairs: bool = True
    chair_dia: int = 12
    chair_spacing_mm: float = 1000
    chair_length_mm: float | None = None   # fixed cut length; None = top 300 + 2 legs + 2 feet 150
    # pedestal slope ties / raft edge legs when the drawing gives no length
    tie_leg_mm: float = 200
    min_clear_spacing_mm: float = 25
    shape_codes: dict[str, str] = Field(default_factory=lambda: {
        "straight": "S", "l_bar": "L", "u_bar": "U", "crank": "CR", "link": "ST", "bent": "PD", "ring": "RG",
        "chair": "CH"})
    # confidence thresholds (Phase 2 learning loop); below `review` blocks, below `auto` needs review
    confidence_auto: float = 0.9
    confidence_review: float = 0.6

    @model_validator(mode="before")
    @classmethod
    def _covers_from_exposure(cls, data):
        """A new exposure without explicit covers gives that exposure's code covers."""
        if isinstance(data, dict) and data.get("exposure") and "cover_mm" not in data:
            data = {**data, "cover_mm": covers_for(data["exposure"])}
        return data

    @field_validator("concrete_grade")
    @classmethod
    def _grade(cls, v: str) -> str:
        v = v.strip().upper().replace("-", "")
        if v not in TAU_BD_PLAIN:
            raise ValueError(f"Concrete grade must be one of {', '.join(TAU_BD_PLAIN)}")
        return v

    @field_validator("concrete_grade_by_type")
    @classmethod
    def _grades(cls, v: dict) -> dict:
        out = {}
        for t, g in v.items():
            g = (g or "").strip().upper().replace("-", "")
            if not g:
                continue
            if g not in TAU_BD_PLAIN:
                raise ValueError(f"Concrete grade must be one of {', '.join(TAU_BD_PLAIN)}")
            out[t] = g
        return out

    @field_validator("steel_grade")
    @classmethod
    def _steel(cls, v: str) -> str:
        v = v.strip().replace(" ", "")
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

    def grade(self, member_type: str | None = None) -> str:
        return self.concrete_grade_by_type.get(member_type or "", self.concrete_grade)

    @property
    def fy(self) -> float:
        return float(STEEL_FY[self.steel_grade])

    def for_edition(self, edition: str) -> "BbsSettings":
        """Copy with the hook rules of another IS 13920 edition."""
        hooks = self.hooks.model_copy(update=EDITION_HOOKS[edition])
        return self.model_copy(update={"code_edition": edition, "hooks": hooks})
