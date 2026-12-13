"""Raft depth layout (RF4, RF9): the raft's own depth ("RAFT DEPTH=1200") and the local deeper zones
("D=1650" tagged on a closed outline: a thickening under a column or core). Read by code.

A depth tag sits inside the zone it names or just outside it (BITS draws some tags above the zone).
Tag boxes, column boxes and labels are never zones: a zone is a closed outline of at least
MIN_ZONE_M2 inside the raft that is not the raft itself.
"""
from __future__ import annotations

import re
from collections import Counter

from shapely.geometry import Point, Polygon

from ..dxf.index import DxfIndex

RAFT_DEPTH = re.compile(r"RAFT\s*(?:DEPTH|THK\.?|THICKNESS)\s*[=:\-]?\s*(\d{3,4})", re.I)
ZONE_DEPTH = re.compile(r"^\s*D\s*[=:\-]\s*(\d{3,4})\s*(?:MM)?\s*$", re.I)
MIN_ZONE_M2 = 4.0
TAG_REACH_MM = 1500          # a tag outside its zone is at most this far from it


def _polys(idx: DxfIndex, box) -> list[Polygon]:
    out = []
    for e in idx.ents_in(*box):
        if e.dxftype() != "LWPOLYLINE":
            continue
        p = [(x, y) for x, y, *_ in e.get_points()]
        if len(p) < 3 or not (e.closed or Point(p[0]).distance(Point(p[-1])) < 5):
            continue
        g = Polygon(p)
        if g.is_valid and g.area >= MIN_ZONE_M2 * 1e6:
            out.append(g)
    return out


def depth_layout(idx: DxfIndex, box, outlines: list) -> list[dict]:
    """For each raft outline: {"outline", "depth" (mm or None), "zones": [(Polygon, depth)], "notes"}."""
    texts = idx.texts_in(*box)
    polys = _polys(idx, box)
    out = []
    for o in outlines:
        near = o.buffer(500)
        here = [t for t in texts if near.contains(Point(t.x, t.y))]
        ds = [int(m.group(1)) for t in here for m in [RAFT_DEPTH.search(t.text)] if m]
        depth = Counter(ds).most_common(1)[0][0] if ds else None
        notes = []
        if len(set(ds)) > 1:
            notes.append(f"raft {o.area / 1e6:.0f} m2 carries several raft depths {sorted(set(ds))}: {depth} taken")
        zones = []
        inside = [g for g in polys if o.buffer(10).contains(g) and g.area < 0.5 * o.area]
        for t in here:
            m = ZONE_DEPTH.match(t.text)
            if not m:
                continue
            d = int(m.group(1))
            if depth and d <= depth:
                continue
            p = Point(t.x, t.y)
            cont = [g for g in inside if g.contains(p)]
            g = min(cont, key=lambda g: g.area) if cont else None
            if g is None:
                cand = sorted((g.distance(p), g.area, i) for i, g in enumerate(inside) if g.distance(p) <= TAG_REACH_MM)
                g = inside[cand[0][2]] if cand else None
            if g is None:
                notes.append(f"'{t.text.strip()}' tag with no outline near it - zone not taken")
                continue
            if any(z.equals(g) for z, _ in zones):
                continue
            zones.append((g, d))
        out.append(dict(outline=o, depth=depth, zones=zones, notes=notes))
    return out


def find_depths(sources: list, outline, tol: float = 0.02) -> dict | None:
    """Depth layout of the raft matching `outline` by area, moved onto its position.
    sources: [(idx, sheet)] of sheets that may carry a depth layout."""
    from shapely import affinity

    from ..dxf import outline as O
    for idx, s in sources:
        if not any(RAFT_DEPTH.search(t.text) for t in idx.texts_in(*s.bbox)):
            continue
        geo = O.raft_outline(idx, s.bbox)
        outs = geo.outlines or ([geo.outline] if geo.outline is not None else [])
        match = [o for o in outs if abs(o.area - outline.area) <= tol * outline.area]
        if not match:
            continue
        lay = depth_layout(idx, s.bbox, match[:1])[0]
        dx = outline.bounds[0] - lay["outline"].bounds[0]
        dy = outline.bounds[1] - lay["outline"].bounds[1]
        lay["zones"] = [(affinity.translate(g, dx, dy), d) for g, d in lay["zones"]]
        lay["sheet"] = s.id
        return lay
    return None
