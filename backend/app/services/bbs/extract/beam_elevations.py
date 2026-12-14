"""Code-first beam elevation reader (BM1, BM2, BM3 of the change list). No Claude call.

Reads beam elevations drawn as geometry plus text, and returns the same BeamLineExtract the Claude reader
returns, so compute/beams.py and the preset do the cut lengths. What it needs to see (it reports when
that does not hold):

  label        a beam mark with its size, 'B21(230X600)'; consecutive labels of one mark = sections (BM2)
  extent       the chain of stirrup dimensions ('[2-L] 8#As per Sch.') next to the label: the beam's ends
  bars         polylines / lines on bar layers (roles below); a segment is horizontal when |dx| > 2|dy|.
               A vertical end piece is a bent leg; a slanted one is a plain end
  callouts     'n-d' texts tied to their bar through a leader (polyline, line or LEADER) whose one end is
               at the text and the other on the bar; THRU / CONT callouts take the face's through bar
  supports     column / wall lines across the beam give the clear spans; beams sitting on beams use
               the cross-beam sections when fewer than two supports are found

Layer names are roles, never code: DEFAULT_ROLES match the names seen so far, and a preset's
`layer_roles` (role -> regex) replaces any of them. The job reports which layers matched each role.
Horizontal lengths come from the dimensions (hscale); drawn heights are never used for lengths, because
elevations are often drawn with an exaggerated vertical scale."""
from __future__ import annotations

import math
import re
import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from ..dxf.index import DxfIndex, clean_text
from ..dxf.notation import Callout, bar_runs, member_mark, parse, stirrup
from ..models import BeamBar, BeamLineExtract, BeamSpan, StirrupZone

DEFAULT_ROLES = {
    "bar": r"^(STEEL|MAIN\s*BARS?|(MAIN\s*)?REINF(ORCEMENT|\.)?|BARS?|BEAM\s*STEEL|THRU\s*BARS?)$",
    "extra_top": r"TOP\s*EXTRA|EXTRA\s*TOP",
    "extra_bottom": r"BOTT?OM\s*EXTRA|EXTRA\s*BOTT?OM",
    "extra": r"^(EXT(RA)?\.?\s*(STEEL|BARS?))$",          # face taken from where it is drawn
    "leader": r"^(ARROW|ARROWS|LEADERS?)$",
    "beam_edge": r"BEAM\s*COVER|BEAM\s*OUTLINE|BEAM\s*EDGE",
    "support": r"^([A-Z]+\s+)?(COLUMN|COLUMNS|RCC\s*WALL|WALL|SHEAR\s*WALL)$",
    "cross_beam": r"CRO+S+E?[\s\-]*BEAM",
}
def _stirrup_no_legs(text: str) -> dict | None:
    """A stirrup dimension written without legs ('#8@200C/C'): one spec with a dia and a spacing and
    nothing else. Legs are taken as 2 and the read says so."""
    n = parse(clean_text(text))
    if len(n.specs) != 1:
        return None
    s = n.specs[0]
    if not (s.dia and s.spacing) or s.count:
        return None
    return dict(legs=2, dia=s.dia, spacing=s.spacing, per_schedule=False, legs_assumed=True)


def _label(text: str):
    """An elevation label: a beam mark with its section size(s) in brackets ('B21(230X600)',
    'B6(600X825)(600X600)', 'B-2A 230X600'), read by the shared mark parser (NT10). Sizes 'AS/SECTION' are not elevations."""
    mk = member_mark(clean_text(text))
    # sizes in brackets ('B21(230X600)'), or written straight after the mark ('B-2A 230X600')
    return mk if mk and mk.sizes and all(d for _, d in mk.sizes) else None


@dataclass
class Piece:
    """A drawn bar: its horizontal run and what happens at each end."""
    layer: str
    role: str
    x0: float
    x1: float
    y: float
    left: str = "straight"          # straight | bent
    right: str = "straight"
    pts: list = field(default_factory=list)

    @property
    def length(self) -> float:
        return self.x1 - self.x0


# used only when no layer matches the role's own pattern: a plain 'BEAM' layer is the elevation outline
# in some offices and plan beams in others
FALLBACK_ROLES = {"beam_edge": r"^BEAMS?$"}


