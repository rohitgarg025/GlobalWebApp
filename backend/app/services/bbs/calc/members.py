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

from app.services.bbs.calc.rules import Trace, count_by_spacing, development_length, lap_length
from app.services.bbs.calc.settings import BbsSettings

MemberType = Literal["beam", "column", "footing", "raft", "pedestal", "pit", "slab", "wall", "staircase", "other"]

ROLES: dict[str, tuple[str, ...]] = {
    "beam": ("top", "bottom", "extra_top_left", "extra_top_right", "extra_bottom", "side_face", "stirrup",
             "bars", "custom"),
    "column": ("vertical", "tie", "bars", "custom"),
    "footing": ("bottom_x", "bottom_y", "top_x", "top_y", "chair", "bars", "custom"),
    "raft": ("bottom_x", "bottom_y", "top_x", "top_y", "chair", "bars", "custom"),
    "pedestal": ("bottom_x", "bottom_y", "slope_tie", "extra_x", "extra_y", "top_x", "top_y", "top_tie",
                 "bars", "custom"),
    "pit": ("base_bottom_x", "base_bottom_y", "base_top_x", "base_top_y", "outer_vertical", "inner_vertical",
            "ring", "cover_x", "cover_y", "bars", "custom"),
    "slab": ("bottom_x", "bottom_y", "top_x", "top_y", "bars", "custom"),
    "wall": ("vertical", "horizontal", "bars", "custom"),
    "staircase": ("bars", "custom"),
    "other": ("bars", "custom"),
}

GEOMETRY: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    # type: (required keys, optional keys) — all mm
    # a continuous beam is one member over all its spans: clear_span = end support face to face,
    # spans = number of spans, interior_supports = total width of the supports in between
    "beam": (("width", "depth", "clear_span", "support_left", "support_right"), ("spans", "interior_supports")),
    "column": (("width", "depth", "height"), ("beam_depth", "lap_above")),
    "footing": (("length", "width", "depth"), ()),
    "raft": (("length", "width", "depth"), ("area_m2",)),
    # frustum under the raft: plan size at the raft soffit, drop below it, 45° sides
    "pedestal": (("size_x", "size_y", "raft_depth"),
                 ("drop", "slope_run", "slope_rise", "top_height", "top_x", "top_y", "extra_x", "extra_y",
                  "edge_n", "edge_s", "edge_e", "edge_w", "edge_projection", "edge_leg")),
    # box below the raft (lift pit, sump): outer plan of the base, wall height from base bottom
    "pit": (("length", "width", "wall_thickness", "base_thickness", "wall_height"),
            ("depth", "top_cover", "cover_slab_cover")),
    "slab": (("span_x", "span_y", "depth"), ("support_x", "support_y")),
    # wall height: raft top to slab top; base_depth: raft it starts in
    "wall": (("length", "height"), ("thickness", "base_depth", "base_cover", "top_cover")),
    "staircase": ((), ()), "other": ((), ()),
}

