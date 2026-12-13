"""Raft through-mesh and lift-pit meshes, cut from the plan geometry.

Every bar line at the mesh spacing is intersected with the raft (less lift pits and openings).
Each piece runs to the cover at both ends; where it meets the raft edge it also turns down/up
as a leg. Pieces of one cut length are one BBS row ("Part-n"), as site BBS sheets do; bars over
the stock length are lapped."""
from __future__ import annotations

from collections import Counter

from shapely.geometry import LineString, Point

from ..conventions import Conventions
from ..models import BBSMember, BBSRow, ReviewItem
from .common import straight_rows


def edge_leg(conv: Conventions, depth: float | None, review: list[ReviewItem] | None = None,
             face: str | None = None) -> float:
    """Leg at a raft edge. face 'bottom' / 'top' uses that face's fixed leg when the preset sets one."""
    c = conv.foundation_cover_mm
    fixed = {"bottom": conv.raft_edge_leg_bottom_mm, "top": conv.raft_edge_leg_top_mm}.get(face or "", 0)
    if fixed:
        return fixed
    if conv.raft_edge_leg == "depth":
        if depth:
            return depth - 2 * c
        if review is not None:
            review.append(ReviewItem(element="raft", severity="assumption",
                                     text=f"Raft depth not found: edge legs taken as {conv.raft_edge_leg_mm:.0f} mm"))
    return conv.raft_edge_leg_mm


MIN_PIECE_MM = 1000   # gaps narrower than this (e.g. between a pit wall and the raft edge) get no bar


def bar_pieces(area, edge, direction: str, spacing: float, cover: float, leg: float,
               skipped: list | None = None) -> list[float]:
    """Cut lengths (mm) of the bars of one layer and direction.
    area: where the mesh runs (raft less pits). edge: the outline whose boundary gets legs."""
    if area is None or area.is_empty:
        return []
    x0, y0, x1, y1 = area.bounds
    lo, hi = (y0, y1) if direction == "x" else (x0, x1)
    border = edge.boundary
    out = []
    v = lo + cover
    while v <= hi - cover + 1e-6:
        line = LineString([(x0 - 10, v), (x1 + 10, v)]) if direction == "x" else LineString([(v, y0 - 10), (v, y1 + 10)])
        g = area.intersection(line)
        for part in getattr(g, "geoms", [g]):
            if part.geom_type != "LineString" or part.length <= 2 * cover:
                continue
            if part.length < MIN_PIECE_MM:
                if skipped is not None:
                    skipped.append(part.length)
                continue
            a, b = part.coords[0], part.coords[-1]
            cut = part.length - 2 * cover
            for p in (a, b):
                if border.distance(Point(p)) < 5:
                    cut += leg
            out.append(cut)
        v += spacing
    return out


LAYER_LABEL = {"both": ("Top + Bottom", 2), "top": ("Top", 1), "bottom": ("Bottom", 1)}


def mesh_rows(pieces: list[float], layers: str, d: int, s: float, direction: str, conv: Conventions,
              part_prefix: str = "Part-") -> list[BBSRow]:
    """One row group per cut length; top and bottom layers of one spec share a row (Nos. of members = 2)."""
    label, n_layers = LAYER_LABEL[layers]
    groups = Counter(round(p / 10) * 10 for p in pieces)
    rows: list[BBSRow] = []
    for k, (cut, n) in enumerate(sorted(groups.items(), key=lambda t: -t[0]), 1):
        desc = f"{part_prefix}{k} {label} {d}@{s:g} c/c ({'Hz' if direction == 'x' else 'Vert'})"
        rows += straight_rows(desc, n, d, cut, conv, conv.raft_lap_d, nos_members=n_layers, remark=f"{n} bars")
    return rows


def layer_rows(area, edge, direction: str, d: int, s: float, layers: str, legs: dict[str, float],
               conv: Conventions, part_prefix: str = "Part-", skipped: list | None = None) -> list[BBSRow]:
    """Mesh rows of one spec; top and bottom share a row unless their edge legs differ."""
    c = conv.foundation_cover_mm
    if layers == "both" and legs["bottom"] != legs["top"]:
        return [r for face in ("bottom", "top")
                for r in mesh_rows(bar_pieces(area, edge, direction, s, c, legs[face], skipped if face == "bottom" else None),
                                   face, d, s, direction, conv, part_prefix)]
    leg = legs["top" if layers == "top" else "bottom"]
    return mesh_rows(bar_pieces(area, edge, direction, s, c, leg, skipped), layers, d, s, direction, conv, part_prefix)