def roles_of(layers, overrides: dict | None = None) -> dict[str, set[str]]:
    rx = {k: re.compile(v, re.I) for k, v in {**DEFAULT_ROLES, **(overrides or {})}.items()}
    out = {k: set() for k in rx}
    for lay in set(layers):
        for k, r in rx.items():
            if r.search(lay.strip()):
                out[k].add(lay)
                break
    taken = set().union(*out.values())
    for k, pat in FALLBACK_ROLES.items():
        if not out.get(k) and not (overrides and k in overrides):
            out[k] = {l for l in set(layers) if l not in taken and re.search(pat, l.strip(), re.I)}
    return out


def _pts(e) -> list[tuple[float, float]]:
    t = e.dxftype()
    try:
        if t == "LINE":
            return [(e.dxf.start.x, e.dxf.start.y), (e.dxf.end.x, e.dxf.end.y)]
        if t == "LWPOLYLINE":
            p = [tuple(q[:2]) for q in e.get_points("xy")]
            return p + [p[0]] if e.closed and len(p) > 2 else p
        if t == "POLYLINE":
            return [(v.dxf.location.x, v.dxf.location.y) for v in e.vertices]
        if t == "LEADER":
            return [tuple(v)[:2] for v in e.vertices]
    except Exception:       # noqa: BLE001 - a broken entity is skipped
        return []
    return []


def _piece(pts, layer, role, min_leg: float) -> Piece | None:
    """Horizontal run of a drawn bar and its end conditions."""
    segs = list(zip(pts, pts[1:]))
    hor = [(a, b) for a, b in segs if abs(b[0] - a[0]) > 2 * abs(b[1] - a[1]) and abs(b[0] - a[0]) > 0]
    if not hor:
        return None
    xs = [p[0] for a, b in hor for p in (a, b)]
    x0, x1 = min(xs), max(xs)
    y = statistics.mean(p[1] for a, b in hor for p in (a, b))
    pc = Piece(layer, role, x0, x1, y, pts=pts)
    for end in (0, -1):
        a, b = (segs[0][1], segs[0][0]) if end == 0 else (segs[-1][0], segs[-1][1])
        dx, dy = b[0] - a[0], b[1] - a[1]
        if abs(dy) > 2 * abs(dx) and abs(dy) >= min_leg:
            x_end = a[0]
            side = "left" if abs(x_end - x0) < abs(x_end - x1) else "right"
            setattr(pc, side, "bent")
    return pc


def _merge_lines(pieces: list[Piece], verticals: list, tol: float) -> list[Piece]:
    """Bars drawn as separate LINE pieces: join collinear horizontal pieces, and take a vertical line that
    starts at a run end as its leg."""
    out: list[Piece] = []
    for p in sorted(pieces, key=lambda p: (round(p.y / tol), p.x0)):
        q = out[-1] if out else None
        if q and q.layer == p.layer and abs(q.y - p.y) < tol and p.x0 <= q.x1 + tol:
            q.x1 = max(q.x1, p.x1)
            q.right = p.right if p.x1 >= q.x1 else q.right
        else:
            out.append(p)
    for p in out:
        for (a, b) in verticals:
            for side, x in (("left", p.x0), ("right", p.x1)):
                if abs(a[0] - x) < tol and (abs(a[1] - p.y) < tol or abs(b[1] - p.y) < tol):
                    setattr(p, side, "bent")
    return out


