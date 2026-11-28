"""Canonical member input (`MemberSpec`) and the detailing rules that turn it into bars.

A member has a type, an ID, geometry and reinforcement groups. Each group has a role
(e.g. beam `top`, column `tie`, slab `bottom_x`) and the detailing rule for that role
works out bar shape, dimensions and count. Anything the rules can't settle is reported as
a flag on the row instead of being guessed.
"""
from __future__ import annotations

import math
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.services.bbs.calc.rules import Trace, count_by_spacing, lap_length
from app.services.bbs.calc.settings import BbsSettings

MemberType = Literal["beam", "column", "footing", "slab", "wall", "staircase", "other"]

ROLES: dict[str, tuple[str, ...]] = {
    "beam": ("top", "bottom", "extra_top_left", "extra_top_right", "extra_bottom", "side_face", "stirrup", "custom"),
    "column": ("vertical", "tie", "custom"),
    "footing": ("bottom_x", "bottom_y", "top_x", "top_y", "custom"),
    "slab": ("bottom_x", "bottom_y", "top_x", "top_y", "custom"),
    "wall": ("custom",),
    "staircase": ("custom",),
    "other": ("custom",),
}

GEOMETRY: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    # type: (required keys, optional keys) — all mm
    "beam": (("width", "depth", "clear_span", "support_left", "support_right"), ()),
    "column": (("width", "depth", "height"), ("beam_depth", "lap_above")),
    "footing": (("length", "width", "depth"), ()),
    "slab": (("span_x", "span_y", "depth"), ("support_x", "support_y")),
    "wall": ((), ()), "staircase": ((), ()), "other": ((), ()),
}

ROLE_LABEL = {
    "top": "Top continuous", "bottom": "Bottom continuous", "extra_top_left": "Extra top, left support",
    "extra_top_right": "Extra top, right support", "extra_bottom": "Extra bottom", "side_face": "Side face",
    "stirrup": "Stirrup", "vertical": "Vertical bar", "tie": "Tie", "bottom_x": "Bottom, X direction",
    "bottom_y": "Bottom, Y direction", "top_x": "Top, X direction", "top_y": "Top, Y direction",
    "custom": "Bar",
}


class SpecError(ValueError):
    pass


class Zone(BaseModel):
    name: str = ""
    length_mm: float = Field(gt=0)
    spacing_mm: float = Field(gt=0)


class RebarGroup(BaseModel):
    role: str
    dia: int
    nos: int | None = Field(default=None, ge=0)          # bars per member (longitudinal)
    spacing_mm: float | None = Field(default=None, gt=0)  # distributed bars, or links outside confinement
    confinement_spacing_mm: float | None = Field(default=None, gt=0)  # IS 13920 end zones
    zones: list[Zone] = Field(default_factory=list)      # explicit link zones (override the rule)
    legs: int = Field(default=2, ge=2, le=6)
    inner_link_width_mm: float | None = Field(default=None, gt=0)
    end_left: Literal["straight", "bend"] | None = None
    end_right: Literal["straight", "bend"] | None = None
    end_leg_mm: float | None = Field(default=None, ge=0)
    length_mm: float | None = Field(default=None, gt=0)  # override the bar run
    alternate_cranked: bool = False
    compression_lap: bool = False
    shape: str | None = None                            # custom bars
    params: dict[str, float] | None = None
    mark: str | None = None
    description: str | None = None
    confidence: float = Field(default=1.0, ge=0, le=1)
    source_fact_id: int | None = None


class MemberSpec(BaseModel):
    member_type: MemberType
    member_code: str
    floor_level: str = ""
    count: int = Field(default=1, ge=1)
    geometry: dict[str, float] = Field(default_factory=dict)
    groups: list[RebarGroup] = Field(default_factory=list)

    @field_validator("member_code")
    @classmethod
    def _code(cls, v: str) -> str:
        v = v.strip().upper()
        if not v:
            raise ValueError("Member ID is required")
        return v

    def check(self) -> None:
        required, _ = GEOMETRY[self.member_type]
        missing = [k for k in required if self.geometry.get(k) in (None, 0) and not
                   (k.startswith("support") and self.geometry.get(k) == 0)]
        if missing:
            raise SpecError(f"{self.member_code}: geometry missing {', '.join(missing)} (mm)")
        for g in self.groups:
            if g.role not in ROLES[self.member_type]:
                raise SpecError(f"{self.member_code}: '{g.role}' isn't a {self.member_type} bar group. "
                                f"Use one of: {', '.join(ROLES[self.member_type])}")


