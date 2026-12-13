"""RF11: combined footings drawn as small rafts (COM3 'FOOTING CF-01 PLAN & DETAIL').

A footing of this kind is drawn twice on its sheet:
- the footing plan: the outline with its mark (CF-1), depth tags (D-1500 for the footing, D-2100 for
  deeper zones under columns) and the main mesh as a dimension or note across it
  ('#25@200 C/C B/W AT TOP & BOTT. MAIN REINFORCEMENT');
- a copy of the outline ('TOP & BOTTOM EXTRA REINFORCEMENT PLAN') with each extra zone given as a
  distribution dimension whose text is the callout ('#32@100 C/C EXT. At Bottom', measured 5000) and a
  drawn bar crossing it, whose length is the bar length.

Read in code; the mesh, edge legs and step-downs then follow the raft rules (compute/raft.py).
What these sheets show only in section (step-face bars, lift pits, stitching slabs, column starters)
is listed for review, not taken off.
"""
from __future__ import annotations

import math
import re
from collections import Counter

from shapely.geometry import LineString, Point

from ..dxf.index import DxfIndex
from ..dxf.outline import NOT_OUTLINE_LAYER, closed_polygons
from ..models import RaftExtraBar

FOOTING_MARK = re.compile(r"^\s*(C\.?\s*F|R\.?\s*F|CF)\s*-?\s*(\d{1,3}[A-Z]?)\s*$", re.I)
SPEC = r"#?\s*(\d{1,2})\s*(?:MM|Ø|φ|#)?\s*@\s*(\d{2,3})"
MAIN_MESH = re.compile(SPEC + r".*?\bB\s*/\s*W\b.*?\bMAIN\b", re.I)
EXTRA = re.compile(SPEC + r".*?\bEXT\w*\.?.*?\b(TOP|BOTT?OM|BTM)\b", re.I)
DEPTH_TAG = re.compile(r"^\s*D\s*[=:\-]\s*(\d{3,4})\s*(?:MM)?\s*$", re.I)
BAR_LAYER = re.compile(r"^(STEEL(\s*M(AIN)?)?|MAIN\s*BARS?|REINF\w*\.?|BARS?)$", re.I)
MIN_FOOTING_M2 = 10.0
COPY_TOL = 0.01                    # a copy of the outline: same area and size within 1 %


def _spec_items(idx: DxfIndex, box, rx: re.Pattern):
    """(match, x, y, dim or None) for texts and dimension texts matching rx inside box."""
    out = [(m, t.x, t.y, None) for t in idx.texts_in(*box) if (m := rx.search(t.text))]
    out += [(m, d.x, d.y, d) for d in idx.dims if box[0] <= d.x <= box[2] and box[1] <= d.y <= box[3]
            and (m := rx.search(d.text or ""))]
    return out


def _same_shape(a, b) -> bool:
    if abs(a.area - b.area) > COPY_TOL * a.area:
        return False
    (ax0, ay0, ax1, ay1), (bx0, by0, bx1, by1) = a.bounds, b.bounds
    return abs((ax1 - ax0) - (bx1 - bx0)) <= COPY_TOL * (ax1 - ax0) + 50 and abs((ay1 - ay0) - (by1 - by0)) <= COPY_TOL * (ay1 - ay0) + 50


def _drawn_bar(idx: DxfIndex, d, run_ax: int) -> float | None:
    """Length of the drawn bar crossing distribution dimension d; the bar runs along axis run_ax."""
    cx = 1 - run_ax
    lo, hi = sorted((d.p1[cx], d.p2[cx]))
    at = d.p0[run_ax] if d.p0 else (d.y if run_ax == 1 else d.x)
    best = None
    pad = 0.05 * (hi - lo) + 50
    box = (min(d.p1[0], d.p2[0]) - 20000, min(d.p1[1], d.p2[1]) - 20000, max(d.p1[0], d.p2[0]) + 20000, max(d.p1[1], d.p2[1]) + 20000)
    for e in idx.ents_in(*box):
        if e.dxftype() not in ("LINE", "LWPOLYLINE") or not BAR_LAYER.match((e.dxf.layer or "").strip()):
            continue
        p = ([(e.dxf.start.x, e.dxf.start.y), (e.dxf.end.x, e.dxf.end.y)] if e.dxftype() == "LINE"
             else [(q[0], q[1]) for q in e.get_points("xy")])
        if len(p) != 2:
            continue
        a0, a1 = sorted((p[0][run_ax], p[1][run_ax]))
        if a1 - a0 < 300 or abs(p[0][cx] - p[1][cx]) > 0.05 * (a1 - a0):
            continue
        if not (lo - pad <= p[0][cx] <= hi + pad) or not (a0 - 50 <= at <= a1 + 50):
            continue
        best = max(best or 0.0, a1 - a0)
    return best


