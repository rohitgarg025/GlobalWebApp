"""Raft drawn one sheet per face and direction (RF6): "BOTTOM REINFORCEMENT DETAILS - X DIRECTION",
"TOP REINFORCEMENT DETAILS - Y DIRECTION" (BITS). Read by code, no Claude.

On each sheet:
- the through mesh of each raft is a note: "PROVIDE 16#@200 c/c" + "@BTM IN X DIRN."; it goes to the
  outline nearest the note.
- every extra zone is one drawn bar (layer role "bar") with a callout under or over it ("20#@150 c/c (2ND)")
  and a distribution dimension across it (layer role "distribution"). The bar's drawn length is its
  length; the dimension is the width the bars are spread over. "(2ND)" / "(3RD)" is the layer the zone
  sits in, kept in the label.
The face and direction come from the sheet title; the sheets of one raft are combined into one element.
"""
from __future__ import annotations

import math
import re

from ..dxf.index import DxfIndex
from ..dxf.notation import normalise, spaced
from ..models import RaftExtraBar

FACE_TITLE = re.compile(r"\b(TOP|BOTT?OM|BTM)\b.*?\bREINF\w*\.?.*?\b([XY])\s*[-\s]?\s*DIR", re.I)
MESH_TAG = re.compile(r"@?\s*(TOP|BTM|BOTT?OM)\s*IN\s*([XY])\s*[-\s]?\s*DIR", re.I)
LAYER_TAG = re.compile(r"\(\s*(\d)\s*(?:ST|ND|RD|TH)\s*\)", re.I)

DEFAULT_ROLES = {
    "bar": r"^(STEEL|MAIN\s*BARS?|(MAIN\s*)?REINF(ORCEMENT|\.)?|BARS?)$",
    "distribution": r"STEEL\s*DIR+E?CTION|DISTRIB|BAR\s*SPREAD",
}


def face_of_title(title: str) -> tuple[str, str] | None:
    """('bottom' | 'top', 'x' | 'y') from a per-face sheet title, else None."""
    m = FACE_TITLE.search(title or "")
    if not m:
        return None
    return ("top" if m.group(1).upper() == "TOP" else "bottom"), m.group(2).lower()


def _roles(overrides: dict | None) -> dict[str, re.Pattern]:
    return {k: re.compile(v, re.I) for k, v in {**DEFAULT_ROLES, **{k: v for k, v in (overrides or {}).items() if k in DEFAULT_ROLES}}.items()}


def _inbox(x, y, b, m=0.0) -> bool:
    return b[0] - m <= x <= b[2] + m and b[1] - m <= y <= b[3] + m


def mesh_notes(idx: DxfIndex, box) -> list[dict]:
    """Through-mesh notes: a tag "@BTM IN X DIRN." with the "PROVIDE 16#@200" spec next to it."""
    T = [t for t in idx.texts_in(*box)]
    out = []
    for t in T:
        m = MESH_TAG.search(normalise(t.text))
        if not m:
            continue
        sp = spaced(t.text)
        if not sp:      # the spec is its own text, next to the tag
            near = sorted((math.hypot(u.x - t.x, u.y - t.y), u) for u in T if u is not t and spaced(u.text)
                          and not MESH_TAG.search(normalise(u.text)))
            near = [(d, u) for d, u in near if d < 6 * max(t.height, 1.0) + 500]
            if not near:
                continue
            sp = spaced(near[0][1].text)
        face = "top" if m.group(1).upper() == "TOP" else "bottom"
        out.append(dict(x=t.x, y=t.y, face=face, dir=m.group(2).lower(), dia=sp[0][0], spacing=sp[0][1], text=t.text))
    return out


def _pts(e) -> list[tuple[float, float]]:
    t = e.dxftype()
    if t == "LWPOLYLINE":
        p = [(a, b) for a, b, *_ in e.get_points()]
        return p + [p[0]] if e.closed and p else p
    if t == "LINE":
        return [(e.dxf.start.x, e.dxf.start.y), (e.dxf.end.x, e.dxf.end.y)]
    if t == "POLYLINE":
        return [(v.dxf.location.x, v.dxf.location.y) for v in e.vertices]
    return []