def _dist_seg(pt, a, b) -> float:
    L2 = (b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2
    u = 0 if L2 == 0 else max(0.0, min(1.0, ((pt[0] - a[0]) * (b[0] - a[0]) + (pt[1] - a[1]) * (b[1] - a[1])) / L2))
    return math.dist(pt, (a[0] + u * (b[0] - a[0]), a[1] + u * (b[1] - a[1])))


def _dist_piece(pt, p: Piece) -> float:
    return min((_dist_seg(pt, a, b) for a, b in zip(p.pts, p.pts[1:])), default=1e18)


@dataclass
class ReadBeam:
    """One elevation as read, with what was used (for the review list and tests)."""
    mark: str
    sections: list[tuple[int, int]]
    line: BeamLineExtract | None
    notes: list[str] = field(default_factory=list)
    total_mm: float = 0.0
    hscale: float = 1.0             # mm per model unit along the beam (from its stirrup dimensions)


def read_elevations(idx: DxfIndex, box, roles_override: dict | None = None, cover: float = 25.0) -> tuple[list[ReadBeam], dict]:
    """All beam elevations inside box (a sheet). Returns the beams and a report {role: layers matched, ...}."""
    ents = idx.ents_in(*box)
    roles = roles_of([e.dxf.layer for e in ents], roles_override)
    role_of = {lay: r for r, ls in roles.items() for lay in ls}
    texts = [t for t in idx.texts_in(*box)]
    dims = idx.dims_in(*box)
    hs = [t.height for t in texts if t.height > 0]
    h = statistics.median(hs) if hs else 100.0

    # ---------------------------------------------------------------- labels and their stirrup chains
    labels = []
    for t in texts:
        mk = _label(t.text)
        if mk:
            labels.append(dict(mark=mk.key, secs=[(b, d) for b, d in mk.sizes], x=t.x, y=t.y, h=t.height or h, text=t.text))
    ring_dims = []
    for d in dims:
        st = stirrup(d.text) or _stirrup_no_legs(d.text)
        if st and d.value and d.value > 0:
            x0, x1 = sorted((d.p1[0], d.p2[0]))
            ring_dims.append(dict(x0=x0, x1=x1, y=d.p0[1], meas=d.value, spec=st, text=d.text))
    # one elevation may carry its mark once per section (BM2): labels of one mark in one band of height,
    # with no other mark's label between them, are one beam; its sections run left to right
    groups = []
    for lab in sorted(labels, key=lambda l: l["x"]):
        band = 4 * lab["h"]
        for g in groups:
            if g["mark"] != lab["mark"] or abs(g["y"] - lab["y"]) > band:
                continue
            between = [o for o in labels if o["mark"] != lab["mark"] and g["x_last"] < o["x"] < lab["x"]
                       and abs(o["y"] - lab["y"]) < band / 2]
            if not between:
                g["secs"] += lab["secs"]
                g["x_last"] = lab["x"]
                g["xs"].append(lab["x"])
                g["placed"] += [(lab["x"], sz) for sz in lab["secs"]]
                g["y"] = min(g["y"], lab["y"])
                break
        else:
            groups.append(dict(lab, secs=list(lab["secs"]), x_last=lab["x"], xs=[lab["x"]],
                               placed=[(lab["x"], sz) for sz in lab["secs"]]))
    beams: list[ReadBeam] = []
    report = dict(roles={k: sorted(v) for k, v in roles.items()}, labels=len(labels), ring_dims=len(ring_dims))
    found = []
    for g in groups:
        lh = g["h"]
        near = [d for d in ring_dims if 0 < d["y"] - g["y"] < 8 * lh
                and any(d["x0"] - 2 * lh <= x <= d["x1"] for x in g["xs"])]
        if not near:
            beams.append(ReadBeam(g["mark"], g["secs"], None, ["no stirrup dimension chain next to the label: not read"]))
            continue
        d0 = min(near, key=lambda d: d["y"] - g["y"])
        chain = [d0]
        lo, hi, changed = d0["x0"], d0["x1"], True
        while changed:
            changed = False
            for d in ring_dims:
                if d in chain or abs(d["y"] - d0["y"]) > lh:
                    continue
                if abs(d["x0"] - hi) < 0.05 * lh + 5 and d["x1"] > hi:
                    chain.append(d); hi = d["x1"]; changed = True
                elif abs(d["x1"] - lo) < 0.05 * lh + 5 and d["x0"] < lo:
                    chain.append(d); lo = d["x0"]; changed = True
        chain.sort(key=lambda d: d["x0"])
        g["span_marks"] = [(x, g["mark"]) for x in g["xs"]]
        found.append((g, chain))
    sup = [(min(p[0] for p in pts), max(p[0] for p in pts), min(p[1] for p in pts), max(p[1] for p in pts))
           for e in ents if role_of.get(e.dxf.layer) == "support" and (pts := _pts(e))]
    found = _join_spans(found, sup)
    # span-by-span drawings (most labels carry a span letter, B-1A ...): a continuous bar's callout is
    # repeated at each span on every beam of the sheet, joined or not
    span_style = len(labels) >= 4 and sum(1 for l in labels if SPAN_SUFFIX.search(l["mark"])) >= 0.6 * len(labels)
    report["span_by_span"] = span_style
    for g, chain in found:
        if span_style or "base_of" in g:
            g["span_style"] = True
        lh = g["h"]
        d0 = min(chain, key=lambda d: d["y"] - g["y"])
        lo, hi = chain[0]["x0"], chain[-1]["x1"]
        hscale = statistics.median(d["meas"] / max(d["x1"] - d["x0"], 1e-6) for d in chain)
        # vertical reach: up to the next label row above that overlaps this beam
        above = [l["y"] for l in labels if l["y"] > d0["y"] and l["x"] < hi and l["x"] > lo - 3 * lh
                 and not (l["x"] in g["xs"] and (l["mark"] in (g["mark"], g.get("base_of")) or abs(l["y"] - g["y"]) < lh))]
        y_top = min(above) - 0.3 * lh if above else d0["y"] + 25 * lh
        bx = (lo - 0.5 * lh, d0["y"] - 0.5 * lh, hi + 0.5 * lh, y_top)
        beams.append(_read_one(g, chain, bx, ents, texts, role_of, hscale, cover, lh))
        beams[-1].hscale = hscale
    report["read"] = sum(1 for b in beams if b.line)
    report["hscale"] = statistics.median([b.hscale for b in beams if b.line] or [1.0])
    report["label_points"] = [(l["x"], l["y"]) for l in labels]
    return beams, report


def _zones_into_spans(spans: list[BeamSpan], supports: list[float], hscale: float, lh: float) -> list[BeamSpan]:
    """Stirrup dimensions that meet with no support drawn at the joint are zones of one span ('#10@100'
    at the ends, '#10@200' in the middle): one span with its zones and their lengths."""
    out: list[BeamSpan] = []
    for sp in spans:
        if out:
            pv = out[-1]
            joint = sp.x_start
            if (abs(pv.x_end - joint) <= 0.05 * lh + 5 and pv.mark == sp.mark
                    and (pv.width_mm, pv.depth_mm) == (sp.width_mm, sp.depth_mm)
                    and not any(abs(x - joint) <= 0.5 * lh for x in supports)):
                if len(pv.stirrup_zones) == 1 and pv.stirrup_zones[0].length_mm is None:
                    pv.stirrup_zones[0].length_mm = round((pv.x_end - pv.x_start) * hscale)
                z = sp.stirrup_zones[0].model_copy(update=dict(length_mm=round((sp.x_end - sp.x_start) * hscale)))
                pv.stirrup_zones.append(z)
                pv.x_end = sp.x_end
                continue
        out.append(sp.model_copy(deep=True))
    return out


SPAN_SUFFIX = re.compile(r"(\d)[A-Z]{1,2}$")


def _join_spans(found: list, sup: list) -> list:
    """BM2, span-by-span labels: a continuous beam whose spans are labelled one by one (B-1A, B-1B, ...)
    has one stirrup dimension per span, broken only at the supports. Neighbouring labels of one base mark
    in one row are one beam when the gap between their dimension chains is a drawn support; the beam takes
    the base mark and each span keeps its own label."""
    found = sorted(found, key=lambda t: (round(t[1][0]["y"]), t[1][0]["x0"]))
    out = []
    for g, chain in found:
        if out:
            pg, pc = out[-1]
            base, pbase = SPAN_SUFFIX.sub(r"\1", g["mark"]), SPAN_SUFFIX.sub(r"\1", pg.get("base_of", pg["mark"]))
            lh = g["h"]
            lo, hi = chain[0]["x0"], pc[-1]["x1"]
            gap_ok = -5 <= lo - hi <= 8 * lh and any(
                a <= hi + 0.1 * lh and b >= lo - 0.1 * lh and c <= chain[0]["y"] + 20 * lh and d >= chain[0]["y"] - 20 * lh
                for a, b, c, d in sup) if lo - hi > 5 else -5 <= lo - hi <= 5
            if (base == pbase and base != g["mark"] and SPAN_SUFFIX.search(pg.get("base_of", pg["mark"])) and abs(chain[0]["y"] - pc[0]["y"]) < lh and gap_ok):
                pg.setdefault("base_of", pg["mark"])
                pg["mark"] = base
                pg["secs"] = pg["secs"] + g["secs"]
                pg["xs"] = pg["xs"] + g["xs"]
                pg["placed"] = pg["placed"] + g["placed"]
                pg["span_marks"] = pg["span_marks"] + g["span_marks"]
                out[-1] = (pg, pc + chain)
                continue
        out.append((g, chain))
    return out


def _inside(p, bx) -> bool:
    return bx[0] <= p[0] <= bx[2] and bx[1] <= p[1] <= bx[3]


def _read_one(g, chain, bx, ents, texts, role_of, hscale, cover, lh) -> ReadBeam:
    mark, secs = g["mark"], g["secs"]
    notes: list[str] = []
    x_lo, x_hi = chain[0]["x0"], chain[-1]["x1"]
    total = sum(d["meas"] for d in chain)
    wide = (bx[0] - 10 * lh, bx[1], bx[2] + 10 * lh, bx[3])     # an outline may run past the dimensions
    E = [e for e in ents if e.dxf.layer in role_of and (pts := _pts(e)) and all(_inside(p, wide) for p in pts)]
    by_role = defaultdict(list)
    for e in E:
        by_role[role_of[e.dxf.layer]].append(e)
    # outline of the elevation: top / bottom of the beam (drawn scale)
    # the outline nearest above the stirrup dimension is this beam's; anything drawn well above it belongs
    # to the elevation above (labels of that row need not overlap this beam in x)
    def overlap(e):
        xs = [p[0] for p in _pts(e)]
        return min(max(xs), x_hi) - max(min(xs), x_lo)
    edges = sorted(by_role["beam_edge"], key=lambda e: min(p[1] for p in _pts(e)))
    seeds = [e for e in edges if overlap(e) > 0.3 * (x_hi - x_lo)]
    if seeds:
        edges.remove(seeds[0])
        edges.insert(0, seeds[0])
    if seeds:
        # the lowest outline piece and every piece joined to it (a stepped outline comes in pieces)
        group, rest = [edges[0]], edges[1:]
        grown = True
        while grown:
            grown = False
            gp = [p for e in group for p in _pts(e)]
            for e in list(rest):
                if any(math.dist(p, q) < 0.1 * lh for p in (_pts(e)[0], _pts(e)[-1]) for q in gp):
                    group.append(e); rest.remove(e); grown = True
        edges = group
    edge_y = [p[1] for e in edges for p in _pts(e)]
    if edge_y:
        # x: the outline's ends (an outline may run past the stirrup dimensions); y: callouts sit within a
        # few text heights of it
        ex = [p[0] for e in edges for p in _pts(e)]
        reach = max(edge_y) + 6 * lh
        bx = (min(ex) - 0.5 * lh, bx[1], max(ex) + 0.5 * lh, min(bx[3], reach))
    else:
        bx = (x_lo - 0.5 * lh, bx[1], x_hi + 0.5 * lh, bx[3])
    def keep(e):
        pts = _pts(e)
        if all(_inside(p, bx) for p in pts):
            return True
        # a drawn bar may run on past the outline into the next part: kept when most of it is in this beam
        if role_of[e.dxf.layer] not in ("bar", "extra_top", "extra_bottom", "extra") or not all(bx[1] <= p[1] <= bx[3] for p in pts):
            return False
        xs = [p[0] for p in pts]
        return max(xs) - min(xs) > 0 and (min(max(xs), bx[2]) - max(min(xs), bx[0])) >= 0.8 * (max(xs) - min(xs))
    E = [e for e in E if keep(e)]
    by_role = defaultdict(list)
    for e in E:
        by_role[role_of[e.dxf.layer]].append(e)
    pieces: list[Piece] = []
    verticals = []
    min_leg = 0.6 * lh
    for role in ("bar", "extra_top", "extra_bottom", "extra"):
        line_pieces = []
        for e in by_role[role]:
            pts = _pts(e)
            if e.dxftype() == "LINE" and abs(pts[1][1] - pts[0][1]) > 2 * abs(pts[1][0] - pts[0][0]):
                verticals.append((pts[0], pts[1]) if pts[0][1] < pts[1][1] else (pts[1], pts[0]))
                continue
            pc = _piece(pts, e.dxf.layer, role, min_leg)
            if pc and pc.length > 1.5 * lh:
                (line_pieces if e.dxftype() == "LINE" else pieces).append(pc)
        pieces += _merge_lines(line_pieces, verticals, 0.1 * lh + 5)
    uniq: list[Piece] = []
    for pc in pieces:                       # the same bar drawn twice (copied entities) is one bar
        if not any(q.role == pc.role and abs(q.x0 - pc.x0) < 1 and abs(q.x1 - pc.x1) < 1 and abs(q.y - pc.y) < 1 for q in uniq):
            uniq.append(pc)
    if len(uniq) < len(pieces):
        notes.append(f"{len(pieces) - len(uniq)} bar(s) drawn twice on top of each other: taken once")
    pieces = uniq
    bar_y = [p.y for p in pieces if p.role == "bar"]
    if edge_y:
        y_bot, y_top = min(edge_y), max(edge_y)
    elif bar_y:
        y_bot, y_top = min(bar_y), max(bar_y)
        notes.append("no beam outline: faces taken from the through bars")
    else:
        return ReadBeam(mark, secs, None, notes + ["no bars drawn: not read"], total)
    y_mid = (y_bot + y_top) / 2
    # leaders
    # a LEADER entity's first vertex is its arrow tip; a drawn polyline's tip is the end away from the text
    leaders = [(_pts(e), e.dxftype() == "LEADER") for e in by_role["leader"]]
    # callouts
    calls = []
    for t in texts:
        if not _inside((t.x, t.y), bx):
            continue
        c = bar_runs(clean_text(t.text))
        bad = parse(clean_text(t.text)).issues
        if bad:
            notes.append(f"'{clean_text(t.text)}' not taken off: " + "; ".join(bad))
        if c and t.x > x_hi:
            notes.append(f"'{c.text}' starts past the beam's end (x={t.x:.0f}): belongs to the next part - not taken off")
            continue
        if c and not _label(t.text):
            calls.append(dict(c=c, x=t.x, y=t.y, h=t.height or lh, bar=None))

    def linked_piece(cl):
        tp = (cl["x"], cl["y"])
        # a THRU callout points at a through bar; any other callout at an extra if its leader reaches one
        want = ("bar",) if cl["c"].thru else ("extra_top", "extra_bottom", "extra", "bar")
        best = None
        for L, is_leader in leaders:
            if len(L) < 2:
                continue
            ends = [L[0], L[-1]]
            dt = min(math.dist(tp, e) for e in ends)
            if dt > 4 * cl["h"]:
                continue
            far = L[0] if is_leader else max(ends, key=lambda e: math.dist(tp, e))
            for i, p in enumerate(pieces):
                dd = _dist_piece(far, p)
                if p.role in want and dd < 0.6 * cl["h"]:
                    key = (want.index(p.role), dt, dd)
                    if best is None or key < best[0]:
                        best = (key, i)
        return best[1] if best else None

    for cl in calls:
        cl["bar"] = linked_piece(cl)
    # sections along the chain: one label size per ring dimension, the last size repeated
    # each stirrup dimension takes the section whose label lies under it; else the sizes in order
    sec_of = []
    placed = g.get("placed") or []
    for k, d in enumerate(chain):
        under = [sz for x, sz in placed if d["x0"] - 0.5 * lh <= x <= d["x1"]]
        bw, D = under[0] if under else (secs[k] if k < len(secs) else secs[-1])
        sec_of.append((d, bw, D))
    off = [sz for x, sz in placed if not any(d["x0"] - 0.5 * lh <= x <= d["x1"] for d in chain)]
    if off:
        notes.append(f"section(s) {', '.join(f'{b}x{D}' for b, D in off)} labelled outside the stirrup dimensions: not taken off")
    elif not placed and len(secs) > 1 and len(chain) != len(secs):
        notes.append(f"{len(secs)} section sizes on the label, {len(chain)} stirrup dimensions: sizes taken in order")
    # supports: column / wall lines across the beam, and cross-beam sections
    sup_x = sorted({round(p[0]) for e in by_role["support"] for p in _pts(e)
                    if abs(_pts(e)[0][0] - _pts(e)[-1][0]) < 1 and x_lo - 5 <= p[0] <= x_hi + 5})
    cross = []
    for e in by_role["cross_beam"]:
        xs = [p[0] for p in _pts(e)]
        if max(xs) - min(xs) > 0.2 * lh:
            cross.append((min(xs), max(xs)))
    cross = sorted(set((round(a), round(b)) for a, b in cross))
    spans: list[BeamSpan] = []
    assumed = sorted({d["text"] for d, _, _ in sec_of if d["spec"].get("legs_assumed")})
    if assumed:
        notes.append(f"stirrup legs not written ({', '.join(assumed)}): 2 legs taken")
    for d, bw, D in sec_of:
        blocks = []
        for x in [x for x in sup_x if d["x0"] - 5 <= x <= d["x1"] + 5]:
            if blocks and x - blocks[-1][1] <= 1000 / hscale:
                blocks[-1][1] = x
            else:
                blocks.append([x, x])
        blocks = [b for b in blocks if (b[1] - b[0]) * hscale >= 150]
        if len(blocks) < 2:
            blocks = sorted(blocks + [list(c) for c in cross if d["x0"] - 5 <= c[0] <= d["x1"] + 5])
        edges = [d["x0"]] + [v for b in blocks for v in b] + [d["x1"]]
        st = d["spec"]
        for i in range(0, len(edges) - 1, 2):
            a, b = edges[i], edges[i + 1]
            if (b - a) * hscale > 250:
                sm = [m_ for x, m_ in g.get("span_marks", []) if d["x0"] - 0.5 * lh <= x <= d["x1"]]
                spans.append(BeamSpan(mark=sm[0] if sm else mark, width_mm=bw, depth_mm=D, x_start=a, x_end=b,
                                      stirrup_zones=[StirrupZone(code=None, dia=st["dia"], legs=st["legs"],
                                                                 spacing_mm=st["spacing"], length_mm=None)]))
    if not spans:
        return ReadBeam(mark, secs, None, notes + ["no clear span between supports: not read"], total)
    spans = _zones_into_spans(spans, sup_x + [v for c in cross for v in c], hscale, lh)
    # bars
    bars: list[BeamBar] = []
    used = set()
    face = lambda y: "top" if y > y_mid else "bottom"          # noqa: E731
    thru_calls = [c for c in calls if c["c"].thru]
    seen_thru: dict = {}
    for cl in thru_calls:
        top = cl["y"] > y_mid
        cands = [i for i, p in enumerate(pieces) if p.role == "bar" and (p.y > y_mid) == top]
        if cl["bar"] is not None and pieces[cl["bar"]].role == "bar":
            i = cl["bar"]
        elif cands:
            i = min(cands, key=lambda i: (0 if pieces[i].x0 - 2 * lh <= cl["x"] <= pieces[i].x1 + 2 * lh else 1,
                                          abs((pieces[i].x0 + pieces[i].x1) / 2 - cl["x"])))
        else:
            notes.append(f"'{cl['c'].text}': no through bar drawn on that face; full length used")
            i = None
        p = pieces[i] if i is not None else None
        # span-by-span drawings repeat the continuous bar's callout at each span: one bar. Elsewhere a
        # repeated callout over one drawn line is counted each time (two layers drawn as one line, RAD)
        runs_key = tuple((r.count, r.dia) for r in cl["c"].runs)
        full_len = p is None or p.length >= 0.9 * (x_hi - x_lo)
        rep_key = (top, runs_key, "full" if full_len else i)
        if rep_key in seen_thru and g.get("span_style"):
            seen_thru[rep_key] += 1
            continue
        seen_thru[rep_key] = 1
        if i is not None:
            used.add(i)
        full = p is None or p.length > 0.9 * (x_hi - x_lo)
        xa, xb = (x_lo + cover / hscale, x_hi - cover / hscale) if full else (p.x0, p.x1)
        if full and p is not None and (p.x0 < xa - 0.5 * lh or p.x1 > xb + 0.5 * lh):
            # the bar is drawn on past the stirrup dimensions into the supports (dimensions over the clear
            # span only): it runs as drawn
            xa, xb = min(xa, p.x0), max(xb, p.x1)
            if not any("drawn on into the supports" in n for n in notes):
                notes.append("through bars drawn on into the supports past the stirrup dimensions: taken as drawn")
        n_take = {(r.count, r.dia): r.count for r in cl["c"].runs}
        if len(secs) > 1 and p is not None and p.length > 0.85 * (x_hi - x_lo):
            # one drawn bar runs the whole beam and each section's callout gives its own count (BM2):
            # the larger callout adds n - n_other over its own section only
            same = [o for o in thru_calls if o is not cl and (o["y"] > y_mid) == top]
            if same and len(cl["c"].runs) == 1 and cl["c"].runs[0].count > max(o["c"].runs[0].count for o in same):
                r = cl["c"].runs[0]
                n_other = max(o["c"].runs[0].count for o in same)
                dsec = next((d for d in chain if d["x0"] - 2 * lh <= cl["x"] <= d["x1"] + 2 * lh), None)
                if dsec:
                    xa = max(dsec["x0"], x_lo + cover / hscale)
                    xb = min(dsec["x1"], x_hi - cover / hscale)
                    n_take = {(r.count, r.dia): r.count - n_other}
                    notes.append(f"'{cl['c'].text}' shares the drawn through bar: {r.count - n_other} more over its section")
        for r in cl["c"].runs:
            n = n_take.get((r.count, r.dia), r.count)
            bars.append(BeamBar(position="top" if top else "bottom", count=n, dia=r.dia, x_start=xa, x_end=xb,
                                left_end=(p.left if p else "bent"), right_end=(p.right if p else "bent"),
                                left_leg_mm=None, right_leg_mm=None, callout=cl["c"].text))
    rep = [f"'{' + '.join(f'{r[0]}-{r[1]}#' for r in k[1])}' {'top' if k[0] else 'bottom'} x{n}" for k, n in seen_thru.items() if n > 1]
    same_line = Counter((c["y"] > y_mid, c["bar"], tuple((r.count, r.dia) for r in c["c"].runs)) for c in thru_calls if c["bar"] is not None)
    if not g.get("span_style") and any(n > 1 for n in same_line.values()):
        notes.append("the same through-bar callout is written more than once over one drawn bar: each taken as its own bars - check")
    if rep:
        notes.append("through-bar callout repeated at each span, one bar taken: " + ", ".join(rep))
    for cl in calls:
        c: Callout = cl["c"]
        if c.thru:
            continue
        if c.side:
            for r in c.runs:
                bars.append(BeamBar(position="side", count=2 * r.count, dia=r.dia, x_start=x_lo + cover / hscale,
                                    x_end=x_hi - cover / hscale, left_end="straight", right_end="straight",
                                    left_leg_mm=None, right_leg_mm=None, callout=c.text + " (per face, 2 faces)"))
            continue
        i = cl["bar"]
        if i is None:
            linked = {o["bar"] for o in calls if o["bar"] is not None}
            free = [k for k, p in enumerate(pieces) if p.role != "bar" and k not in linked and k not in used
                    and (p.y > y_mid) == (cl["y"] > y_mid)]
            if free:
                i = min(free, key=lambda k: abs((pieces[k].x0 + pieces[k].x1) / 2 - cl["x"]))
                cl["bar"] = i
                notes.append(f"'{c.text}': no leader found, taken as the nearest extra bar on its face")
        if i is None:
            notes.append(f"'{c.text}' at x={cl['x']:.0f}: no bar under its leader - not taken off")
            continue
        used.add(i)
        p = pieces[i]
        for r in c.runs:
            bars.append(BeamBar(position=face(p.y), count=r.count, dia=r.dia, x_start=p.x0, x_end=p.x1,
                                left_end=p.left, right_end=p.right, left_leg_mm=None, right_leg_mm=None, callout=c.text))
    for k, p in enumerate(pieces):
        if k not in used and p.role != "bar" and not any(o["bar"] == k for o in calls):
            notes.append(f"{p.role.replace('_', ' ')} bar of {p.length * hscale:.0f} mm has no callout - not taken off")
    line = BeamLineExtract(marks=[mark], label_x=g["x"], label_y=g["y"], spans=spans, bars=bars, deleted=False,
                           confidence="high" if not notes else "medium", issues=notes)
    return ReadBeam(mark, secs, line, notes, total)