def mesh_footings(idx: DxfIndex, box) -> list[dict]:
    """Every footing on one sheet drawn with a main-mesh note: {mark, outline, mesh (dia, spacing), depth,
    zones [(Polygon, D)], extras [RaftExtraBar], notes}."""
    mains = _spec_items(idx, box, MAIN_MESH)
    if not mains:
        return []
    polys = [(l, g) for l, g in closed_polygons(idx, box) if not NOT_OUTLINE_LAYER.search(l) and g.area >= MIN_FOOTING_M2 * 1e6]
    sheet_area = (box[2] - box[0]) * (box[3] - box[1])
    polys = [(l, g) for l, g in polys if g.area < 0.4 * sheet_area]
    marks = [(FOOTING_MARK.match(t.text).group(0).strip(), t.x, t.y) for t in idx.texts_in(*box) if FOOTING_MARK.match(t.text)]
    texts = idx.texts_in(*box)
    out, used = [], []
    # a footing plan: an outline holding a main-mesh note (its dimension line crosses it)
    for m, x, y, d in mains:
        here = Point(x, y)
        cand = [g for _, g in polys if g.buffer(1500).contains(here)]
        if not cand:
            continue
        g = max(cand, key=lambda g: g.area)
        if any(g.equals(u) for u in used):
            continue
        used.append(g)
        mk = [k for k, mx, my in marks if g.contains(Point(mx, my))]
        name = mk[0] if mk else f"footing {g.area / 1e6:.0f} m2"
        notes: list[str] = []
        # depths: the tag that sits in no smaller shape is the footing's own; the rest are deeper zones
        inner = [q for _, q in polys if g.buffer(10).contains(q) and q.area < 0.9 * g.area]
        inner += [q for l, q in closed_polygons(idx, (g.bounds[0] - 10, g.bounds[1] - 10, g.bounds[2] + 10, g.bounds[3] + 10), min_area=1e6)
                  if g.buffer(10).contains(q) and q.area < 0.9 * g.area and not NOT_OUTLINE_LAYER.search(l)]
        own, zones = [], []
        for t in texts:
            dm = DEPTH_TAG.match(t.text)
            if not dm or not g.contains(Point(t.x, t.y)):
                continue
            cont = [q for q in inner if q.contains(Point(t.x, t.y))]
            if not cont:
                own.append(int(dm.group(1)))
            else:
                z = min(cont, key=lambda q: q.area)
                if not any(z.equals(q) for q, _ in zones):
                    zones.append((z, int(dm.group(1))))
        depth = Counter(own).most_common(1)[0][0] if own else None
        if len(set(own)) > 1:
            notes.append(f"{name}: several footing depths {sorted(set(own))}; {depth} taken")
        if depth is None:
            notes.append(f"{name}: no depth tag (D-xxxx) on the footing itself - edge legs from the preset")
        zones = [(z, D) for z, D in zones if not depth or D > depth]
        # the extra plan: a copy of the outline elsewhere on the sheet; its extras are read where they lie
        copies = [q for _, q in polys if not q.equals(g) and _same_shape(q, g)]
        extras = []
        for c in copies:
            dx, dy = g.centroid.x - c.centroid.x, g.centroid.y - c.centroid.y
            for em, ex, ey, ed in _spec_items(idx, c.bounds, EXTRA):
                if ed is None or not c.buffer(500).contains(Point(ex, ey)):
                    if ed is None:
                        notes.append(f"{name}: extra '{em.group(0)}' written as a note, not a dimension - not taken")
                    continue
                meas_ax = 0 if abs(ed.p2[0] - ed.p1[0]) >= abs(ed.p2[1] - ed.p1[1]) else 1
                run_ax = 1 - meas_ax
                L = _drawn_bar(idx, ed, run_ax)
                if not L:
                    notes.append(f"{name}: extra '{em.group(0)}' over {ed.value:.0f} with no drawn bar across it - not taken")
                    continue
                face = "top" if em.group(3).upper() == "TOP" else "bottom"
                extras.append(RaftExtraBar(position=face, direction="x" if run_ax == 0 else "y", dia=int(em.group(1)),
                                           spacing_mm=int(em.group(2)), bar_length_mm=round(L), distribution_mm=round(ed.value),
                                           anchor_x=ex + dx, anchor_y=ey + dy, label=f"{name} extra {face}",
                                           length_basis="drawn bar across the distribution dimension", confidence="high"))
        if not copies:
            notes.append(f"{name}: no extra reinforcement plan (copy of the outline) found on the sheet")
        out.append(dict(mark=name, outline=g, mesh=(int(m.group(1)), int(m.group(2))), depth=depth, zones=zones,
                        extras=extras, notes=notes, text=m.group(0)))
    return out


def mesh_footing_members(found: list[dict], conv, sheet_id: str = ""):
    """BBS members of footings read by mesh_footings: through mesh both faces both ways with the raft
    edge legs, step-downs into deeper zones (RF9 rules), and the extra zones."""
    from ..compute.raft import extra_members, raft_members, step_rows
    from ..models import ReviewItem
    members, review = [], []
    for f in found:
        d, s = f["mesh"]
        mems, r = raft_members(f["outline"], [], {("raft", "x"): (d, s, "both"), ("raft", "y"): (d, s, "both")},
                               conv, f["depth"], sheet_id)
        for face in ("bottom", "top"):
            for direction in ("x", "y"):
                srows, _ = step_rows(f["outline"], f["zones"], f["depth"], face, direction, d, s, conv)
                if srows and mems:
                    mems[0].rows += srows
        xm, xr = extra_members(f["extras"], f"{f['mark']} extra", conv, sheet_id)
        for m in mems + xm:
            m.element = "footing"
            if not m.item.startswith(f["mark"]):
                m.item = f"{f['mark']}: {m.item}"
        members += mems + xm
        review += r + xr
        review += [ReviewItem(element="footing", ref=sheet_id, text=n) for n in f["notes"]]
        review.append(ReviewItem(element="footing", severity="assumption", ref=sheet_id, text=(
            f"{f['mark']} read as a mesh footing: {f['outline'].area / 1e6:.1f} m2, D {f['depth'] or '?'}, "
            f"'{f['text']}' both faces both ways, {len(f['zones'])} deeper zones, {len(f['extras'])} extra sets. "
            "Not taken off here: bars shown only in sections (step faces, sides), lift pits, stitching slabs, column starters.")))
    return members, review
