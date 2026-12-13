"""Slab panels and their representative bars, read from a plan's geometry (no Claude).

How consultants draw slab steel on a framing plan: each panel carries a slab tag (S4 over 150 =
type S4, 150 thick); one panel of each type shows its bars, usually two alternate bars per direction
(each cranked at one end and running on top into the next panel), with a callout "10#@150c/c" whose
leader arrows touch the bars. Bars drawn dashed are top bars. "T/B" next to a callout means the same
mesh top and bottom. Panels of the same type without drawn bars take the type's bars.

This module only reads: faces between supports, tags, physical bars and their callouts.
compute/slab_panels.py turns them into BBS rows.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from shapely.geometry import LineString, Point, Polygon
from shapely.ops import unary_union

from .index import DxfIndex
from .notation import count_note, spaced

SUPPORT_LAYER = re.compile(r"BEAM|COL|WALL|SHEAR", re.I)
SLAB_BAR_LAYER = re.compile(r"SLAB\s*[_\- ]?\s*(STL|STEEL|BAR|REINF|R\.?F)|SLABSTL", re.I)
TAG = re.compile(r"^\s*(S\d{1,2}[A-Z]?)\s*(?:/\s*(\d{3}))?\s*$", re.I)

GAP = 150.0              # beam / column lines closer than 2*GAP are taken as touching
MIN_PANEL_AREA = 1.5e6   # mm2
MIN_PANEL_WIDTH = 900.0  # narrower faces are the strip between a beam's two edge lines


def _pts(e):
    t = e.dxftype()
    try:
        if t == "LINE":
            return [(e.dxf.start.x, e.dxf.start.y), (e.dxf.end.x, e.dxf.end.y)]
        if t == "LWPOLYLINE":
            p = [(q[0], q[1]) for q in e.get_points()]
            return p + [p[0]] if e.closed and len(p) > 2 else p
        if t == "POLYLINE" and not e.is_3d_polyline:
            return [(v.dxf.location.x, v.dxf.location.y) for v in e.vertices]
    except Exception:
        return None
    return None


def _text_box(t) -> Polygon:
    """Approximate extent of a single-line text (width 0.8 h per character), turned by its rotation."""
    from shapely import affinity
    h = t.height or 150
    w = 0.8 * h * max(len(t.text.strip()), 1)
    box = Polygon([(t.x, t.y), (t.x + w, t.y), (t.x + w, t.y + h), (t.x, t.y + h)])
    return affinity.rotate(box, t.rot or 0, origin=(t.x, t.y)) if t.rot else box


def _dashed(e) -> bool:
    lt = (e.dxf.get("linetype", "") or "").upper()
    return any(k in lt for k in ("DASH", "HIDDEN", "DOT"))


def _narrow(p: Polygon) -> bool:
    r = p.minimum_rotated_rectangle.exterior.coords
    return min(math.dist(r[i], r[i + 1]) for i in range(4)) < MIN_PANEL_WIDTH


@dataclass
class Panel:
    poly: Polygon
    tag: str = ""            # slab type, e.g. "S4"
    thickness: int | None = None
    no: int = 0              # 1-based, in reading order (top-left first)


@dataclass
class Bar:
    segs: list               # [(a, b, top)] in drawing order
    dir: str = "X"           # X, Y or D (diagonal)
    dia: int | None = None
    spacing: int | None = None
    count: int | None = None  # "3 NO. 16mm" style bars
    callout: str = ""
    tb: bool = False
    mates: list = field(default_factory=list)

    @property
    def geom(self):
        return unary_union([LineString([a, b]) for a, b, _ in self.segs])

    def _axis(self, a, b) -> bool:
        return self.dir == "D" or abs(a[0] - b[0]) < 2 or abs(a[1] - b[1]) < 2

    def straight(self):
        return [s for s in self.segs if self._axis(s[0], s[1])]

    def cranks(self):
        return [(a, b) for a, b, _ in self.segs if not self._axis(a, b)]

    def bottom_mid(self):
        st = self.straight() or self.segs
        bot = [s for s in st if not s[2]] or st
        a, b, _ = max(bot, key=lambda s: math.dist(s[0], s[1]))
        return ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)

    def all_top(self) -> bool:
        return all(t for *_, t in self.straight())

    def ends(self):
        """Free ends of the bar with the direction pointing out of the bar."""
        pts = [p for a, b, _ in self.segs for p in (a, b)]
        out = []
        for a, b, top in self.segs:
            for p, q in ((a, b), (b, a)):
                if sum(math.dist(p, r) < 10 for r in pts) == 1:
                    out.append((p, (p[0] - q[0], p[1] - q[1]), top))
        return out


@dataclass
class SlabPlan:
    panels: list[Panel]
    bars: list[Bar]
    unpaired_callouts: list[str]
    distribution_dia: int | None = None     # "Distribution bar 8mm# at top" note
    notes: list[str] = field(default_factory=list)

    def panel_at(self, pt) -> Panel | None:
        for p in self.panels:
            if p.poly.contains(Point(pt)):
                return p
        return None


def find_panels(idx: DxfIndex, box) -> list[Panel]:
    """Clear faces between support lines (beam edges, columns, walls)."""
    segs = []
    for e in idx.ents_in(*box, max_rel_size=1.01):
        if SUPPORT_LAYER.search(e.dxf.layer or ""):
            p = _pts(e)
            if p and len(p) >= 2:
                segs.append(LineString(p))
    if not segs:
        return []
    web = unary_union([g.buffer(GAP, cap_style=2, join_style=2) for g in segs])
    holes = [Polygon(r) for g in getattr(web, "geoms", [web]) for r in g.interiors]
    faces = []
    for h in holes:
        p = h.buffer(GAP, join_style=2)
        if p.area >= MIN_PANEL_AREA and not _narrow(p):
            faces.append(p)
    faces.sort(key=lambda p: p.area)
    keep: list[Polygon] = []
    for p in faces:                     # a ring of beams round other panels: keep only what is left
        inner = [q for q in keep if q.representative_point().within(p)]
        if inner:
            p = p.difference(unary_union([q.buffer(2 * GAP) for q in inner]))
            if p.geom_type == "MultiPolygon":
                p = max(p.geoms, key=lambda g: g.area)
            if p.area < MIN_PANEL_AREA or p.area < 0.6 * p.minimum_rotated_rectangle.area or _narrow(p):
                continue
        keep.append(p)
    keep.sort(key=lambda p: (-round(p.centroid.y / 1000), p.centroid.x))
    return [Panel(poly=p, no=k + 1) for k, p in enumerate(keep)]


def _tags(idx: DxfIndex, box, with_height: bool = False) -> list[tuple]:
    """Slab tags: a text "S4" (or "S4/150") with its thickness "150" just below it. Tags are often
    loose attribute definitions, whose tag name is what is shown."""
    items = []
    for e in idx.ents_in(*box, max_rel_size=1.01):
        if e.dxftype() == "ATTDEF":
            ins = e.dxf.insert
            items.append(((e.dxf.tag or "").strip(), ins.x, ins.y, e.dxf.get("height", 100) or 100))
    for t in idx.texts_in(*box):
        items.append((t.text.strip(), t.x, t.y, t.height or 100))
    nums = [(int(s), x, y) for s, x, y, _ in items if re.fullmatch(r"\d{3}", s)]
    out = []
    for s, x, y, h in items:
        m = TAG.match(s)
        if not m:
            continue
        th = int(m.group(2)) if m.group(2) else None
        if th is None:
            near = [n for n in nums if 0 < y - n[2] < 4 * h and abs(n[1] - x) < 4 * h]
            if near:
                th = min(near, key=lambda n: math.dist((n[1], n[2]), (x, y)))[0]
        out.append((m.group(1).upper(), th, x, y, h) if with_height else (m.group(1).upper(), th, x, y))
    return out


def _bars(idx: DxfIndex, box) -> list[Bar]:
    pieces = []
    for e in idx.ents_in(*box, max_rel_size=1.01):
        if e.dxftype() == "INSERT" or not SLAB_BAR_LAYER.search(e.dxf.layer or ""):
            continue
        p = _pts(e)
        if p and len(p) >= 2:
            pieces.append((p, _dashed(e)))
    parent = list(range(len(pieces)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for i, (a, _) in enumerate(pieces):          # pieces sharing an end point are one bar
        for j in range(i):
            b = pieces[j][0]
            if any(math.dist(u, v) < 10 for u in (a[0], a[-1]) for v in (b[0], b[-1])):
                parent[find(i)] = find(j)
    groups: dict[int, list] = {}
    for i in range(len(pieces)):
        groups.setdefault(find(i), []).append(pieces[i])
    bars = []
    for g in groups.values():
        segs = [(a, b, dashed) for p, dashed in g for a, b in zip(p, p[1:]) if math.dist(a, b) > 1]
        if not segs:
            continue
        a, b, _ = max(segs, key=lambda s: math.dist(s[0], s[1]))
        dx, dy = abs(b[0] - a[0]), abs(b[1] - a[1])
        d = "X" if dy < 0.2 * dx else ("Y" if dx < 0.2 * dy else "D")
        bar = Bar(segs=segs, dir=d)
        if bar.geom.length > 400:
            bars.append(bar)
    return bars


def _pair_callouts(idx: DxfIndex, box, bars: list[Bar]) -> list[tuple[str, float, float]]:
    """Leader first: a callout's underline, or a leader line starting at it, ends in arrow blocks
    lying on the bars it names. Callouts with no leader take the nearest bars nobody claimed."""
    ents = list(idx.ents_in(*box, max_rel_size=1.01))
    arrows = [(e.dxf.insert.x, e.dxf.insert.y) for e in ents
              if e.dxftype() == "INSERT" and "ARROW" in (e.dxf.name or "").upper()]
    leaders = [p for e in ents if e.dxftype() in ("LINE", "LWPOLYLINE") and not SLAB_BAR_LAYER.search(e.dxf.layer or "")
               and not SUPPORT_LAYER.search(e.dxf.layer or "") and (p := _pts(e)) and len(p) == 2]
    texts = idx.texts_in(*box)
    tbs = [(t.x, t.y) for t in texts if t.text.strip().upper() in ("T/B", "T & B", "T&B", "TOP & BOTTOM")]
    callouts = [t for t in texts if spaced(t.text)]
    unpaired, pending = [], []

    def assign(t, mine):
        dia, spacing = spaced(t.text)[0]
        h = t.height or 150
        tb = any(math.dist(q, (t.x, t.y)) < 8 * h for q in tbs) or bool(re.search(r"T\s*[/&]\s*B", t.text, re.I))
        for b in mine:
            b.dia, b.spacing, b.callout, b.tb, b.mates = dia, spacing, t.text.strip(), tb, mine

    for t in callouts:
        h = t.height or 150
        uy, x0, x1 = t.y - 0.3 * h, t.x, t.x + 12 * h
        hits = [a for a in arrows if abs(a[1] - uy) < 0.2 * h and x0 < a[0] < x1 + 3 * h]
        for ln in leaders:
            for top, bot in ((ln[0], ln[1]), (ln[1], ln[0])):
                if abs(top[1] - uy) < 0.2 * h and x0 < top[0] < x1 and math.dist(top, bot) > h:
                    hits += [a for a in arrows if math.dist(a, bot) < 120] or [bot]
        mine = [b for b in bars if b.dia is None and any(b.geom.distance(Point(a)) < 12 for a in hits)]
        if mine:
            assign(t, mine)
        else:
            pending.append(t)
    # callouts with no leader: the nearest free bars, measured from the text's extent (a callout written
    # beside a bar ends near it, its insertion point can be a callout's length away)
    # A callout sits along the bar it names: bars parallel to the text come first, and the callout
    # closest to its parallel bar claims it first (a stacked pair: the lower one names the bar it sits on)
    def along(t) -> str:
        r = (t.rot or 0) % 180
        return "Y" if 45 < r < 135 else "X"

    def parallel_d(t) -> float:
        box = _text_box(t)
        return min((b.geom.distance(box) for b in bars if b.dia is None and b.dir == along(t)), default=1e12)

    late = []
    for t in sorted(pending, key=parallel_d):
        h = t.height or 150
        box = _text_box(t)
        free = sorted((b for b in bars if b.dia is None and b.dir != "D"),
                      key=lambda b: (b.dir != along(t) or b.geom.distance(box) >= 4 * h, b.geom.distance(box)))
        if free and free[0].geom.distance(box) < 4 * h:
            d0 = free[0].geom.distance(box)
            assign(t, [b for b in free if b.geom.distance(box) < d0 + 120 and b.dir == free[0].dir])
        else:
            late.append(t)
    # SL6: two callouts stacked where the bars cross ("10#@150c/c" over "10#@175c/c") name the two
    # directions: one that found no bar of its own takes the free bars crossing its partner's
    for t in late:
        h = t.height or 150
        mates = [o for o in callouts if o is not t and abs(o.x - t.x) < 2 * h and abs(o.y - t.y) < 4 * h]
        named = {b.dir for o in mates for b in bars if b.callout == o.text.strip() and b.mates
                 and min(b.geom.distance(_text_box(o)), 1e9) < 6 * h}
        box = _text_box(t)
        other = [b for b in bars if b.dia is None and b.dir in ("X", "Y") and named and b.dir not in named
                 and b.geom.distance(box) < 12 * h]
        if len(named) == 1 and other:
            d0 = min(b.geom.distance(box) for b in other)
            assign(t, [b for b in other if b.geom.distance(box) < d0 + 400])
        else:
            unpaired.append((t.text.strip(), t.x, t.y))
    for t in texts:                               # "3 NO. 16mm" next to diagonal (trimmer / corner) bars
        cn = count_note(t.text)
        if cn:
            diag = [b for b in bars if b.dir == "D" and b.dia is None and b.geom.distance(Point(t.x, t.y)) < 25 * (t.height or 150)]
            for b in diag:
                b.dia, b.callout, b.mates = cn[1], t.text.strip(), diag
                b.count = 1 if len(diag) == cn[0] else cn[0]
    return unpaired


def read_slab_plan(idx: DxfIndex, box) -> SlabPlan | None:
    """None when the sheet has no slab-steel layer with called-out bars."""
    bars = _bars(idx, box)
    if not bars:
        return None
    unpaired = _pair_callouts(idx, box, bars)
    if not any(b.dia for b in bars):
        return None
    panels = find_panels(idx, box)
    if panels:                                 # keep only callouts on the plan itself
        area = unary_union([p.poly for p in panels]).envelope
        unpaired = [(s, x, y) for s, x, y in unpaired if area.contains(Point(x, y))]
    unpaired = [s for s, _, _ in unpaired]
    for tag, th, x, y in _tags(idx, box):
        for p in panels:
            if p.poly.contains(Point(x, y)) and not p.tag:
                p.tag, p.thickness = tag, th
    dist = None
    for t in idx.texts_in(*box):
        m = re.search(r"DISTRIBUTION\s*BAR\S*\s*(\d{1,2})\s*(?:mm|#)", t.text, re.I)
        if m:
            dist = int(m.group(1))
    return SlabPlan(panels=panels, bars=bars, unpaired_callouts=unpaired, distribution_dia=dist)


def drawing_materials(idx: DxfIndex, box) -> tuple[int | None, int | None, float | None]:
    """Concrete grade for slabs, steel grade and slab cover from the sheet's notes, if written
    (e.g. 'For Beam & Slab= M30', 'TMT Bar Fe 550D', 'Clear cover to slab 20mm')."""
    from .. import is_code
    texts = [t.text for t in idx.texts_in(*box)]
    slab_lines = [t for t in texts if re.search(r"SLAB", t, re.I) and re.search(r"\bM\s?\d{2}\b", t)]
    fck = is_code.grade_from_text(" ".join(slab_lines)) if slab_lines else None
    fy = next((v for t in texts if (v := is_code.steel_from_text(t))), None)
    cover = None
    for t in texts:
        if re.search(r"COVER", t, re.I) and re.search(r"SLAB", t, re.I):
            m = re.search(r"(\d{2})\s*(?:mm|MM)", t)
            if m:
                cover = float(m.group(1))
    return fck, fy, cover
