"""Slab steel from panel geometry, the way a billing engineer counts it.

Order of precedence for every value: the drawing, then Indian Standards, then an assumption.
- Bars drawn on the plan: lengths as drawn (the drawing's written dimensions agree with its geometry),
  45 deg cranks + 0.42 x crank height and bend deductions per SP 34.
- Number of bars: clear width across the panel / spacing + 1. Alternate bars drawn as a pair share it.
- Panels of the same slab type without drawn bars: the type's bars, length changed by the span
  difference, counted on their own width.
- T/B meshes: each drawn layer counted across the mesh's extent; same-type panels get the mesh.
- Distribution bars at top (dia from the drawing note, spacing IS 456 minimum steel) under every
  top run, from beam face to crank.
- A slab type with no bars anywhere on the sheet: IS 456 minimum steel both ways (flagged).
"""
from __future__ import annotations

import math

from shapely.geometry import LineString, Point

from .. import is_code
from ..conventions import Conventions
from ..dxf.panels import Bar, Panel, SlabPlan
from ..models import BBSMember, BBSRow, ReviewItem
from .common import m

SUPPORT_EMBED = 150      # typical detail: bottom bars 150 into the support (MG Hotel "150mm Typ.")


def _chord(poly, pt, direction: str) -> float:
    big = 1e7
    x, y = pt
    ln = LineString([(x - big, y), (x + big, y)]) if direction == "X" else LineString([(x, y - big), (x, y + big)])
    inter = poly.intersection(ln)
    parts = [g for g in getattr(inter, "geoms", [inter]) if g.length > 0]
    for g in parts:
        if g.distance(Point(pt)) < 1:
            return g.length
    return max((g.length for g in parts), default=0.0)


def count(width: float, spacing: float) -> int:
    """Clear width / spacing + 1 (the division rounded up)."""
    if width <= 0 or spacing <= 0:
        return 0
    return math.ceil(width / spacing - 1e-6) + 1


class _Ctx:
    def __init__(self, plan: SlabPlan, conv: Conventions, fck: int | None, fy: int | None, cover: tuple[float, str, str]):
        self.plan, self.conv = plan, conv
        self.cover, self.cover_basis, self.cover_src = cover
        self.fck, self.fy = fck or 25, fy or 500
        self.ld_d, self.ld_basis = is_code.ld_d(self.fck, self.fy, conv.ld_rounding)
        self.grade_src = "drawing" if fck and fy else "IS"

    def is_edge(self, p, vec) -> bool:
        """No panel within 600 beyond this bar end: it stops at the slab's outer edge (end support)."""
        L = math.hypot(*vec) or 1
        probe = (p[0] + vec[0] / L * 600, p[1] + vec[1] / L * 600)
        return self.plan.panel_at(probe) is None

    def length(self, b: Bar, t: float) -> tuple[float, list[str], int]:
        """Cut length of a drawn bar (mm), basis notes, number of end legs."""
        d = b.dia or 10
        h = t - 2 * self.cover - d                       # crank height
        L = sum(math.dist(a, c) for a, c, _ in b.straight())
        notes = []
        for a, c in b.cranks():
            proj = abs(c[0] - a[0]) if b.dir == "X" else abs(c[1] - a[1])
            L += proj + is_code.CRANK_FACTOR * h
        if b.cranks():
            notes.append(f"crank +0.42x{h:.0f} (SP 34)")
        legs = sum(1 for p, vec, top in b.ends() if top and self.is_edge(p, vec))
        if legs:                                        # typical detail: Ld at end support, bent down
            L += legs * (t - 2 * self.cover)
            notes.append(f"{legs} end leg(s) {t - 2 * self.cover:.0f} at slab edge")
        ded = (2 * len(b.cranks()) * is_code.bend_deduction(45)[0] + legs * is_code.bend_deduction(90)[0]) * d
        L -= ded
        if ded:
            notes.append(f"bend deductions -{ded:.0f} (SP 34)")
        return L, notes, legs


def _shape(b: Bar) -> str:
    n = len(b.cranks())
    if b.dir == "D":
        return "top diagonal" if b.all_top() else "diagonal"
    if n:
        return f"cranked ({n} crank{'s' if n > 1 else ''})"
    return "straight top" if b.all_top() else "straight bottom"