class Piece(BaseModel):
    """One bar row before cut length / weight are worked out."""
    role: str
    description: str
    shape: str
    params: dict[str, float]
    dia: int
    nos_per_member: int
    compression_lap: bool = False
    mark: str | None = None
    flags: list[dict] = Field(default_factory=list)
    trace: list[dict] = Field(default_factory=list)
    confidence: float = 1.0
    source_fact_id: int | None = None


def flag(code: str, message: str, severity: str = "review") -> dict:
    """severity: error (input must be fixed), review (engineer must resolve), info."""
    return {"code": code, "message": message, "severity": severity}


# ─── shared helpers ────────────────────────────────────────────────────────


def _ends_shape(run: float, left: bool, right: bool, leg: float) -> tuple[str, dict]:
    if left and right:
        return "u_bar", {"A": leg, "B": run, "C": leg}
    if left or right:
        return "l_bar", {"A": leg, "B": run}
    return "straight", {"A": run}


def zoned_count(length: float, s_end: float, s_mid: float, zone: float) -> tuple[int, dict]:
    """Links over `length` (first to last link) with closer spacing over `zone` at each end.

    End zones: ⌈zone/s_end⌉ + 1 each; middle: ⌈mid/s_mid⌉ − 1 (its end links are already
    counted by the end zones)."""
    if zone <= 0 or 2 * zone >= length:
        n = count_by_spacing(length, s_end)
        return n, {"all_at_end_spacing": True, "length": length, "spacing": s_end, "count": n}
    mid = length - 2 * zone
    n_end = math.ceil(round(zone / s_end, 9)) + 1
    n_mid = max(math.ceil(round(mid / s_mid, 9)) - 1, 0)
    return 2 * n_end + n_mid, {"zone": zone, "end_count": n_end, "mid_length": mid, "mid_count": n_mid}


def _links(grp: RebarGroup, a: float, b: float, nos: int, flags: list, trace: Trace, label: str) -> list[Piece]:
    out = [Piece(role=grp.role, description=f"{label} {grp.legs}L".strip(), shape="link",
                 params={"A": round(a, 1), "B": round(b, 1)}, dia=grp.dia, nos_per_member=nos,
                 flags=list(flags), trace=trace.to_list(), mark=grp.mark, confidence=grp.confidence,
                 source_fact_id=grp.source_fact_id)]
    if grp.legs > 2:
        inner_flags = list(flags)
        inner_a = grp.inner_link_width_mm
        if inner_a is None:
            inner_a = round(a / 2, 1)
            inner_flags.append(flag("inner_link_width", "Inner link width not given — taken as half the "
                                    "outer link; confirm from the section detail"))
        inner_sets = (grp.legs - 2) // 2
        if (grp.legs - 2) % 2:
            inner_flags.append(flag("odd_legs", f"{grp.legs}-legged: the extra single leg (cross tie) "
                                    "isn't scheduled — add it as a custom bar", "review"))
        if inner_sets:
            out.append(Piece(role=grp.role, description=f"{label} {grp.legs}L inner", shape="link",
                             params={"A": inner_a, "B": round(b, 1)}, dia=grp.dia,
                             nos_per_member=nos * inner_sets, flags=inner_flags, trace=trace.to_list(),
                             confidence=grp.confidence, source_fact_id=grp.source_fact_id))
    return out