def grid_angle(poly) -> float:
    """The direction the raft is laid out on (RF8): the length-weighted commonest edge direction, in
    degrees, folded into (-45, 45]. 0 for a raft on the drawing's X / Y."""
    import math
    from collections import Counter
    rings = [poly.exterior] if poly.geom_type == "Polygon" else [g.exterior for g in poly.geoms]
    bins: Counter = Counter()
    for ring in rings:
        pts = list(ring.coords)
        for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
            L = math.hypot(x1 - x0, y1 - y0)
            if L > 1:
                a = math.degrees(math.atan2(y1 - y0, x1 - x0)) % 90
                bins[round(a * 2) / 2 % 90] += L
    if not bins:
        return 0.0
    a = bins.most_common(1)[0][0]
    return a - 90 if a > 45 else a


def raft_members(outline, pits: list, mesh: dict, conv: Conventions, depth: float | None,
                 sheet_id: str = "", voids: list | None = None,
                 directions: tuple[str, ...] = ("x", "y")) -> tuple[list[BBSMember], list[ReviewItem]]:
    """voids: openings through the raft - deducted from the mesh, no pit mesh of their own.
    mesh: {(part, dir): (dia, spacing, layers)} with part 'raft'/'pit', dir 'x'/'y'.
    directions: the mesh directions to take off (a sheet per face and direction carries one, RF6)."""
    review: list[ReviewItem] = []
    members: list[BBSMember] = []
    if outline is None:
        return members, [ReviewItem(element="raft", text="Raft outline not found on the plan - raft mesh not taken off", ref=sheet_id)]
    c = conv.foundation_cover_mm
    legs = {f: edge_leg(conv, depth, review if f == "bottom" else None, f) for f in ("bottom", "top")}
    leg_text = f"{legs['bottom']:.0f} mm" if legs["bottom"] == legs["top"] else f"{legs['bottom']:.0f} mm bottom / {legs['top']:.0f} mm top"
    ang = grid_angle(outline)
    if abs(ang) >= 1.0:            # RF8: a turned grid - cut the mesh along the raft's own X / Y
        from shapely import affinity
        org = outline.centroid
        outline = affinity.rotate(outline, -ang, origin=org)
        pits = [affinity.rotate(p, -ang, origin=org) for p in pits]
        voids = [affinity.rotate(p, -ang, origin=org) for p in voids or []]
        review.append(ReviewItem(element="raft", severity="assumption", ref=sheet_id,
                                 text=f"Raft laid out on a grid turned {ang:.1f} deg: mesh X / Y taken along the raft's own edges"))
    area = outline
    for p in list(pits) + list(voids or []):
        area = area.difference(p)
    edge = outline           # bars get legs where they meet this boundary
    if voids and conv.raft_void_legs:     # an opening through the raft is a raft edge: legs there too
        for p in voids:
            edge = edge.difference(p)
    rows: list[BBSRow] = []
    for direction in directions:
        spec = mesh.get(("raft", direction))
        if not spec:
            review.append(ReviewItem(element="raft", text=f"Raft through mesh in {direction.upper()} not found in the legend", ref=sheet_id))
            continue
        d, s, layers = spec
        skipped: list[float] = []
        rows += layer_rows(area, edge, direction, d, s, layers, legs, conv, skipped=skipped)
        if skipped:
            review.append(ReviewItem(element="raft", severity="assumption", ref=sheet_id,
                                     text=f"{len(skipped)} {direction.upper()} bar pieces shorter than {MIN_PIECE_MM} mm "
                                          f"(gaps up to {max(skipped):.0f} mm, e.g. between a pit and the raft edge) left out"))
    b = outline.bounds
    members.append(BBSMember(element="raft", item="RAFT", description="Raft through mesh",
                             dims=f"{(b[2] - b[0]) / 1000:.2f} x {(b[3] - b[1]) / 1000:.2f} m, {area.area / 1e6:.0f} m2",
                             remark=f"edge legs {leg_text}{' (also at voids)' if voids and conv.raft_void_legs else ''}; {len(pits)} pit(s), {len(voids or [])} void(s) left out", sheet_id=sheet_id, rows=rows))
    review.append(ReviewItem(element="raft", severity="assumption", ref=sheet_id,
                             text=f"Raft mesh cut from the plan outline ({outline.area / 1e6:.0f} m2, less {len(pits)} lift pit(s)); "
                                  f"bars end at {c:.0f} mm cover, with {leg_text} legs at the raft edge"))
    # ---------------- lift pits: their own mesh over the pit plan
    for k, p in enumerate(pits, 1):
        pr: list[BBSRow] = []
        pb = p.bounds
        dims = f"{pb[2] - pb[0]:.0f}x{pb[3] - pb[1]:.0f}"
        for direction in directions:
            spec = mesh.get(("pit", direction))
            if not spec:
                continue
            d, s, layers = spec
            pr += layer_rows(p, p, direction, d, s, layers, legs, conv, "Pit ")
        if not pr:
            if directions == ("x", "y") or any(k[0] == "pit" for k in mesh):
                review.append(ReviewItem(element="raft", text=f"Lift pit {dims}: its mesh is not in the legend - not taken off", ref=sheet_id))
            continue
        members.append(BBSMember(element="raft", item=f"LIFT PIT {k}", description="Lift pit base mesh", dims=dims,
                                 sheet_id=sheet_id, rows=pr))
    return members, review