ROLE_LABEL = {
    "top": "Top continuous", "bottom": "Bottom continuous", "extra_top_left": "Extra top, left support",
    "extra_top_right": "Extra top, right support", "extra_bottom": "Extra bottom", "side_face": "Side face",
    "stirrup": "Stirrup", "vertical": "Vertical bar", "tie": "Tie", "bottom_x": "Bottom, X direction",
    "bottom_y": "Bottom, Y direction", "top_x": "Top, X direction", "top_y": "Top, Y direction",
    "custom": "Bar", "bars": "Bars", "chair": "Chairs (top mat support)",
    "slope_tie": "Slope tie bars", "extra_x": "Bottom extra, X direction", "extra_y": "Bottom extra, Y direction",
    "top_tie": "Top pedestal side ties", "horizontal": "Horizontal bars",
    "base_bottom_x": "Base bottom, X", "base_bottom_y": "Base bottom, Y", "base_top_x": "Base top, X",
    "base_top_y": "Base top, Y", "outer_vertical": "Outer face verticals", "inner_vertical": "Inner face verticals",
    "ring": "Horizontal rings", "cover_x": "Cover slab, X", "cover_y": "Cover slab, Y",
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
    # the columns of a site BBS row, for drawings that detail bars this way
    end_leg2_mm: float | None = Field(default=None, ge=0)     # second leg (c) when it differs
    faces: int | None = Field(default=None, ge=1)              # layers / faces
    laps: int | None = Field(default=None, ge=0)               # laps given (construction lifts, closing lap)
    perimeter_mm: float | None = Field(default=None, gt=0)     # rings / perimeter verticals
    distribution_mm: float | None = Field(default=None, gt=0)  # length the bars are spread over
    distribution_covers: int | None = Field(default=None, ge=0, le=2)  # covers deducted from it (default 2)
    plus_one: bool | None = None                               # +1 bar (False for closed loops)
    run_covers: int | None = Field(default=None, ge=0, le=2)   # "bars": covers deducted from length_mm
    shape: str | None = None                            # custom bars
    params: dict[str, float] | None = None
    mark: str | None = None
    description: str | None = None
    assumed: str | None = None    # why, when Claude estimated this group instead of reading it
    confidence: float = Field(default=1.0, ge=0, le=1)
    source_fact_id: int | None = None


class MemberSpec(BaseModel):
    member_type: MemberType
    member_code: str
    floor_level: str = ""
    count: int = Field(default=1, ge=1)
    geometry: dict[str, float] = Field(default_factory=dict)
    groups: list[RebarGroup] = Field(default_factory=list)
    assumptions: dict[str, str] = Field(default_factory=dict)  # geometry key → why it was estimated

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
    forced_laps: int | None = None


def flag(code: str, message: str, severity: str = "review") -> dict:
    """severity: error (input must be fixed), review (engineer must resolve), info."""
    return {"code": code, "message": message, "severity": severity}


# ─── shared helpers ────────────────────────────────────────────────────────


def _ends_shape(run: float, left: bool, right: bool, leg: float, leg_right: float | None = None) -> tuple[str, dict]:
    leg_r = leg if leg_right is None else leg_right
    if left and right:
        return "u_bar", {"A": leg, "B": run, "C": leg_r}
    if left or right:
        return "l_bar", {"A": leg if left else leg_r, "B": run}
    return "straight", {"A": run}


def _beam_leg(grp: RebarGroup, s: BbsSettings, D: float, c: float, support: float, t: Trace,
              flags: list, side: str) -> float:
    """End-support anchorage leg of a beam bar (90° bend)."""
    if grp.end_leg_mm is not None:
        t.add(f"End anchorage, {side}", "leg = given", grp.end_leg_mm)
        return grp.end_leg_mm
    if s.beam_end_anchorage == "full_depth":
        leg = D - 2 * c
        t.add(f"End anchorage, {side}", "leg = D − 2c", leg, D=D, c=c)
        return leg
    ld = development_length(grp.dia, s, False, None, "beam")
    need = ld + 10 * grp.dia
    avail = max(support - c, 0)
    leg = max(need - avail, 8 * grp.dia)
    if not support:
        flags.append(flag("support_width", f"{side.title()} support width not given — the whole Ld + 10φ "
                          "anchorage is put in the bent leg; enter the column width"))
    t.add(f"IS 13920 cl. 6.2.5 end anchorage, {side}", "leg = max(Ld + 10φ − (support − c), 8φ)", leg,
          Ld=ld, phi=grp.dia, support=support, c=c)
    return leg


def _spacing_check(flags: list, label: str, spacing: float | None, limit: float, rule: str) -> None:
    if spacing and spacing > limit + 0.01:
        flags.append(flag("link_spacing", f"{label} spacing {spacing:g} mm exceeds {limit:.0f} mm ({rule})"))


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
            leg_l = _beam_leg(grp, s, D, c, sl, t, flags, "left") if left else 0
            leg_r = _beam_leg(grp, s, D, c, sr, t, flags, "right") if right else 0
            shape, params = _ends_shape(r, left, right, leg_l, leg_r)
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
            bent = (outer or "bend") == "bend"
            leg = _beam_leg(grp, s, D, c, sup, t, flags, grp.role.rsplit("_", 1)[1]) if bent else 0
            shape, params = _ends_shape(r, bent, False, leg)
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
            n_spans = max(int(g.get("spans") or 1), 1)
            inner = g.get("interior_supports") or 0
            length = (span - inner) / n_spans - 2 * s.first_link_offset_mm
            zone = 2 * D - s.first_link_offset_mm
            n = _link_count(grp, length, zone, t, flags, "IS 13920 cl. 6.3.5: closer links over 2d at beam ends")
            if n_spans > 1:
                n *= n_spans
                t.add("Continuous beam: links in every span", "n = per span × spans", n, spans=n_spans,
                      span_each=round(length + 2 * s.first_link_offset_mm), interior_supports=inner)
            long_dias = [x.dia for x in m.groups if x.role in ("top", "bottom")]
            d_eff = D - c - grp.dia - (min(long_dias) / 2 if long_dias else 8)
            if not grp.zones:
                db = min(long_dias) if long_dias else None
                if s.code_edition == "IS13920:1993":
                    lim_end = max(min(d_eff / 4, 8 * db if db else d_eff / 4), 100)
                    rule = "IS 13920:1993 cl. 6.3.5: d/4, 8 × smallest bar, need not be < 100 mm"
                else:
                    lim_end = min(d_eff / 4, 6 * db if db else 100, 100)
                    rule = "IS 13920:2016 cl. 6.3.5: d/4, 6 × smallest bar, 100 mm"
                _spacing_check(flags, "End-zone link", grp.confinement_spacing_mm, lim_end, rule)
                _spacing_check(flags, "Link", grp.spacing_mm, d_eff / 2, "IS 13920 cl. 6.3.5: d/2")
            out.extend(_links(grp, a, b, n, flags, t, label))
        else:
            out.extend(_generic(m, grp, s, label))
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
                lap = lap_length(grp.dia, s, grp.compression_lap, t, "column")
                L = H + lap
                t.add("Column bar to next floor", "L = storey height + lap", L, H=H, lap=lap)
                shape, params = "straight", {"A": round(L, 1)}
            else:
                if grp.end_leg_mm is not None:
                    leg = grp.end_leg_mm
                    t.add("Top storey: bend into slab/beam", "run = H − c, leg = given", leg, H=H, c=c)
                else:
                    ld = development_length(grp.dia, s, False, None, "column")
                    leg = max(ld - max(bd - c, 0), 12 * grp.dia)
                    if not bd:
                        flags.append(flag("beam_depth", "Top storey: depth of the roof beam/slab not given — the "
                                          "whole Ld is put in the bent leg"))
                    t.add("Top storey: anchor Ld into the roof beam/slab (IS 456 cl. 26.2)",
                          "run = H − c, leg = max(Ld − (beam depth − c), 12φ)", leg, H=H, c=c, Ld=ld,
                          beam_depth=bd, phi=grp.dia)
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
            verts = [x.dia for x in m.groups if x.role == "vertical"]
            if not grp.zones:
                if s.code_edition == "IS13920:1993":
                    lim = max(min(min(W, D) / 4, 100), 75)
                    rule = "IS 13920:1993 cl. 7.4.6: B/4, 100 mm, need not be < 75 mm"
                else:
                    lim = min(min(W, D) / 4, 6 * min(verts) if verts else 100, 100)
                    rule = "IS 13920:2016 cl. 8.3: B/4, 6 × smallest bar, 100 mm"
                _spacing_check(flags, "Confining tie", grp.confinement_spacing_mm, lim, rule)
                if verts:
                    _spacing_check(flags, "Tie", grp.spacing_mm, min(min(W, D), 16 * min(verts), 300),
                                   "IS 456 cl. 26.5.3.2: least dimension, 16φ, 300 mm")
            out.extend(_links(grp, a, b, n, flags, t, label))
        else:
            out.extend(_generic(m, grp, s, label))
    return out


def _mesh(m: MemberSpec, s: BbsSettings) -> list[Piece]:
    """Footing, raft and slab panel meshes."""
    g = m.geometry
    c = s.cover(m.member_type)
    D = g["depth"]
    mesh_dias = [x.dia for x in m.groups if x.role.startswith(("bottom", "top"))]
    auto_chair = (m.member_type in ("raft", "footing") and s.auto_chairs and D >= 300
                  and any(x.role.startswith("top") for x in m.groups)
                  and not any(x.role == "chair" for x in m.groups))
    out: list[Piece] = []
    for grp in m.groups:
        t, flags = Trace(), []
        label = grp.description or ROLE_LABEL[grp.role]
        if grp.role in ("custom", "bars"):
            out.extend(_generic(m, grp, s, label))
            continue
        if grp.role == "chair":
            out.append(_chairs(m, grp, s, mesh_dias))
            continue
        along_x = grp.role.endswith("_x")
        if m.member_type in ("footing", "raft"):
            run = (g["length"] if along_x else g["width"]) - 2 * c
            across = g["width"] if along_x else g["length"]
            t.add("Footing bar run", "run = side − 2c", run, side=run + 2 * c, c=c)
            default_end = "bend" if grp.role.startswith("bottom") else "straight"
            covers = 2
        else:
            covers = 0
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
        nos = _spread(grp, across, c, t, flags, default_covers=covers)
        left = (grp.end_left or default_end) == "bend"
        right = (grp.end_right or default_end) == "bend"
        if grp.end_leg_mm is not None:
            leg, how = grp.end_leg_mm, "leg = given"
        elif m.member_type in ("footing", "raft") and s.mesh_end_leg_mm is not None:
            leg, how = s.mesh_end_leg_mm, "leg = project mesh end leg"
        else:
            leg, how = D - 2 * c, "leg = D − 2c"
        if left or right:
            t.add("End bend", how, leg, D=D, c=c)
        if m.member_type == "slab" and grp.dia > D / 8:
            flags.append(flag("slab_dia", f"IS 456 cl. 26.5.2.2: slab bars shouldn't exceed D/8 = {D / 8:.0f} mm"))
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
    if auto_chair:
        out.append(_chairs(m, None, s, mesh_dias))
    return out


# ─── counting and general bars (the columns of a site BBS row) ─────────────


def _spread(grp: RebarGroup, default_len: float, cover: float, t: Trace, flags: list, *,
            default_faces: int = 1, default_covers: int = 2, default_plus: bool = True) -> int:
    """Bars in a group: given nos per face, or spacing over a length less covers (+1)."""
    faces = grp.faces or default_faces
    if grp.nos is not None:
        if faces > 1:
            t.add("Bars given", "n = nos × faces", grp.nos * faces, nos=grp.nos, faces=faces)
        return grp.nos * faces
    if not grp.spacing_mm:
        flags.append(flag("spacing_missing", "Give the bar spacing or number of bars", "error"))
        return 0
    L = grp.distribution_mm or default_len
    if not L:
        flags.append(flag("distribution_missing", "Length the bars are spread over is not known", "error"))
        return 0
    k = default_covers if grp.distribution_covers is None else grp.distribution_covers
    plus = default_plus if grp.plus_one is None else grp.plus_one
    n = math.ceil(round((L - k * cover) / grp.spacing_mm, 9)) + (1 if plus else 0)
    t.add("Bars at spacing", f"n = (⌈(W − {k}c)/s⌉{' + 1' if plus else ''}) × faces", n * faces,
          W=L, c=cover, s=grp.spacing_mm, faces=faces)
    return n * faces


def _legs_shape(run: float, b: float | None, c: float | None) -> tuple[str, dict]:
    if b and c:
        return "u_bar", {"A": b, "B": run, "C": c}
    if b or c:
        return "l_bar", {"A": b or c, "B": run}
    return "straight", {"A": run}


def _bars(m: MemberSpec, grp: RebarGroup, s: BbsSettings, label: str) -> list[Piece]:
    """General bars: drawn length (less covers), legs, spacing over a width — like a site BBS row."""
    cover, t, flags = s.cover(m.member_type), Trace(), []
    if grp.shape and grp.params is not None:
        shape, params = grp.shape, dict(grp.params)
        t.add("Bars as drawn", "shape and dimensions as on the drawing", grp.shape)
    elif grp.shape == "ring" and grp.perimeter_mm:
        shape, params = "ring", {"A": grp.perimeter_mm}
        t.add("Ring", "a = perimeter", grp.perimeter_mm)
    else:
        if not grp.length_mm:
            flags.append(flag("length_missing", "Bar length not given", "error"))
        k = grp.run_covers or 0
        run = (grp.length_mm or 0) - k * cover
        t.add("Bar run", f"a = length − {k}c", run, length=grp.length_mm, c=cover)
        shape, params = _legs_shape(run, grp.end_leg_mm, grp.end_leg2_mm)
    nos = _spread(grp, grp.distribution_mm or 0, cover, t, flags)
    p = _piece(grp, label, shape, params, nos, flags, t)
    if shape == "ring" and p.forced_laps is None:
        p.forced_laps = 1
    return [p]


def _generic(m: MemberSpec, grp: RebarGroup, s: BbsSettings, label: str) -> list[Piece]:
    return _bars(m, grp, s, label) if grp.role == "bars" else [_custom(grp, label)]


def _anchorage(dia: float, s: BbsSettings, member_type: str, t: Trace) -> float:
    """Straight anchorage Ld: the drawing's Ld / lap factor where one is given, else IS 456 Ld."""
    if s.lap_rule.mode in ("table", "flat"):
        return lap_length(dia, s, False, t, member_type)
    return development_length(dia, s, False, t, member_type)


# ─── pedestals (raft drops) ────────────────────────────────────────────────


def _pedestal(m: MemberSpec, s: BbsSettings) -> list[Piece]:
    """Raft pedestal: a frustum below the raft (size at the soffit, drop, 45° sides, flat bottom)
    and / or a top pedestal above it. A side on the raft edge has no slope: the flat runs out to
    the edge (plus the raft projection) and the bar turns up instead."""
    g, c = m.geometry, s.cover("pedestal")
    D = g["raft_depth"]
    drop = g.get("drop") or 0
    run = g.get("slope_run") if g.get("slope_run") is not None else drop
    proj = g.get("edge_projection") or 0
    en, es, ee, ew = (int(g.get(k) or 0) for k in ("edge_n", "edge_s", "edge_e", "edge_w"))
    sx, sy = g["size_x"], g["size_y"]
    has_drop = drop > 0
    core_x, core_y = (sx - 2 * run, sy - 2 * run) if has_drop else (sx, sy)
    flat_x = core_x + (run + proj) * (ee + ew) if has_drop else sx
    flat_y = core_y + (run + proj) * (en + es) if has_drop else sy
    top_x, top_y = g.get("top_x") or core_x, g.get("top_y") or core_y
    ex_x, ex_y = g.get("extra_x") or core_x, g.get("extra_y") or core_y
    top_h = g.get("top_height") or 0
    out: list[Piece] = []
    for grp in m.groups:
        t, flags = Trace(), []
        label = grp.description or ROLE_LABEL[grp.role]
        if grp.role in ("bottom_x", "bottom_y"):
            if not has_drop:
                flags.append(flag("no_drop", "Pedestal bottom bars need a drop below the raft", "error"))
            along_x = grp.role.endswith("_x")
            flat, across = (flat_x, flat_y) if along_x else (flat_y, flat_x)
            edges = (ee + ew) if along_x else (en + es)
            sloped = 2 - edges
            a = flat - 2 * c
            rise = g.get("slope_rise") or (drop + D - 2 * c - grp.dia)
            slope = round(rise * math.sqrt(2))
            ld = _anchorage(grp.dia, s, "pedestal", t)
            b = sloped * (slope + ld)
            leg = grp.end_leg_mm if grp.end_leg_mm is not None else (g.get("edge_leg") or drop + D - 2 * c)
            cc = edges * leg
            t.add("Pedestal bar", "a = flat − 2c; b = sloped ends × (rise·√2 + Ld); c = edge ends × up-leg",
                  a, flat=flat, c=c, sloped_ends=sloped, rise=rise, slope=slope, Ld=ld, edge_ends=edges, leg=leg)
            params = {"A": a, "B": b, "C": cc, "N90": edges, "N45": 2 * sloped}
            nos = _spread(grp, across, c, t, flags)
            out.append(_piece(grp, label, "bent", params, nos, flags, t))
        elif grp.role == "slope_tie":
            faces = 4 - (en + es + ee + ew)
            a = (top_x + top_y) / 2 + run - 2 * c
            leg = grp.end_leg_mm if grp.end_leg_mm is not None else s.tie_leg_mm
            t.add("Slope ties", "a = mean top size + run − 2c, on each sloped face", a, faces=faces, run=run, c=c)
            per_face = grp.nos if grp.nos is not None else 3
            if grp.nos is None:
                flags.append(flag("tie_count", "Ties per sloped face not given — 3 taken (site practice)", "info"))
            out.append(_piece(grp, label, "u_bar", {"A": leg, "B": a, "C": leg}, per_face * faces, flags, t))
        elif grp.role in ("extra_x", "extra_y"):
            along_x = grp.role.endswith("_x")
            L, W = (ex_x, ex_y) if along_x else (ex_y, ex_x)
            a = grp.length_mm or L - 2 * c
            t.add("Bottom extra", "a = zone − 2c", a, zone=L, c=c)
            nos = _spread(grp, W, c, t, flags)
            out.append(_piece(grp, label, "straight", {"A": a}, nos, flags, t))
        elif grp.role in ("top_x", "top_y"):
            if not top_h:
                flags.append(flag("top_height", "Top pedestal height not given", "error"))
            along_x = grp.role.endswith("_x")
            L, W = (top_x, top_y) if along_x else (top_y, top_x)
            a = L - 2 * c
            leg = grp.end_leg_mm if grp.end_leg_mm is not None else top_h + D - 2 * c
            t.add("Top pedestal U-bar", "a = top size − 2c; legs to the raft bottom = top height + D − 2c",
                  a, top=L, leg=leg, top_height=top_h, D=D, c=c)
            nos = _spread(grp, W, c, t, flags)
            out.append(_piece(grp, label, "u_bar", {"A": leg, "B": a, "C": leg}, nos, flags, t))
        elif grp.role == "top_tie":
            a = (top_x + top_y) / 2 - 2 * c
            t.add("Top pedestal side ties", "a = mean top size − 2c", a, c=c)
            nos = grp.nos if grp.nos is not None else 4
            if grp.nos is None:
                flags.append(flag("tie_count", "Side ties not given — 2 per face taken (site practice)", "info"))
            out.append(_piece(grp, label, "straight", {"A": a}, nos * (grp.faces or 1), flags, t))
        else:
            out.extend(_generic(m, grp, s, label))
    return out


# ─── walls ─────────────────────────────────────────────────────────────────


def _wall(m: MemberSpec, s: BbsSettings) -> list[Piece]:
    """RC / basement wall of a running length: verticals from the raft to the slab above (lapped
    at each construction lift), horizontals anchored into the return walls at both ends."""
    g, c = m.geometry, s.cover("wall")
    L, H = g["length"], g["height"]
    base = g.get("base_depth") or 0
    base_cover = g.get("base_cover") if g.get("base_cover") is not None else s.cover("raft")
    top_cover = g.get("top_cover") if g.get("top_cover") is not None else s.cover("slab")
    out: list[Piece] = []
    for grp in m.groups:
        t, flags = Trace(), []
        label = grp.description or ROLE_LABEL[grp.role]
        if grp.role == "vertical":
            a = grp.length_mm or H + base - (base_cover if base else 0) - top_cover
            t.add("Wall vertical", "a = height + embedment in raft − raft cover − top cover", a, H=H, base=base,
                  base_cover=base_cover, top_cover=top_cover)
            b = grp.end_leg_mm if grp.end_leg_mm is not None else s.wall_leg_mm
            cc = grp.end_leg2_mm if grp.end_leg2_mm is not None else s.wall_leg_mm
            shape, params = _legs_shape(a, b, cc)
            nos = _spread(grp, L, c, t, flags, default_faces=2)
            out.append(_piece(grp, label, shape, params, nos, flags, t))
        elif grp.role == "horizontal":
            a = grp.length_mm or L - 2 * c
            t.add("Wall horizontal", "a = length − 2c", a, L=L, c=c)
            if grp.end_leg_mm is None:
                leg = _anchorage(grp.dia, s, "wall", t)
                t.add("Anchorage into return walls", "leg = Ld at each end", leg)
            else:
                leg = grp.end_leg_mm
            leg2 = grp.end_leg2_mm if grp.end_leg2_mm is not None else leg
            shape, params = _legs_shape(a, leg, leg2)
            nos = _spread(grp, H, c, t, flags, default_faces=2)
            out.append(_piece(grp, label, shape, params, nos, flags, t))
        else:
            out.extend(_generic(m, grp, s, label))
    return out


# ─── pits and sumps ────────────────────────────────────────────────────────


def _pit(m: MemberSpec, s: BbsSettings) -> list[Piece]:
    """Lift pit / sump: base mat (U-bars with legs through the base), wall verticals around the
    perimeter (closed loop, no +1), horizontal rings with one closing lap, optional cover slab."""
    g, c = m.geometry, s.cover("pit")
    Lo, Wo, tw, tb = g["length"], g["width"], g["wall_thickness"], g["base_thickness"]
    Hw = g["wall_height"]
    top_cover = g.get("top_cover") if g.get("top_cover") is not None else c
    depth = g.get("depth") or (Hw - tb)
    cs_cover = g.get("cover_slab_cover") if g.get("cover_slab_cover") is not None else s.cover("slab")
    centre_perimeter = 2 * ((Lo - tw) + (Wo - tw))
    outer_perimeter = 2 * (Lo + Wo)
    out: list[Piece] = []
    for grp in m.groups:
        t, flags = Trace(), []
        label = grp.description or ROLE_LABEL[grp.role]
        r = grp.role
        if r.startswith("base_"):
            along_x = r.endswith("_x")
            span, across = (Lo, Wo) if along_x else (Wo, Lo)
            a = span - 2 * c
            leg = grp.end_leg_mm if grp.end_leg_mm is not None else tb - 2 * c
            t.add("Pit base bar", "a = base − 2c; legs = base thickness − 2c", a, base=span, c=c, leg=leg)
            nos = _spread(grp, across, c, t, flags)
            out.append(_piece(grp, label, "u_bar", {"A": leg, "B": a, "C": leg}, nos, flags, t))
        elif r in ("outer_vertical", "inner_vertical"):
            a = grp.length_mm or Hw - c - top_cover
            t.add("Pit wall vertical", "a = wall height − bottom cover − top cover", a, Hw=Hw, c=c,
                  top_cover=top_cover)
            if r == "outer_vertical":
                per = grp.perimeter_mm or outer_perimeter
                b = grp.end_leg_mm if grp.end_leg_mm is not None else tb - 2 * c
                cc = grp.end_leg2_mm
            else:
                per = grp.perimeter_mm or centre_perimeter
                b = grp.end_leg_mm if grp.end_leg_mm is not None else s.wall_leg_mm
                cc = grp.end_leg2_mm
            shape, params = _legs_shape(a, b, cc)
            t.add("Perimeter", "closed loop, no +1 bar", per)
            grp2 = grp.model_copy(update={"distribution_mm": grp.distribution_mm or per})
            nos = _spread(grp2, per, c, t, flags, default_covers=0, default_plus=False)
            out.append(_piece(grp, label, shape, params, nos, flags, t))
        elif r == "ring":
            per = grp.perimeter_mm or centre_perimeter
            t.add("Ring", "a = perimeter (centre line unless given); one closing lap", per)
            nos = _spread(grp, depth, c, t, flags)
            p = _piece(grp, label, "ring", {"A": per}, nos, flags, t)
            if p.forced_laps is None:
                p.forced_laps = 1
            out.append(p)
        elif r in ("cover_x", "cover_y"):
            along_x = r.endswith("_x")
            span, across = (Lo, Wo) if along_x else (Wo, Lo)
            a = span - 2 * cs_cover
            t.add("Cover slab bar", "a = slab − 2c", a, slab=span, c=cs_cover)
            nos = _spread(grp, across, cs_cover, t, flags)
            out.append(_piece(grp, label, "straight", {"A": a}, nos, flags, t))
        else:
            out.extend(_generic(m, grp, s, label))
    return out


def _chairs(m: MemberSpec, grp: RebarGroup | None, s: BbsSettings, mesh_dias: list[int]) -> Piece:
    g, c = m.geometry, s.cover(m.member_type)
    t, flags = Trace(), []
    area = g.get("area_m2") or g["length"] * g["width"] / 1e6
    sp = (grp.spacing_mm if grp and grp.spacing_mm else s.chair_spacing_mm) / 1000
    nos = grp.nos if grp and grp.nos is not None else math.ceil(round(area / (sp * sp), 9))
    t.add("Chairs", "n = ⌈area / spacing²⌉", nos, area_m2=round(area, 2), spacing_m=sp)
    dia = grp.dia if grp else s.chair_dia
    L = (grp.length_mm if grp else None) or s.chair_length_mm
    if L:
        params = {"L": L}
    else:
        H = g["depth"] - 2 * c - 2 * (max(mesh_dias) if mesh_dias else 16)
        params = {"A": 300, "H": H, "B": 150}
        t.add("Chair size", "height = D − 2c − 2 × mesh bar; top 300, feet 150", H, D=g["depth"], c=c)
    if grp is None:
        flags.append(flag("auto_chairs", "Chairs added for the top mat (site practice, not on the drawing) — "
                          "delete if billed separately", "info"))
        grp = RebarGroup(role="chair", dia=dia, description=ROLE_LABEL["chair"])
    return _piece(grp, grp.description or ROLE_LABEL["chair"], "chair", params, nos, flags, t)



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
                 source_fact_id=grp.source_fact_id, forced_laps=grp.laps)


