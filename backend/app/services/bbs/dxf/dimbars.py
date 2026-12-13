"""Vijaytech-style 'dimension bars': a DIMENSION whose override text is the bar spec measures the
distribution width; its dimension line crosses the drawn bar(s), each marked with a dot. Bars are
the line / polyline entities crossing the dimension line at right angles. Count = W / s + 1 split
over the drawn bars (alternate lengths), or n for count specs ('5#10 Ext. at Equal Spacing')."""
from __future__ import annotations
import math, re
from dataclasses import dataclass, field

SPEC_AT = re.compile(r"(?:(\d+)\s*L\s*-?\s*)?#\s*(\d{1,2})\s*@\s*(\d{2,3})", re.I)        # #12@300, 6L-#10@100
SPEC_AT2 = re.compile(r"(?:(\d+)\s*L\s*-\s*)?(?<![\d#])(\d{1,2})\s*(?:#|mm|Ø)?\s*@\s*(\d{2,3})\s*C", re.I)  # 10@100C/C, 6L-10@100C/C
SPEC_N = re.compile(r"(\d{1,3})\s*#\s*(\d{1,2})\b")                                       # 5#10
SPEC_NDASH = re.compile(r"(\d{1,3})\s*-\s*(\d{1,2})\s*#")                                 # 2-16#
DIAS = {6, 8, 10, 12, 16, 20, 25, 28, 32, 36, 40}


def clean(t: str) -> str:
    t = t or ""
    t = re.sub(r"\\[ACcFfHhQqTtWw][^;\\]*;", "", t)
    t = t.replace("\\P", " ").replace("%%C", "Ø").replace("%%c", "Ø").replace("{", "").replace("}", "")
    t = re.sub(r"\\[LlOoKk]", "", t)
    return re.sub(r"\s+", " ", t).strip()


def parse_spec(t: str):
    """-> dict(dia, spacing | count, legs, face) or None."""
    u = t.upper()
    face = "top" if re.search(r"\bTOP\b", u) else ("bottom" if re.search(r"BOT", u) else None)
    bw = bool(re.search(r"\bB/?W\b|BOTH WAY", u))
    m = SPEC_AT.search(u)
    if m and int(m.group(2)) in DIAS:
        return dict(dia=int(m.group(2)), spacing=int(m.group(3)), legs=int(m.group(1) or 2), face=face, bw=bw)
    m = SPEC_AT2.search(u)
    if m and int(m.group(2)) in DIAS:
        return dict(dia=int(m.group(2)), spacing=int(m.group(3)), legs=int(m.group(1) or 2), face=face, bw=bw)
    m = SPEC_N.search(u)
    if m and int(m.group(2)) in DIAS:
        return dict(dia=int(m.group(2)), count=int(m.group(1)), face=face, bw=bw)
    return None


@dataclass
class Seg:
    a: tuple
    b: tuple
    layer: str
    owner: int           # index of the entity
    def length(self): return math.dist(self.a, self.b)


@dataclass
class Bar:
    owner: int
    layer: str
    length: float        # full polyline length
    pts: list


@dataclass
class DimGroup:
    text: str
    spec: dict
    width: float
    p1: tuple
    p2: tuple
    line: tuple          # dimension line (a, b)
    layer: str
    bars: list = field(default_factory=list)
    count: int = 0
    note: str = ""


def _dimline(e):
    """Dimension line of a linear / aligned dimension: through defpoint, parallel to p1->p2 (aligned)
    or along the dimension's rotation (rotated)."""
    p1 = (e.dxf.defpoint2.x, e.dxf.defpoint2.y); p2 = (e.dxf.defpoint3.x, e.dxf.defpoint3.y)
    d = (e.dxf.defpoint.x, e.dxf.defpoint.y)
    if e.dimtype & 7 == 0:          # rotated linear
        ang = math.radians(e.dxf.get("angle", 0))
        u = (math.cos(ang), math.sin(ang))
    else:
        L = math.dist(p1, p2) or 1
        u = ((p2[0] - p1[0]) / L, (p2[1] - p1[1]) / L)
    # project p1, p2 on the line through d with direction u
    def proj(p):
        t = (p[0] - d[0]) * u[0] + (p[1] - d[1]) * u[1]
        return (d[0] + t * u[0], d[1] + t * u[1])
    return proj(p1), proj(p2), u


def _cross(a, b, c, d):
    """Intersection point of segments ab and cd, or None."""
    r = (b[0] - a[0], b[1] - a[1]); s = (d[0] - c[0], d[1] - c[1])
    den = r[0] * s[1] - r[1] * s[0]
    if abs(den) < 1e-9: return None
    t = ((c[0] - a[0]) * s[1] - (c[1] - a[1]) * s[0]) / den
    q = ((c[0] - a[0]) * r[1] - (c[1] - a[1]) * r[0]) / den
    if -1e-6 <= t <= 1 + 1e-6 and -1e-6 <= q <= 1 + 1e-6:
        return (a[0] + t * r[0], a[1] + t * r[1])
    return None