def _link_count(grp: RebarGroup, length: float, zone: float, trace: Trace, flags: list,
                zone_rule: str) -> int:
    if grp.zones:
        n = 0
        for z in grp.zones:
            k = count_by_spacing(z.length_mm, z.spacing_mm)
            trace.add(f"Zone {z.name or ''}".strip(), "n = ⌈L/s⌉ + 1", k, L=z.length_mm, s=z.spacing_mm)
            n += k
        return n
    if grp.confinement_spacing_mm and grp.spacing_mm:
        n, info = zoned_count(length, grp.confinement_spacing_mm, grp.spacing_mm, zone)
        trace.add(zone_rule, "end zones ⌈z/s₁⌉+1 each, middle ⌈m/s₂⌉−1", n, length=length,
                  s1=grp.confinement_spacing_mm, s2=grp.spacing_mm, **info)
        return n
    s = grp.spacing_mm or grp.confinement_spacing_mm
    if not s:
        flags.append(flag("spacing_missing", "Link spacing not given", "error"))
        return 0
    n = count_by_spacing(length, s)
    trace.add("Links at uniform spacing", "n = ⌈L/s⌉ + 1", n, L=length, s=s)
    return n


# ─── per member type ───────────────────────────────────────────────────────


def _beam(m: MemberSpec, s: BbsSettings) -> list[Piece]:
    g, c = m.geometry, s.cover("beam")
    W, D, span = g["width"], g["depth"], g["clear_span"]
    sl, sr = g.get("support_left", 0), g.get("support_right", 0)
    run = sl + span + sr - 2 * c
    link_dia = next((x.dia for x in m.groups if x.role == "stirrup"), 8)
    out: list[Piece] = []
    for grp in m.groups:
        t, flags = Trace(), []
        label = grp.description or ROLE_LABEL[grp.role]
        if grp.role in ("top", "bottom", "side_face"):
            r = grp.length_mm or run
            if grp.length_mm:
                t.add("Bar run (given)", "run = given length", r)
            else:
                t.add("Beam bar run", "run = supL + span + supR − 2c", r, supL=sl, span=span, supR=sr, c=c)
            default_end = "straight" if grp.role == "side_face" else "bend"
            left = (grp.end_left or default_end) == "bend"
            right = (grp.end_right or default_end) == "bend"
            leg = grp.end_leg_mm if grp.end_leg_mm is not None else D - 2 * c
            if left or right:
                t.add("End anchorage bend", "leg = given" if grp.end_leg_mm is not None else "leg = D − 2c",
                      leg, D=D, c=c)
            shape, params = _ends_shape(r, left, right, leg)
            if grp.role in ("top", "bottom") and grp.nos and grp.nos > 1:
                clear = (W - 2 * c - 2 * link_dia - grp.nos * grp.dia) / (grp.nos - 1)
                need = max(grp.dia, s.min_clear_spacing_mm)
                if clear < need:
                    flags.append(flag("bars_fit", f"{grp.nos} bars of {grp.dia} mm leave {clear:.0f} mm clear "
                                      f"(< {need:g} mm) in one layer — check the layer arrangement"))
            out.append(_piece(grp, label, shape, params, grp.nos, flags, t))
        elif grp.role in ("extra_top_left", "extra_top_right"):
            sup = sl if grp.role.endswith("left") else sr
            r = grp.length_mm or (sup - c + s.extra_top_fraction * span)
            if grp.length_mm:
                t.add("Bar run (given)", "run = given length", r)
            else:
                t.add("Extra top bar run", "run = support − c + k·span", r, support=sup, c=c,
                      k=s.extra_top_fraction, span=span)
            outer = grp.end_left if grp.role.endswith("left") else grp.end_right
            leg = grp.end_leg_mm if grp.end_leg_mm is not None else D - 2 * c
            shape, params = _ends_shape(r, (outer or "bend") == "bend", False, leg)
            out.append(_piece(grp, label, shape, params, grp.nos, flags, t))
        elif grp.role == "extra_bottom":
            r = grp.length_mm
            if not r:
                r = span
                flags.append(flag("length_missing", "Extra bottom bar length not given — taken as the clear "
                                  "span; enter the curtailment length", "error"))
            t.add("Bar run", "run = given length", r)
            out.append(_piece(grp, label, "straight", {"A": r}, grp.nos, flags, t))
        elif grp.role == "stirrup":
            a, b = W - 2 * c - grp.dia, D - 2 * c - grp.dia
            t.add("Link size", "a = B − 2c − φ, b = D − 2c − φ", f"{a:g}×{b:g}", B=W, D=D, c=c, phi=grp.dia)
            length = span - 2 * s.first_link_offset_mm
            zone = 2 * D - s.first_link_offset_mm
            n = _link_count(grp, length, zone, t, flags, "IS 13920 cl. 6.3.5: closer links over 2d at beam ends")
            out.extend(_links(grp, a, b, n, flags, t, label))
        else:
            out.append(_custom(grp, label))
    return out


