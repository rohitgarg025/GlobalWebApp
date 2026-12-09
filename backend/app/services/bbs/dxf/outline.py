"""Foundation geometry read straight from the DXF, no Claude: the raft outline, lift pits and
openings, legend tables (mesh legend, bottom-extra code table, hatch legend) and the coded
extra-bar zones under columns.

Raft plans are usually drawn once per reinforcement layer ("TOP 'n' BOTTOM THRU", "BOTTOM
EXTRA", "TOP EXTRA X/Y"), each a copy of the same plan at another place in model space. Shapes
found on one copy are moved onto another with `shift_between` (the raft outline is the
reference)."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from shapely.affinity import translate
from shapely.geometry import Point, Polygon
from shapely.ops import unary_union

from .index import DxfIndex, clean_text

DIA_AT = re.compile(r"(\d{1,2})\s*(?:#|Ø|φ|%%[cC]|mm|MM|Ø)?\s*@\s*(\d{2,3})")
OUTLINE_LAYER = re.compile(r"FOOT|RAFT|FDN|FOUND|MAT\b", re.I)
NOT_OUTLINE_LAYER = re.compile(r"TITLE|BORDER|FRAME|KHAS|PLOT|BOUND|SITE|GRID|DIM|TEXT|HATCH|ARROW|LEGEND", re.I)
PIT_LAYER = re.compile(r"PIT|SUMP|RCC.?WALL|LIFT|TANK|OPENING|CUT.?OUT", re.I)
MARK = re.compile(r"^P?[A-Z]{1,2}\s*-?\s*\d{1,3}[A-Z]?$")


@dataclass
class Zone:
    poly: Polygon
    code: str | None
    name: str            # nearest column mark, e.g. 'A-13'
    width: float         # x size
    height: float        # y size


@dataclass
class RaftGeometry:
    outline: Polygon | None
    outline_layer: str = ""
    pits: list[Polygon] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _in(box, b) -> bool:
    return box[0] <= b[0] and b[2] <= box[2] and box[1] <= b[1] and b[3] <= box[3]


def closed_polygons(idx: DxfIndex, box, min_area: float = 1e5, lenient_layers: re.Pattern | None = None) -> list[tuple[str, Polygon]]:
    """Closed LWPOLYLINE / POLYLINE shapes inside a sheet, with their layers. On layers matching
    `lenient_layers`, an open polyline of 4+ points also counts: pit walls are often drawn as a
    rectangle whose last side was never closed."""
    out = []
    for e in idx.ents_in(*box, max_rel_size=1.01):
        t = e.dxftype()
        try:
            if t == "LWPOLYLINE":
                pts = [(p[0], p[1]) for p in e.get_points()]
                closed = e.closed or (len(pts) > 3 and math.dist(pts[0], pts[-1]) < 1)
            elif t == "POLYLINE" and not e.is_3d_polyline and not e.is_poly_face_mesh:
                pts = [(v.dxf.location.x, v.dxf.location.y) for v in e.vertices]
                closed = e.is_closed or (len(pts) > 3 and math.dist(pts[0], pts[-1]) < 1)
            else:
                continue
        except Exception:
            continue
        if not closed and not (lenient_layers and lenient_layers.search(e.dxf.layer) and len(pts) >= 4):
            continue
        if len(pts) < 3:
            continue
        g = Polygon(pts)
        if not g.is_valid:
            g = g.buffer(0)
        if g.geom_type == "Polygon" and g.area >= min_area and _in(box, g.bounds):
            out.append((e.dxf.layer, g))
    return out


def hatch_polygons(e) -> list[Polygon]:
    from ezdxf import path as ezpath
    out = []
    try:
        for p in ezpath.from_hatch(e):
            pts = [(v.x, v.y) for v in p.flattening(1.0)]
            if len(pts) > 2:
                g = Polygon(pts).buffer(0)
                if g.area > 1e4:
                    out.append(g)
    except Exception:
        pass
    return out


def raft_outline(idx: DxfIndex, box) -> RaftGeometry:
    """The raft: the largest closed shape on a foundation-like layer, else the largest closed
    shape that is not a title block, plot line or the sheet border."""
    polys = closed_polygons(idx, box, lenient_layers=PIT_LAYER)
    sheet_area = (box[2] - box[0]) * (box[3] - box[1])
    named = [(l, g) for l, g in polys if OUTLINE_LAYER.search(l) and g.area < 0.7 * sheet_area]
    geo = RaftGeometry(outline=None)
    if named:
        geo.outline_layer, geo.outline = max(named, key=lambda t: t[1].area)
    else:
        rest = [(l, g) for l, g in polys if not NOT_OUTLINE_LAYER.search(l) and g.area < 0.5 * sheet_area]
        if rest:
            geo.outline_layer, geo.outline = max(rest, key=lambda t: t[1].area)
            geo.notes.append(f"Raft outline taken as the largest closed shape (layer '{geo.outline_layer}'): "
                             f"{geo.outline.area / 1e6:.1f} m2 - confirm")
    if geo.outline is None:
        return geo
    # lift pits / sumps / openings: closed shapes on pit-like layers inside the raft; keep the
    # outer face only (inner wall faces are drawn as a second, smaller rectangle)
    cand = [g for l, g in polys if PIT_LAYER.search(l) and 2e6 <= g.area <= 0.25 * geo.outline.area
            and geo.outline.contains(g.centroid)]
    cand.sort(key=lambda g: -g.area)
    for g in cand:
        if not any(p.buffer(10).contains(g) for p in geo.pits):
            geo.pits.append(g)
    return geo


def shift_between(idx: DxfIndex, src_box, dst_box) -> tuple[float, float] | None:
    """Offset that moves shapes drawn on one copy of the plan onto another copy (raft plans are
    drawn once per reinforcement layer). Labels that appear once on both copies (column marks,
    grid names) are matched; the median of their offsets is the shift."""
    def unique_marks(box):
        seen: dict[str, list] = {}
        for t in idx.texts_in(*box):
            k = t.text.strip().upper()
            if MARK.match(k):
                seen.setdefault(k, []).append((t.x, t.y))
        return {k: v[0] for k, v in seen.items() if len(v) == 1}
    a, b = unique_marks(src_box), unique_marks(dst_box)
    common = [k for k in a if k in b]
    if len(common) < 5:
        return None
    dx = sorted(b[k][0] - a[k][0] for k in common)
    dy = sorted(b[k][1] - a[k][1] for k in common)
    mx, my = dx[len(dx) // 2], dy[len(dy) // 2]
    agree = sum(1 for k in common if abs(b[k][0] - a[k][0] - mx) < 1500 and abs(b[k][1] - a[k][1] - my) < 1500)
    return (mx, my) if agree >= 0.6 * len(common) else None


def moved(g: Polygon, off: tuple[float, float]) -> Polygon:
    return translate(g, off[0], off[1])


# ----------------------------------------------------------------------------- legends
def _block_texts_and_hatches(idx: DxfIndex, box):
    """Texts and hatches of the sheet, including those inside block inserts (legends are often blocks)."""
    texts = [(t.x, t.y, t.height, t.text) for t in idx.texts_in(*box)]
    hatches = []
    for e in idx.ents_in(*box, max_rel_size=1.01):
        if e.dxftype() == "HATCH":
            hatches.append(e)
        elif e.dxftype() == "INSERT":
            try:
                vs = list(e.virtual_entities())
            except Exception:
                continue
            if not any(v.dxftype() == "HATCH" for v in vs):
                continue
            for v in vs:
                if v.dxftype() == "HATCH":
                    hatches.append(v)
    return texts, hatches


def hatch_legend(idx: DxfIndex, box) -> dict[str, str]:
    """pattern name -> legend label, from a 'HATCH LEGEND' table: each swatch is paired with the
    text on its row."""
    texts, hatches = _block_texts_and_hatches(idx, box)
    for e in idx.ents_in(*box, max_rel_size=1.01):
        if e.dxftype() == "INSERT":
            try:
                for v in e.virtual_entities():
                    if v.dxftype() == "TEXT":
                        p = v.dxf.insert
                        texts.append((p.x, p.y, v.dxf.height, clean_text(v.dxf.text)))
            except Exception:
                pass
    anchors = [t for t in texts if re.search(r"HATCH\s*LEGEND", t[3], re.I)]
    if not anchors:
        return {}
    ax, ay, ah, _ = anchors[0]
    out: dict[str, str] = {}
    for h in hatches:
        polys = hatch_polygons(h)
        if not polys:
            continue
        c = polys[0].centroid
        if not (ay - 40 * ah < c.y < ay and abs(c.x - ax) < 40 * ah):
            continue
        row = [t for t in texts if abs(t[1] - c.y) < 1.5 * ah and t[0] < c.x and not re.search(r"LEGEND", t[3], re.I)]
        if row:
            label = " ".join(t[3] for t in sorted(row, key=lambda t: (-t[1], t[0]))).strip()
            out.setdefault(h.dxf.pattern_name, label.upper())
    return out


def hatches_labelled(idx: DxfIndex, box, legend: dict[str, str], rx: re.Pattern) -> list[Polygon]:
    pats = {p for p, lab in legend.items() if rx.search(lab)}
    out = []
    for e in idx.ents_in(*box, max_rel_size=1.01):
        if e.dxftype() == "HATCH" and e.dxf.pattern_name in pats:
            out += hatch_polygons(e)
    return out


def mesh_legend(idx: DxfIndex, box) -> dict[tuple[str, str], tuple[int, int, str]]:
    """'Raft R/F Thru Top/Bott. @ "X" Dir.   16#@200c/c THRU.' rows ->
    {(part, dir): (dia, spacing, layers)}; part 'raft' or 'pit', dir 'x'/'y', layers 'both'/'top'/'bottom'."""
    texts = idx.texts_in(*box)
    out = {}
    for t in texts:
        u = t.text.upper()
        if not (re.search(r"R\s*/\s*F|REINF|MESH|STEEL", u) and re.search(r"[\"'\s]([XY])[\"'\s]*\s*DIR", u + " ")):
            continue
        d = re.search(r"[\"'\s]([XY])[\"'\s]*\s*DIR", u + " ").group(1).lower()
        part = "pit" if re.search(r"PIT|SUMP|TANK", u) else "raft"
        row = [v for v in texts if v is not t and abs(v.y - t.y) < 1.2 * max(t.height, v.height) and v.x > t.x and DIA_AT.search(v.text)]
        if not row:
            m = DIA_AT.search(t.text)
            if not m:
                continue
            val = t.text
        else:
            val = min(row, key=lambda v: v.x - t.x).text
        m = DIA_AT.search(val)
        top, bot = "TOP" in u, bool(re.search(r"BOT", u))
        layers = "both" if (top and bot) or "THRU" in (u + val.upper()) and not (top ^ bot) else ("top" if top else "bottom")
        out.setdefault((part, d), (int(m.group(1)), int(m.group(2)), layers))
    return out


def code_table(idx: DxfIndex, box) -> dict[str, list[tuple[int, int]]]:
    """Bottom/top-extra code table: 'CODE' header, then rows 'E  32#@200c/c Layer I+25#@200c/c Layer II'.
    Returns code -> [(dia, spacing) per layer]."""
    texts = idx.texts_in(*box)
    out: dict[str, list[tuple[int, int]]] = {}
    for hdr in [t for t in texts if t.text.strip().upper() in ("CODE", "CODES", "MARK")]:
        h = hdr.height or 200
        for r in texts:
            if r.y >= hdr.y or hdr.y - r.y > 40 * h or abs(r.x - hdr.x) > 40 * h:
                continue
            bars = [(int(a), int(b)) for a, b in DIA_AT.findall(r.text)]
            if not bars:
                continue
            left = [t for t in texts if abs(t.y - r.y) < 0.8 * max(r.height, h * 0.6) and r.x - 15 * h < t.x < r.x
                    and re.fullmatch(r"[A-Z]{1,2}\d?", t.text.strip())]
            if left:
                code = min(left, key=lambda t: r.x - t.x).text.strip().upper()
                out.setdefault(code, bars)
    return out


def code_table_points(idx: DxfIndex, box) -> list[tuple[float, float]]:
    """Positions of the CODE table rows (their bar texts), for the Coverage sheet."""
    texts = idx.texts_in(*box)
    pts = []
    for hdr in [t for t in texts if t.text.strip().upper() in ("CODE", "CODES", "MARK")]:
        h = hdr.height or 200
        pts += [(r.x, r.y) for r in texts if r.y < hdr.y and hdr.y - r.y <= 40 * h and abs(r.x - hdr.x) <= 40 * h and DIA_AT.search(r.text)]
    return pts


def coded_zones(idx: DxfIndex, box, codes: dict[str, list], outline: Polygon | None,
                min_area: float = 1e6, max_area: float = 80e6) -> tuple[list[Zone], list[str]]:
    """Extra-bar zones: closed shapes inside the raft holding one code letter of the code table.
    Shapes holding several codes are region boundaries, not zones."""
    texts = idx.texts_in(*box)
    letters = [t for t in texts if t.text.strip().upper() in codes]
    marks = [t for t in texts if MARK.match(t.text.strip().upper()) and t.text.strip().upper() not in codes]
    notes, zones = [], []
    seen: list[Polygon] = []
    for layer, g in closed_polygons(idx, box, min_area):
        if g.area > max_area or (outline is not None and not outline.buffer(50).contains(g)):
            continue
        if outline is not None and g.area > 0.5 * outline.area:
            continue
        if any(abs(g.area - s.area) < 1e4 and g.centroid.distance(s.centroid) < 50 for s in seen):
            continue
        inside = [t for t in letters if g.buffer(100).contains(Point(t.x, t.y))]
        codes_in = {t.text.strip().upper() for t in inside}
        if len(codes_in) > 1:
            continue
        bx = g.bounds
        near = min(marks, key=lambda t: g.centroid.distance(Point(t.x, t.y)), default=None)
        name = near.text.strip().upper() if near and g.centroid.distance(Point(near.x, near.y)) < 4000 else ""
        if not codes_in:
            # a zone-sized rectangle near a column without a code: report, don't guess
            if near and g.centroid.distance(Point(near.x, near.y)) < 2000 and len(g.exterior.coords) <= 6:
                notes.append(f"Zone {bx[2] - bx[0]:.0f}x{bx[3] - bx[1]:.0f} near {name} has no code letter - not taken off")
            continue
        seen.append(g)
        zones.append(Zone(poly=g, code=codes_in.pop(), name=name, width=bx[2] - bx[0], height=bx[3] - bx[1]))
    # code letters on the plan that no closed shape holds (the code table itself sits beside the plan)
    for t in (letters if outline is not None else []):
        if not outline.buffer(500).contains(Point(t.x, t.y)):
            continue
        if not any(z.poly.buffer(150).contains(Point(t.x, t.y)) for z in zones):
            near = min(marks, key=lambda m_: math.dist((m_.x, m_.y), (t.x, t.y)), default=None)
            where = f" near {near.text.strip().upper()}" if near else ""
            notes.append(f"Code {t.text.strip().upper()}{where}: zone not drawn as a closed shape - not taken off")
    return zones, list(dict.fromkeys(notes))


def union(polys: list[Polygon]):
    return unary_union(polys) if polys else None