DETAILERS = {"beam": _beam, "column": _column, "footing": _mesh, "raft": _mesh, "slab": _mesh,
             "pedestal": _pedestal, "wall": _wall, "pit": _pit}


def detail(m: MemberSpec, s: BbsSettings) -> list[Piece]:
    m.check()
    fn = DETAILERS.get(m.member_type)
    if fn is None:
        pieces = [p for g in m.groups for p in _generic(m, g, s, g.description or ROLE_LABEL[g.role])]
    else:
        pieces = fn(m, s)
    # rows built on estimated values are flagged for the engineer to check
    by_fact = {g.source_fact_id: g.assumed for g in m.groups if g.assumed and g.source_fact_id is not None}
    by_role = {g.role: g.assumed for g in m.groups if g.assumed and g.source_fact_id is None}
    geo = "; ".join(f"{k} = {m.geometry.get(k, 0):g} mm ({b})" for k, b in m.assumptions.items()
                    if k in m.geometry)
    for p in pieces:
        basis = by_fact.get(p.source_fact_id) if p.source_fact_id is not None else by_role.get(p.role)
        if basis:
            p.flags = p.flags + [flag("assumed", f"Estimated, not read from the drawing: {basis}")]
        if geo:
            p.flags = p.flags + [flag("assumed_geometry", f"Member size estimated: {geo}")]
    return pieces