def collect(msp, box, dim_layers=None, bar_layer_skip=None):
    """Read spec dimensions, bar candidates and dots inside box."""
    X0, Y0, X1, Y1 = box
    inb = lambda p: X0 <= p[0] <= X1 and Y0 <= p[1] <= Y1
    dims, segs, bars, dots = [], [], [], []
    skip = re.compile(bar_layer_skip or r"DIM|TEXT|ANNO|HATCH|GRID|CENTER|Wall_SS|COL|CUT ?OUT|Cut|TOC|STAIR|AXIS|DEFPOINT", re.I)
    for i, e in enumerate(msp):
        t = e.dxftype()
        if t == "DIMENSION":
            p = (e.dxf.defpoint.x, e.dxf.defpoint.y)
            if not inb(p): continue
            txt = clean(e.dxf.get("text", ""))
            if not txt or txt == "<>": continue
            sp = parse_spec(txt)
            if not sp: continue
            try: w = e.get_measurement()
            except Exception: continue
            if not isinstance(w, (int, float)) or w <= 0: continue
            a, b, u = _dimline(e)
            dims.append(DimGroup(txt, sp, float(w), (e.dxf.defpoint2.x, e.dxf.defpoint2.y), (e.dxf.defpoint3.x, e.dxf.defpoint3.y), (a, b), e.dxf.layer))
        elif t in ("LINE", "LWPOLYLINE", "POLYLINE"):
            if t == "LINE": pts = [(e.dxf.start.x, e.dxf.start.y), (e.dxf.end.x, e.dxf.end.y)]
            elif t == "LWPOLYLINE":
                q = e.get_points("xyb")
                if len(q) == 2 and abs(q[0][2]) > 0.9 and math.dist(q[0][:2], q[1][:2]) < 200:
                    c = ((q[0][0] + q[1][0]) / 2, (q[0][1] + q[1][1]) / 2)
                    if inb(c): dots.append(c)
                    continue
                pts = [(p[0], p[1]) for p in q]
                if e.closed: continue          # outlines, not bars
            else:
                pts = [(v.dxf.location.x, v.dxf.location.y) for v in e.vertices]
            if not any(inb(p) for p in pts): continue
            if skip.search(e.dxf.layer or ""): continue
            L = sum(math.dist(p, q) for p, q in zip(pts, pts[1:]))
            if L < 300: continue
            bars.append(Bar(i, e.dxf.layer, L, pts))
        elif t == "CIRCLE":
            c = (e.dxf.center.x, e.dxf.center.y)
            if inb(c) and e.dxf.radius < 100: dots.append(c)
        elif t == "INSERT" and e.dxf.name.upper() in ("DOT", "DONUT", "_DOT"):
            c = (e.dxf.insert.x, e.dxf.insert.y)
            if inb(c): dots.append(c)
    return dims, bars, dots


def associate(dims, bars, dots, ang_tol=20, tol=60):
    """Attach crossing bars to each spec dimension."""
    import bisect
    for g in dims:
        a, b = g.line
        L = math.dist(a, b) or 1
        u = ((b[0] - a[0]) / L, (b[1] - a[1]) / L)
        ext = 150                       # bars may sit just beyond the arrow
        a2 = (a[0] - u[0] * ext, a[1] - u[1] * ext); b2 = (b[0] + u[0] * ext, b[1] + u[1] * ext)
        hits = []
        for bar in bars:
            for p, q in zip(bar.pts, bar.pts[1:]):
                sl = math.dist(p, q)
                if sl < 200: continue
                v = ((q[0] - p[0]) / sl, (q[1] - p[1]) / sl)
                cosang = abs(u[0] * v[0] + u[1] * v[1])
                if cosang > math.sin(math.radians(ang_tol)): continue   # not perpendicular
                x = _cross(a2, b2, p, q)
                if x is None: continue
                dot = min((math.dist(x, d) for d in dots), default=1e9)
                hits.append((dot, bar, x))
                break
        marked = [h for h in hits if h[0] < tol * 2]
        use = marked or []
        # one bar per owner
        seen = set(); out = []
        for d, bar, x in sorted(use, key=lambda h: h[0]):
            if bar.owner in seen: continue
            seen.add(bar.owner); out.append(bar)
        g.bars = out
        if "count" in g.spec:
            g.count = g.spec["count"]
        else:
            g.count = int(g.width // g.spec["spacing"]) + 1
        if not out: g.note = "no marked bar crosses the dimension line"
    return dims


def bar_counts(dims):
    """Each drawn bar gets the largest share any spec dimension gives it (a bar seen through a fine
    zone inside a coarse zone is one bar group, not two). Returns [(bar, dia, n, [dims])]."""
    best = {}
    for g in dims:
        if not g.bars: continue
        share = g.count / len(g.bars)
        for b in g.bars:
            key = b.owner
            cur = best.get(key)
            if cur is None or share > cur[2]:
                best[key] = [b, g.spec["dia"], share, [g]]
            else:
                cur[3].append(g)
    return list(best.values())