def bar_sets(idx: DxfIndex, box, face: str, direction: str, layer_roles: dict | None = None,
             skip_boxes: list | None = None) -> tuple[list[RaftExtraBar], list[str], dict]:
    """Extra zones of one face-and-direction sheet: drawn bar + callout + distribution dimension.
    direction: the way the bars run on the sheet ('x' horizontal)."""
    R = _roles(layer_roles)
    issues: list[str] = []
    ax = 0 if direction == "x" else 1          # along the bar
    cx = 1 - ax                                # across: the distribution dimension measures this way
    # ---- bars: drawn on a bar layer, running mainly along the sheet direction
    bars = []
    for e in idx.ents_in(*box):
        if e.dxftype() not in ("LWPOLYLINE", "LINE", "POLYLINE") or not R["bar"].search(e.dxf.layer or ""):
            continue
        p = _pts(e)
        if len(p) < 2:
            continue
        lo, hi = min(q[ax] for q in p), max(q[ax] for q in p)
        span = max(q[cx] for q in p) - min(q[cx] for q in p)
        if hi - lo < 500 or span > 0.25 * (hi - lo):     # ticks, dots and bars of the other direction
            continue
        if skip_boxes and any(_inbox((lo + hi) / 2 if ax == 0 else p[0][0], (lo + hi) / 2 if ax == 1 else p[0][1], b) for b in skip_boxes):
            continue
        # the run itself: the longest piece along the direction
        segs = [(a, b) for a, b in zip(p, p[1:]) if abs(b[ax] - a[ax]) > 2 * abs(b[cx] - a[cx])]
        if not segs:
            continue
        s0 = max(segs, key=lambda s: abs(s[1][ax] - s[0][ax]))
        bars.append(dict(lo=lo, hi=hi, c=(s0[0][cx] + s0[1][cx]) / 2, L=hi - lo, layer=e.dxf.layer))
    # ---- distribution dimensions across the bars
    dims = [d for d in idx.dims_in(*box) if R["distribution"].search(d.layer or "")]
    info = dict(bars=len(bars), dims=len(dims))
    if not dims:
        issues.append("no distribution dimensions on a 'distribution' layer: extra zones not read (layer_roles)")
        return [], issues, info
    specs = [t for t in idx.texts_in(*box) if spaced(t.text) and not MESH_TAG.search(normalise(t.text))
             and not re.search(r"PROVIDE", t.text, re.I)]
    pairs = []          # (dim, bar)
    for d in dims:
        a0, a1 = sorted((d.p1[cx], d.p2[cx]))
        w = a1 - a0
        if w < 50 or abs(d.value - w) > max(5.0, 0.02 * w):     # not measured across the bars
            continue
        at = d.p0[ax]                                           # where the dimension line runs
        hit = [b for b in bars if b["lo"] - 1 <= at <= b["hi"] + 1 and a0 - 1 <= b["c"] <= a1 + 1]
        for b in hit:
            pairs.append((d, b, w, at))
    # ---- each crossing takes the nearest unused callout (one callout, one zone)
    cand = []
    for i, (d, b, w, at) in enumerate(pairs):
        for j, t in enumerate(specs):
            tx = t.x + 0.3 * len(t.text) * t.height if ax == 0 else t.x
            ty = t.y if ax == 0 else t.y + 0.3 * len(t.text) * t.height
            along, across = (tx, ty)[ax], (tx, ty)[cx]
            if not (b["lo"] - 1500 <= along <= b["hi"] + 1500):
                continue
            dist = math.hypot(along - at, across - b["c"])
            if dist < 3000:
                cand.append((dist, i, j))
    used_i, used_j, pick = set(), set(), {}
    for dist, i, j in sorted(cand):
        if i in used_i or j in used_j:
            continue
        used_i.add(i); used_j.add(j); pick[i] = j
    out: list[RaftExtraBar] = []
    seen = set()
    for i, (d, b, w, at) in enumerate(pairs):
        if i not in pick:
            issues.append(f"{face} {direction.upper()} bar crossing a {w:.0f} mm distribution dimension has no callout near it - not taken off")
            continue
        t = specs[pick[i]]
        dia, s = spaced(t.text)[0]
        key = (round(b["lo"]), round(b["hi"]), round(b["c"]), dia, s)
        if key in seen:
            continue
        seen.add(key)
        lay = LAYER_TAG.search(normalise(t.text))
        label = f"{face} {direction.upper()} {dia}@{s}" + (f" layer {lay.group(1)}" if lay else "")
        mx, my = ((at, b["c"]) if ax == 0 else (b["c"], at))
        out.append(RaftExtraBar(position=face, direction=direction, dia=dia, spacing_mm=s, bar_length_mm=round(b["L"]),
                                distribution_mm=round(w), anchor_x=mx, anchor_y=my, label=label,
                                length_basis="drawn bar length; spread over the distribution dimension", confidence="high"))
    info.update(zones=len(out), callouts=len(specs), callouts_unused=len(specs) - len(used_j))
    return out, issues, info