def _column(m: MemberSpec, s: BbsSettings) -> list[Piece]:
    g, c = m.geometry, s.cover("column")
    W, D, H = g["width"], g["depth"], g["height"]
    bd = g.get("beam_depth") or 0
    lap_above = bool(g.get("lap_above", 1))
    out: list[Piece] = []
    for grp in m.groups:
        t, flags = Trace(), []
        label = grp.description or ROLE_LABEL[grp.role]
        if grp.role == "vertical":
            if grp.length_mm:
                t.add("Bar length (given)", "L = given", grp.length_mm)
                shape, params = "straight", {"A": grp.length_mm}
            elif lap_above:
                lap = lap_length(grp.dia, s, grp.compression_lap, t)
                L = H + lap
                t.add("Column bar to next floor", "L = storey height + lap", L, H=H, lap=lap)
                shape, params = "straight", {"A": round(L, 1)}
            else:
                leg = grp.end_leg_mm if grp.end_leg_mm is not None else 12 * grp.dia
                t.add("Top storey: bend into slab/beam", "run = H − c, leg = given" if grp.end_leg_mm
                      is not None else "run = H − c, leg = 12φ", leg, H=H, c=c, phi=grp.dia)
                shape, params = "l_bar", {"A": leg, "B": H - c}
            if grp.nos is not None and grp.nos < 4:
                flags.append(flag("min_bars", "IS 456 cl. 26.5.3.1: a rectangular column needs at least 4 bars"))
            if grp.dia < 12:
                flags.append(flag("min_dia", "IS 456 cl. 26.5.3.1: longitudinal bars should be at least 12 mm"))
            out.append(_piece(grp, label, shape, params, grp.nos, flags, t))
        elif grp.role == "tie":
            a, b = W - 2 * c - grp.dia, D - 2 * c - grp.dia
            t.add("Tie size", "a = B − 2c − φ, b = D − 2c − φ", f"{a:g}×{b:g}", B=W, D=D, c=c, phi=grp.dia)
            hc = H - bd
            lo = max(W, D, hc / 6, 450)
            t.add("IS 13920:2016 cl. 8.1 lo", "lo = max(D, B, hc/6, 450)", lo, D=D, B=W, hc=hc)
            length = hc - 2 * s.first_link_offset_mm
            n = _link_count(grp, length, lo - s.first_link_offset_mm, t, flags,
                            "IS 13920 cl. 8.1: special confining ties over lo at both ends")
            if bd and not grp.zones:
                sj = grp.confinement_spacing_mm or grp.spacing_mm
                if sj:
                    nj = math.ceil(round(bd / sj, 9))
                    t.add("Ties through the beam-column joint", "n = ⌈beam depth / s₁⌉", nj, beam_depth=bd, s1=sj)
                    n += nj
            out.extend(_links(grp, a, b, n, flags, t, label))
        else:
            out.append(_custom(grp, label))
    return out