def extra_members(bars, element_label: str, conv: Conventions, sheet_id: str = "") -> tuple[list[BBSMember], list[ReviewItem]]:
    """Raft top / bottom extra bar sets read from the plan, one member per zone label."""
    from collections import defaultdict
    import math
    review: list[ReviewItem] = []
    groups = defaultdict(list)
    for b in bars:
        groups[b.label.strip().upper() or "-"].append(b)
    members = []
    for label, bs in sorted(groups.items()):
        rows: list[BBSRow] = []
        for b in bs:
            if b.spacing_mm <= 0 or b.bar_length_mm <= 0 or b.distribution_mm <= 0:
                review.append(ReviewItem(element="raft", ref=sheet_id,
                                         text=f"{element_label} {label}: {b.dia}@{b.spacing_mm} read without a usable spacing, length or width - skipped"))
                continue
            n = math.floor(b.distribution_mm / b.spacing_mm + 1e-6) + 1
            rows += straight_rows(f"{b.position.title()} extra {b.dia}@{b.spacing_mm} c/c ({'Hz' if b.direction == 'x' else 'Vert'})",
                                  n, b.dia, b.bar_length_mm, conv, conv.raft_lap_d, remark=b.length_basis)
            if b.confidence == "low":
                review.append(ReviewItem(element="raft", text=f"{element_label} {label}: low-confidence read of {b.dia}@{b.spacing_mm}", ref=sheet_id))
        members.append(BBSMember(element="raft", item=label, description=element_label, sheet_id=sheet_id, rows=rows))
    return members, review


def step_rows(area, zones: list, raft_depth: float, face: str, direction: str, d: int, s: float,
              conv: Conventions) -> tuple[list[BBSRow], list[str]]:
    """RF9: mesh bars of one face and direction crossing deeper zones step down at each zone edge
    inside the raft by D_zone - c - D_raft + raft_step_extra_mm. zones: [(Polygon, depth)]."""
    notes: list[str] = []
    if conv.raft_step_faces not in (face, "both") or not zones or not raft_depth:
        return [], notes
    c = conv.foundation_cover_mm
    border = area.boundary
    rows: list[BBSRow] = []
    for k, (z, dz) in enumerate(zones, 1):
        step = dz - c - raft_depth + conv.raft_step_extra_mm
        if dz <= raft_depth or step <= 0:
            continue
        zz = z.intersection(area)
        if zz.is_empty:
            continue
        x0, y0, x1, y1 = area.bounds
        lo, hi = (y0, y1) if direction == "x" else (x0, x1)
        n_ends, v = 0, lo + c
        while v <= hi - c + 1e-6:
            line = LineString([(x0 - 10, v), (x1 + 10, v)]) if direction == "x" else LineString([(v, y0 - 10), (v, y1 + 10)])
            g = zz.intersection(line)
            for part in getattr(g, "geoms", [g]):
                if part.geom_type != "LineString" or part.length < 1:
                    continue
                n_ends += sum(1 for q in (part.coords[0], part.coords[-1]) if border.distance(Point(q)) > 5)
            v += s
        if n_ends:
            b = z.bounds
            rows.append(BBSRow(desc=f"{face.title()} {d}@{s:g} step into D={dz:.0f} zone {k} ({'Hz' if direction == 'x' else 'Vert'})",
                               dim=f"{b[2] - b[0]:.0f}x{b[3] - b[1]:.0f}", nbar=n_ends, dia=d, cut_m=round(step) / 1000,
                               source="assumption",
                               basis=f"preset {conv.name}: step = D_zone - c - D_raft + {conv.raft_step_extra_mm:.0f} at each zone edge"))
    return rows, notes