def slab_panel_members(plan: SlabPlan, conv: Conventions, sheet_id: str, fck: int | None, fy: int | None,
                       cover_note_mm: float | None = None, user_cover: float | None = None,
                       ) -> tuple[list[BBSMember], list[ReviewItem]]:
    rv: list[ReviewItem] = []
    if user_cover is not None:
        cover = (user_cover, f"cover {user_cover:g} (user setting)", "assumption")
    elif cover_note_mm:
        cover = (cover_note_mm, f"cover {cover_note_mm:g} (drawing note)", "drawing")
    else:
        c, bas = is_code.slab_cover()
        cover = (c, bas, "IS")
    cx = _Ctx(plan, conv, fck, fy, cover)
    rows_of: dict[int, list[BBSRow]] = {}
    panels = {p.no: p for p in plan.panels}

    def add(p: Panel, row: BBSRow):
        rows_of.setdefault(p.no, []).append(row)

    def thick(p: Panel) -> tuple[float, str]:
        if p.thickness:
            return p.thickness, "drawing"
        return conv.slab_thickness_mm, "assumption"

    # ---- drawn bars by panel and direction
    drawn: dict[int, dict[str, list[Bar]]] = {}
    extra_members: list[BBSMember] = []
    for b in plan.bars:
        if b.dia is None:
            rv.append(ReviewItem(element="slab", ref=sheet_id, text=f"A slab bar on the plan has no callout (near "
                                 f"{b.bottom_mid()[0]:.0f}, {b.bottom_mid()[1]:.0f}) - not taken off"))
            continue
        if b.dir == "D":
            continue
        p = plan.panel_at(b.bottom_mid())
        if p is None:
            rv.append(ReviewItem(element="slab", ref=sheet_id, text=f"{b.callout}: bar not inside any panel - not taken off"))
            continue
        drawn.setdefault(p.no, {}).setdefault(b.dir, []).append(b)

    diag = [b for b in plan.bars if b.dir == "D" and b.dia]
    if diag:
        rows = []
        for b in diag:
            L, notes, _ = cx.length(b, 150)
            rows.append(BBSRow(desc=f"{_shape(b)} ({b.callout})", nbar=b.count or 1, dia=b.dia, cut_m=m(L),
                               basis="drawn length; " + "; ".join(notes)))
        extra_members.append(BBSMember(element="slab", item="Corner / opening bars", description="bars drawn on the plan",
                                       sheet_id=sheet_id, rows=rows))

    reps: dict[tuple[str, str], tuple[Panel, list[Bar]]] = {}
    for no, dd in drawn.items():
        for d, bs in dd.items():
            if panels[no].tag and not any(b.tb for b in bs):
                reps.setdefault((panels[no].tag, d), (panels[no], bs))

    # ---- T/B meshes: extent of all mesh bars; panels mostly inside it are covered
    mesh = [b for b in plan.bars if b.tb and b.dia]
    mesh_box = None
    covered: set[int] = set()
    if mesh:
        from shapely.geometry import box as sbox
        xs = [c for b in mesh for c in (b.geom.bounds[0], b.geom.bounds[2])]
        ys = [c for b in mesh for c in (b.geom.bounds[1], b.geom.bounds[3])]
        mesh_box = sbox(min(xs), min(ys), max(xs), max(ys))
        covered = {p.no for p in plan.panels if p.poly.intersection(mesh_box).area > 0.5 * p.poly.area}
    mesh_tags = {panels[n].tag for n in covered if panels[n].tag}

    def emit_mesh(p: Panel, bs: list[Bar], own: bool):
        t, tsrc = thick(p)
        c = p.poly.representative_point().coords[0]
        for b in bs:
            other = "Y" if b.dir == "X" else "X"
            layer = "top" if b.all_top() else "bottom"
            L, notes, _ = cx.length(b, t)
            if own:
                cross = [q for q in mesh if q.dir == other and q.geom.intersects(b.geom.buffer(200))]
                width = max((q.geom.length for q in cross), default=_chord(p.poly, b.bottom_mid(), other))
                basis = f"spread {width:.0f} = crossing mesh bar; " + "; ".join(notes)
                src = "drawing"
            else:
                ext = (mesh_box.bounds[2] - mesh_box.bounds[0]) if b.dir == "X" else (mesh_box.bounds[3] - mesh_box.bounds[1])
                L = _chord(p.poly, c, b.dir) + max(0.0, L - ext)
                width = _chord(p.poly, c, other)
                basis = f"same type {p.tag} as the drawn mesh; clear width {width:.0f}"
                src = "drawing"
            add(p, BBSRow(desc=f"{b.dir}-dir {layer} mesh ({b.callout})", nbar=count(width - 2 * cx.cover if own else width, b.spacing),
                          dia=b.dia, cut_m=m(L), source=src if tsrc == "drawing" else "assumption", basis=basis))

    def emit_drawn(p: Panel, d: str, bs: list[Bar], rep: Panel | None):
        t, tsrc = thick(p)
        other = "Y" if d == "X" else "X"
        c = p.poly.representative_point().coords[0]
        done = set()
        for b in bs:
            if id(b) in done:
                continue
            group = [q for q in b.mates if q.dir == d] or [b]
            done.update(id(q) for q in group)
            if rep is None:
                width = _chord(p.poly, b.bottom_mid(), other)
                dspan = 0.0
            else:
                width = _chord(p.poly, c, other)
                dspan = _chord(p.poly, c, d) - _chord(rep.poly, b.bottom_mid(), d)
            n = count(width, b.spacing)
            for i, q in enumerate(group):
                share = n // len(group) + (1 if i < n % len(group) else 0)
                L, notes, legs = cx.length(q, t)
                L += dspan
                basis = f"clear width {width:.0f}/{q.spacing}+1 = {n}" + (f", alternate bars ({len(group)} types)" if len(group) > 1 else "")
                if rep is not None:
                    basis += f"; bars of {p.tag} drawn in panel {rep.no}, length {dspan:+.0f} for this span"
                if notes:
                    basis += "; " + "; ".join(notes)
                src = "drawing"
                if tsrc != "drawing":
                    src = "assumption"
                    basis += f"; thickness {t:g} assumed"
                elif legs and cx.cover_src != "drawing":       # cover sets the leg length (cranks change by a few mm only)
                    src = cx.cover_src
                    basis += f"; {cx.cover_basis}"
                add(p, BBSRow(desc=f"{d}-dir {_shape(q)} ({q.callout})", nbar=share, dia=q.dia, cut_m=m(L),
                              source=src, basis=basis))

    def emit_is_min(p: Panel):
        t, tsrc = thick(p)
        dia = min((b.dia for b in plan.bars if b.dia), default=8)
        s, bas = is_code.min_steel_spacing(dia, t, cx.fy)
        c = p.poly.representative_point().coords[0]
        for d in ("X", "Y"):
            other = "Y" if d == "X" else "X"
            span, width = _chord(p.poly, c, d), _chord(p.poly, c, other)
            add(p, BBSRow(desc=f"{d}-dir straight bottom {dia}@{s} (IS minimum)", nbar=count(width, s), dia=dia,
                          cut_m=m(span + 2 * SUPPORT_EMBED), source="IS",
                          basis=f"no bars for type {p.tag} on the drawing; {bas}; +{SUPPORT_EMBED} into each support (typical detail)"))
        rv.append(ReviewItem(element="slab", severity="check", ref=sheet_id,
                             text=f"Panel {p.no} ({p.tag}/{t:g}): no bars drawn for type {p.tag} - IS 456 minimum steel used. Check with the designer."))

    # distribution bars at top under top runs (drawn bars only; same-type panels copy their type's)
    dist_rows: dict[int, list[tuple[str, float]]] = {}
    for b in plan.bars:
        if not b.dia or b.dir == "D" or b.tb:
            continue
        for a, c2, top in b.straight():
            if not top:
                continue
            seg = LineString([a, c2])
            for p in plan.panels:
                inter = p.poly.intersection(seg)
                if inter.length > 100:
                    dist_rows.setdefault(p.no, []).append((b.dir, inter.length))

    def emit_dist(p: Panel, zones: list[tuple[str, float]], note: str):
        if not zones:
            return
        t, _ = thick(p)
        dia = plan.distribution_dia
        dsrc = "drawing" if dia else "IS"
        dia = dia or 8
        s, bas = is_code.min_steel_spacing(dia, t, cx.fy)
        c = p.poly.representative_point().coords[0]
        for d in ("X", "Y"):
            zs = [z for dd, z in zones if dd == d]
            if not zs:
                continue
            other = "Y" if d == "X" else "X"
            n = sum(max(2, count(z, s)) for z in zs)                 # min. two bars per run (drawing note)
            L = _chord(p.poly, c, other) + 2 * SUPPORT_EMBED
            add(p, BBSRow(desc=f"distribution at top, {other}-dir, {dia}@{s} under {len(zs)} top run(s)", nbar=n, dia=dia,
                          cut_m=m(L), source="IS",
                          basis=("dia from drawing note; " if dsrc == "drawing" else "") + bas
                          + f"; runs {', '.join(f'{z:.0f}' for z in zs)}; min 2 bars each{note}"))

    for p in plan.panels:
        dd = drawn.get(p.no, {})
        if p.no in covered and not dd:
            continue
        for d in ("X", "Y"):
            if d in dd and any(b.tb for b in dd[d]):
                emit_mesh(p, dd[d], own=True)
            elif d in dd:
                emit_drawn(p, d, dd[d], None)
            elif p.tag and (p.tag, d) in reps:
                emit_drawn(p, d, reps[(p.tag, d)][1], reps[(p.tag, d)][0])
        if not dd and p.tag in mesh_tags:
            emit_mesh(p, mesh, own=False)
        elif not dd and p.tag and not any((p.tag, d) in reps for d in ("X", "Y")):
            emit_is_min(p)
        elif p.tag and dd and any(d not in dd for d in ("X", "Y")) and not any(b.tb for v in dd.values() for b in v):
            miss = [d for d in ("X", "Y") if d not in dd and (p.tag, d) not in reps]
            for d in miss:
                rv.append(ReviewItem(element="slab", ref=sheet_id, text=f"Panel {p.no} ({p.tag}): {d}-direction bars are drawn "
                                     "without a callout or not at all - not taken off"))
        # distribution
        if p.no in dist_rows:
            emit_dist(p, dist_rows[p.no], "")
        elif p.tag and not dd:
            rep_nos = {reps[(p.tag, d)][0].no for d in ("X", "Y") if (p.tag, d) in reps}
            for rn in rep_nos:
                emit_dist(p, dist_rows.get(rn, []), f"; top runs as in panel {rn} (same type)")
        if not p.tag and not dd and p.no not in covered:
            c = p.poly.representative_point()
            rv.append(ReviewItem(element="slab", severity="info", ref=sheet_id,
                                 text=f"Panel {p.no} ({p.poly.area / 1e6:.1f} m2, near {c.x:.0f}, {c.y:.0f}): no slab tag and no bars "
                                      "(stair, lift, shaft, or a strip detailed in a section) - not taken off"))
    for u in plan.unpaired_callouts:            # callouts in section details beside the plan are read elsewhere
        rv.append(ReviewItem(element="slab", ref=sheet_id, text=f"Slab callout '{u}' points at no bar - not taken off"))
    rv.append(ReviewItem(element="slab", severity="info", ref=sheet_id,
                         text=f"Slab plan read from geometry: {len(plan.panels)} panels, {sum(1 for b in plan.bars if b.dia)} called-out bars. "
                              f"{cx.cover_basis}; {cx.ld_basis}."))

    members = []
    for p in plan.panels:
        rows = rows_of.get(p.no)
        if not rows:
            continue
        c = p.poly.representative_point().coords[0]
        dims = f"{_chord(p.poly, c, 'X') / 1000:.2f} x {_chord(p.poly, c, 'Y') / 1000:.2f}"
        members.append(BBSMember(element="slab", item=f"Panel {p.no}" + (f" {p.tag}/{p.thickness}" if p.tag else ""),
                                 description="slab panel (clear size)", dims=dims, sheet_id=sheet_id, rows=rows))
    return members + extra_members, rv