def face_rafts(idx: DxfIndex, sheets: list, conv, depth: float | None = None, pick_area_m2: float | None = None,
               depth_sources: list | None = None):
    """Every per-face sheet of one file combined into raft members: through mesh per outline from its
    note, extra zones inside the outline. Outlines are matched across sheets by area (each sheet
    draws the same rafts in its own place). pick_area_m2 keeps only the raft of that area (a pour
    part, RF12, until parts can be drawn). depth_sources: [(idx, sheet)] that may carry the depth layout
    ("RAFT DEPTH=1200", "D=1650" zones): the raft depth (unless the preset fixes it) and the deeper zones
    bars step into (RF9). Returns (members, review, info)."""
    from shapely.geometry import Point

    from ..compute.raft import chair_members, extra_members, raft_members, step_rows
    from .raft_depths import find_depths
    from ..dxf import outline as O
    from ..models import ReviewItem
    members, review, info = [], [], {}
    done = set()
    layouts: dict = {}
    sources = list(depth_sources or []) + [(idx, s) for s in sheets]
    for s in sheets:
        fd = face_of_title(s.title)
        if not fd:
            continue
        face, direction = fd
        geo = O.raft_outline(idx, s.bbox, conv.raft_min_area_m2)
        outs = [o for o in (geo.outlines or ([geo.outline] if geo.outline is not None else []))]
        if pick_area_m2:
            outs = [o for o in outs if abs(o.area / 1e6 - pick_area_m2) <= 0.02 * pick_area_m2]
        if not outs:
            continue
        notes = mesh_notes(idx, s.bbox)
        bars, issues, inf = bar_sets(idx, s.bbox, face, direction, conv.layer_roles)
        info[s.id] = dict(face=face, dir=direction, rafts=[round(o.area / 1e6, 1) for o in outs], **inf)
        lab = {"bottom": "Bottom", "top": "Top"}[face]
        for o in outs:
            key = (face, direction, round(o.area / 1e6))
            if key in done:          # the same face drawn again (a second viewport of one sheet)
                review.append(ReviewItem(element="raft", severity="info", ref=s.id,
                                         text=f"{lab} {direction.upper()} of the {o.area / 1e6:.0f} m2 raft drawn again on {s.id}: taken once"))
                continue
            done.add(key)
            name = f"Raft {o.area / 1e6:.0f} m2"
            mine = [n for n in notes if n["face"] == face and n["dir"] == direction]
            note = min(mine, key=lambda n: o.exterior.distance(Point(n["x"], n["y"])) if not o.contains(Point(n["x"], n["y"])) else 0.0,
                       default=None)
            if note is not None and min((o2.exterior.distance(Point(note["x"], note["y"])) for o2 in outs if o2 is not o), default=1e18) \
                    < (0.0 if o.contains(Point(note["x"], note["y"])) else o.exterior.distance(Point(note["x"], note["y"]))):
                note = None          # that note is another raft's
            pits = [p for p in geo.pits if o.contains(p.centroid)]
            voids = [p for p in geo.voids if o.contains(p.centroid)]
            ak = round(o.area / 1e6)
            if ak not in layouts:
                layouts[ak] = find_depths(sources, o)
                lay = layouts[ak]
                if lay:
                    review.append(ReviewItem(element="raft", severity="info", ref=lay["sheet"],
                                             text=f"{name}: depth {lay['depth'] or '-'} mm and {len(lay['zones'])} deeper zone(s) "
                                                  f"({', '.join(sorted({f'D={d}' for _, d in lay['zones']})) or 'none'}) read from the depth layout {lay['sheet']}"))
                    review += [ReviewItem(element="raft", ref=lay["sheet"], text=f"{name}: {n}") for n in lay["notes"]]
            lay = layouts[ak]
            if lay:       # the depth layout was read on its own sheet: move its zones onto this one
                from shapely import affinity
                ref = layouts.setdefault(("ref", ak), (o.bounds[0], o.bounds[1]))
                zones = [(affinity.translate(g, o.bounds[0] - ref[0], o.bounds[1] - ref[1]), d) for g, d in lay["zones"]]
            else:
                zones = []
            d_raft = conv.raft_depth_mm or (lay["depth"] if lay else None) or depth or None
            if note is None:
                review.append(ReviewItem(element="raft", ref=s.id, text=f"{name}: no '{lab} in {direction.upper()}' mesh note near it - "
                                                                        f"{lab.lower()} {direction.upper()} through mesh not taken off"))
            else:
                mems, r = raft_members(o, pits, {("raft", direction): (note["dia"], note["spacing"], face)}, conv, d_raft, s.id,
                                       voids=voids, directions=(direction,))
                area = o
                for p_ in pits + voids:
                    area = area.difference(p_)
                rec = layouts.setdefault(("chairs", ak), dict(area=area, depth=d_raft, zones=zones, dias={}, sheet=s.id, name=name))
                rec["dias"][(face, direction)] = note["dia"]
                srows, _ = step_rows(area, zones, d_raft, face, direction, note["dia"], note["spacing"], conv)
                if srows and mems:
                    mems[0].rows += srows
                for m in mems:
                    m.item = f"{name}: {m.item} {lab} {direction.upper()}"
                members += mems
                review += r
            inside = o.buffer(500)
            mine_b = [b for b in bars if inside.contains(Point(b.anchor_x, b.anchor_y))]
            for b in mine_b:
                b.label = f"{name}: {b.label}"
            mems, r = extra_members(mine_b, f"{lab} extra {direction.upper()}", conv, s.id)
            members += mems
            review += r
        review += [ReviewItem(element="raft", ref=s.id, text=i) for i in sorted(set(issues))[:20]]
        if len(set(issues)) < len(issues) or len(issues) > 20:
            review.append(ReviewItem(element="raft", ref=s.id, text=f"{len(issues)} zone read problems on {s.id} in all"))
    # RF10: chairs once per raft, by depth zone
    drawn = None
    for ix_, s_ in sources:
        for t in ix_.texts_in(*s_.bbox):
            if re.search(r"CHAIR", t.text, re.I) and spaced(t.text):
                drawn = spaced(t.text)[0]
                break
        if drawn:
            break
    for k, rec in list(layouts.items()):
        if not (isinstance(k, tuple) and k[0] == "chairs"):
            continue
        dias = list(rec["dias"].values())
        if len(dias) < 4:
            review.append(ReviewItem(element="raft", severity="assumption", ref=rec["sheet"],
                                     text=f"{rec['name']}: only {len(dias)} of 4 mesh layers read - chair height uses those"))
        mems, r = chair_members(rec["area"], rec["depth"], rec["zones"], dias, conv, rec["name"], rec["sheet"], drawn)
        members += mems
        review += r
    return members, review, info