def _mesh(m: MemberSpec, s: BbsSettings) -> list[Piece]:
    """Footing (isolated) and slab panel meshes."""
    g = m.geometry
    c = s.cover(m.member_type)
    D = g["depth"]
    out: list[Piece] = []
    for grp in m.groups:
        t, flags = Trace(), []
        label = grp.description or ROLE_LABEL[grp.role]
        if grp.role == "custom":
            out.append(_custom(grp, label))
            continue
        along_x = grp.role.endswith("_x")
        if m.member_type == "footing":
            run = (g["length"] if along_x else g["width"]) - 2 * c
            across = (g["width"] if along_x else g["length"]) - 2 * c
            t.add("Footing bar run", "run = side − 2c", run, side=run + 2 * c, c=c)
            default_end = "bend" if grp.role.startswith("bottom") else "straight"
        else:
            span = g["span_x"] if along_x else g["span_y"]
            sup = g.get("support_x" if along_x else "support_y") or 0
            across = g["span_y"] if along_x else g["span_x"]
            if grp.role.startswith("top"):
                run = grp.length_mm or (sup - c + s.extra_top_fraction * span)
                t.add("Slab top bar run", "run = given" if grp.length_mm else "run = support − c + k·span",
                      run, support=sup, c=c, k=s.extra_top_fraction, span=span)
            else:
                run = span + 2 * sup - 2 * c
                t.add("Slab bar run", "run = span + 2·support − 2c", run, span=span, support=sup, c=c)
            default_end = "straight"
            short = min(g["span_x"], g["span_y"])
            main = (g["span_x"] == short) if along_x else (g["span_y"] == short)
            if grp.spacing_mm:
                limit = min(3 * D, 300) if main else min(5 * D, 450)
                if grp.spacing_mm > limit:
                    flags.append(flag("spacing_limit", f"IS 456 cl. 26.3.3: {'main' if main else 'distribution'} "
                                      f"bar spacing {grp.spacing_mm:g} mm exceeds {limit:g} mm"))
        if grp.length_mm and not (m.member_type == "slab" and grp.role.startswith("top")):
            run = grp.length_mm
            t.add("Bar run (given)", "run = given length", run)
        if grp.nos is not None:
            nos = grp.nos
        elif grp.spacing_mm:
            nos = count_by_spacing(across, grp.spacing_mm)
            t.add("Bars across the member", "n = ⌈W/s⌉ + 1", nos, W=across, s=grp.spacing_mm)
        else:
            nos = 0
            flags.append(flag("spacing_missing", "Give the bar spacing or number of bars", "error"))
        left = (grp.end_left or default_end) == "bend"
        right = (grp.end_right or default_end) == "bend"
        leg = grp.end_leg_mm if grp.end_leg_mm is not None else D - 2 * c
        if left or right:
            t.add("End bend", "leg = given" if grp.end_leg_mm is not None else "leg = D − 2c", leg, D=D, c=c)
        if grp.alternate_cranked and m.member_type == "slab":
            H = D - 2 * c - grp.dia
            t.add("Crank height", "H = D − top cover − bottom cover − φ", H, D=D, c=c, phi=grp.dia)
            n_crank = math.ceil(nos / 2)
            crank_params = {"A": run, "H": H, "n": 2}
            if left and right:
                crank_params["B"] = leg
            out.append(_piece(grp, f"{label} (cranked, alternate)", "crank", crank_params, n_crank, list(flags), t))
            shape, params = _ends_shape(run, left, right, leg)
            out.append(_piece(grp, f"{label} (straight, alternate)", shape, params, nos - n_crank, flags, t))
        else:
            shape, params = _ends_shape(run, left, right, leg)
            out.append(_piece(grp, label, shape, params, nos, flags, t))
    return out


def _custom(grp: RebarGroup, label: str) -> Piece:
    flags = []
    if not grp.shape or grp.params is None:
        flags.append(flag("shape_missing", "Custom bar needs a shape and its dimensions", "error"))
    t = Trace()
    t.add("Custom bar", "dimensions as entered", grp.shape or "")
    return _piece(grp, label, grp.shape or "straight", grp.params or {"A": 0}, grp.nos, flags, t)


def _piece(grp: RebarGroup, label: str, shape: str, params: dict, nos: int | None, flags: list,
           t: Trace) -> Piece:
    if nos is None:
        flags = flags + [flag("nos_missing", "Number of bars not given", "error")]
        nos = 0
    return Piece(role=grp.role, description=label, shape=shape,
                 params={k: round(float(v), 1) for k, v in params.items()}, dia=grp.dia,
                 nos_per_member=nos, compression_lap=grp.compression_lap, mark=grp.mark,
                 flags=flags, trace=t.to_list(), confidence=grp.confidence,
                 source_fact_id=grp.source_fact_id)


DETAILERS = {"beam": _beam, "column": _column, "footing": _mesh, "slab": _mesh}


def detail(m: MemberSpec, s: BbsSettings) -> list[Piece]:
    m.check()
    fn = DETAILERS.get(m.member_type)
    if fn is None:
        return [_custom(g, g.description or ROLE_LABEL["custom"]) for g in m.groups]
    return fn(m, s)