def chair_members(area, depth: float | None, zones: list, mesh_dias: list[int], conv: Conventions, name: str,
                  sheet_id: str = "", drawn: tuple[int, float] | None = None) -> tuple[list[BBSMember], list[ReviewItem]]:
    """RF10: chairs per depth zone. The raft body (less its deeper zones) at the raft depth, each zone
    at its own depth; the preset's chairs_by_depth table gives dia and number per m2 for a depth, the
    drawing's chair note (drawn = (dia, spacing)) is used when the preset has no table.
    Cut length = 2 x height + the rule's horizontal part; height = D - 2c - mesh bar dias unless set."""
    import math
    review: list[ReviewItem] = []
    if not depth:
        return [], [ReviewItem(element="raft", severity="assumption", ref=sheet_id, text=f"{name}: raft depth unknown - chairs not taken off")]
    parts = []
    body = area
    for z, d in zones:
        zz = z.intersection(area)
        if not zz.is_empty:
            parts.append((f"D={d:.0f} zones", zz.area, d))
            body = body.difference(z)
    parts.insert(0, ("raft body", body.area, depth))
    by_depth: dict[float, list] = {}
    for what, a, d in parts:
        by_depth.setdefault(d, []).append((what, a))
    rows: list[BBSRow] = []
    c = conv.foundation_cover_mm
    for d, lst in sorted(by_depth.items()):
        a = sum(x for _, x in lst) / 1e6
        rule = next((r for r in conv.chairs_by_depth if d <= r.max_depth_mm), None)
        if rule is not None:
            dia, per_m2, src = rule.dia, rule.per_m2, f"preset {conv.name}: chairs for D <= {rule.max_depth_mm:g}"
            hgt = rule.height_mm or (d - 2 * c - sum(mesh_dias))
            horiz = rule.horizontal_mm
        elif drawn:
            dia, per_m2, src = drawn[0], 1e6 / drawn[1] ** 2, f"drawing: chairs {drawn[0]}@{drawn[1]:g} each way"
            hgt, horiz = d - 2 * c - sum(mesh_dias), 0.0
        else:
            review.append(ReviewItem(element="raft", ref=sheet_id, text=f"{name}: no chair rule for D={d:.0f} in the preset and no chair note - not taken off"))
            continue
        n = math.ceil(a * per_m2 - 1e-9)
        cut = 2 * hgt + horiz
        rows.append(BBSRow(desc=f"Chairs {dia}# in D={d:.0f} ({' + '.join(sorted({w for w, _ in lst}))}, {a:.1f} m2)", nbar=n, dia=dia,
                           cut_m=round(cut) / 1000, source="assumption",
                           basis=f"{src}; {per_m2:g} per m2; height {hgt:.0f} = D - 2c - mesh dias"
                                 + (f"; + {horiz:.0f} top and feet" if horiz else "")))
    if not rows:
        return [], review
    review.append(ReviewItem(element="raft", severity="assumption", ref=sheet_id,
                             text=f"{name}: chairs counted per m2 of each depth zone (" + "; ".join(f"{r.nbar:.0f} x {r.dia}# {r.cut_m:.2f} m" for r in rows) + ")"))
    return [BBSMember(element="chair", item=f"{name}: Chairs", description="Raft chairs by depth", sheet_id=sheet_id, rows=rows)], review
