"""Member counts from plans, done in code (counting hundreds of labels is not a job for a picture).

Beams: a framing plan labels a beam with its mark at one or both ends, and the two end labels
of one beam are often offset sideways by up to ~1 m; other consultants label every span.
Labels of a mark are grouped by orientation and grid line; labels joined by continuous beam
lines (no other mark between them) are one beam.
This reproduced the site engineer's counts on the Westin 7th floor plan; it is still a
heuristic, so every count is reported for confirmation and can be overridden in the request.

Columns: one label per column on a layout plan; labels closer than `dup_tol` are merged."""
from __future__ import annotations

import math
import re
from collections import defaultdict

from .index import DxfIndex
from .notation import member_marks
from .grids import read_grids
from .regions import plan_regions

# beam marks: dxf/notation.member_marks reads every label form (NT10)
# C-12, SC3, SW-1 ... and grid-style marks used by some consultants: A-13, B-2, PA-10, PB-6.
# Not F/S/B-beam prefixes that mean footings, slabs or beams on other plans (column layouts only).
COL_MARK = re.compile(r"^(C|SC|SW|CW|P|A|B|PA|PB|PC|PD|CA|CB)\s*-?\s*(\d{1,3}[A-Z]?)$", re.I)
# Foundation marks. Tune these to a consultant's drawings: F-2, IF1, CF3, SF-1, PC2 ...
FOOT_MARK = re.compile(r"^(F|IF|CF|SF|PF|PC|FTG)\s*-?\s*(\d{1,3}[A-Z]?)$", re.I)
PED_MARK = re.compile(r"^(PD|PED|DP|RP|TP)\s*-?\s*(\d{1,3}[A-Z]?)$", re.I)


def norm_mark(prefix: str, num: str) -> str:
    return f"{prefix.upper()}{num.upper()}"


BEAM_LAYER = re.compile(r"BEAM", re.I)


def _beam_lines(idx: DxfIndex, region) -> tuple[list, list]:
    """Axis-aligned segments on beam layers: (horizontal [(y, x0, x1)], vertical [(x, y0, y1)])."""
    hor, ver = [], []
    for e in idx.ents_in(*region, max_rel_size=1.01):
        if not BEAM_LAYER.search(e.dxf.layer or ""):
            continue
        t = e.dxftype()
        try:
            if t == "LINE":
                pts = [(e.dxf.start.x, e.dxf.start.y), (e.dxf.end.x, e.dxf.end.y)]
            elif t == "LWPOLYLINE":
                pts = [(q[0], q[1]) for q in e.get_points()]
            else:
                continue
        except Exception:
            continue
        for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
            if abs(y1 - y0) < 2 and abs(x1 - x0) > 1:
                hor.append((y0, min(x0, x1), max(x0, x1)))
            elif abs(x1 - x0) < 2 and abs(y1 - y0) > 1:
                ver.append((x0, min(y0, y1), max(y0, y1)))
    return hor, ver


def _covered(segs, axis: float, a: float, b: float, tol: float) -> float:
    """Share of [a, b] covered by segments lying within tol of the axis."""
    iv = sorted((max(s0, a), min(s1, b)) for c, s0, s1 in segs if abs(c - axis) < tol and s1 > a and s0 < b)
    tot, end = 0.0, a
    for s0, s1 in iv:
        if s1 > end:
            tot += s1 - max(s0, end)
            end = s1
    return tot / (b - a) if b > a else 1.0


def beam_counts(idx: DxfIndex, region, axis_tol: float = 1500.0,
                lengths: dict[str, float] | None = None, exclude: list[tuple[float, float]] | None = None) -> dict[str, dict]:
    """Beams per mark. Labels of a mark on one grid line are one beam while beam lines run
    continuously between them and no other mark's label sits in between: consultants label a
    beam at its ends (Westin) or on every span, often with each span's size (MG Hotel:
    B19(575X200) .. B19(450X600) .. B19(450X850) on one line = one beam). Without beam lines
    on the plan, the end-label rule (ceil(n/2) per line) is used.

    `lengths` (mark -> beam length in plan units, from the beam's elevation) settles the case the
    lines cannot: two labels of a mark on one continuous line are the two ends of one beam only when
    they are less than the beam's length apart (less half a label's width); further apart, they label
    two beams that follow each other on the grid (SG Structures labels each beam once, at its start).
    `exclude`: label positions that are not plan labels (elevation labels of a detail sheet whose frame
    overlaps the plan's)."""
    labels = defaultdict(list)
    for t in idx.texts_in(*region):
        mks = member_marks(t.text)
        if mks and exclude and any(abs(t.x - x) < 1 and abs(t.y - y) < 1 for x, y in exclude):
            continue
        for mk in mks:                          # 'B9/B9A(230X600)': one label for two marks
            labels[mk.key].append(t)
    hor, ver = _beam_lines(idx, region)
    regions = plan_regions(idx, region)
    grids = read_grids(idx, region)
    every = [(mk, t) for mk, ts in labels.items() for t in ts]
    out = {}
    for mark, ts in labels.items():
        uniq = {}
        for t in ts:
            uniq[(round(t.x / 50), round(t.y / 50))] = t
        ts = list(uniq.values())
        groups: list[list] = []
        for t in ts:
            vertical = 45 < (t.rot % 180) < 135
            ax = t.x if vertical else t.y
            rg = regions.at(t.x, t.y)           # labels of different plans on one sheet are never one beam
            for g in groups:
                if g[0] == vertical and abs(g[1] - ax) < axis_tol and g[3] == rg:
                    g[2].append(t)
                    break
            else:
                groups.append([vertical, ax, [t], rg])
        n = 0
        runs_of, where, by_region, check = [], [], {}, []
        sized = [t for t in ts if any(mk.sizes for mk in member_marks(t.text))]
        for vertical, ax, g, rg in groups:
            h = max(t.height for t in g) or 1.0
            pos = ", ".join(_where(grids, t) for t in g)
            # labels of the mark that carry no size while the mark is sized elsewhere: a second beam,
            # or a note pointing at the same beam? The drawing does not say: counted, and listed
            if sized and not any(t in sized for t in g):
                check.append(f"labels without a size at {pos}, the mark is sized elsewhere: counted as its own beam")
            # two labels stacked across the beam's line: one beam labelled twice, or two parallel beams
            for a in g:
                for b in g:
                    da = abs((a.y if vertical else a.x) - (b.y if vertical else b.x))
                    dx = abs((a.x if vertical else a.y) - (b.x if vertical else b.y))
                    if id(a) < id(b) and da < 2 * h and 1.5 * h < dx:
                        check.append(f"two labels stacked {dx:.0f} apart across the line at {_where(grids, a)}: "
                                     "one beam or two parallel beams?")
            segs = ver if vertical else hor
            if not segs:
                k = max(1, math.ceil(len(g) / 2))
            else:
                along = sorted((t.y if vertical else t.x) for t in g)
                axis = sum((t.x if vertical else t.y) for t in g) / len(g)
                k = 1
                for a, b in zip(along, along[1:]):
                    # another mark's label on the same line (within two text heights of it) splits the run;
                    # labels of a parallel beam alongside do not
                    on_line = 2 * max(t.height for t in g) if max(t.height for t in g) > 0 else axis_tol
                    between = [o for mk, o in every if mk != mark and regions.at(o.x, o.y) == rg
                               and abs((o.x if vertical else o.y) - axis) < on_line
                               and (45 < (o.rot % 180) < 135) == vertical and a < (o.y if vertical else o.x) < b]
                    L = (lengths or {}).get(mark)
                    w = 0.75 * max(t.height for t in g) * max(len(t.text.strip()) for t in g)
                    # the elevation's length, when known, decides; else the drawn beam lines
                    apart = (b - a > L - 0.5 * w) if L else _covered(segs, axis, a, b, axis_tol) < 0.6
                    if between or apart:
                        k += 1
            n += k
            runs_of.append(k)
            by_region[rg] = by_region.get(rg, 0) + k
            where += [dict(region=rg, x=round(t.x), y=round(t.y), **({"grid": grids.at(t.x, t.y)} if grids else {}))
                      for t in g]
        out[mark] = {"count": n, "labels": len(ts), "groups": [len(g[2]) for g in groups], "runs": runs_of,
                     "labels_at": where, "regions": len(regions), "by_region": by_region, "check": check}
    return out


def _where(grids, t) -> str:
    return f"grid {grids.at(t.x, t.y)}" if grids else f"({t.x:.0f}, {t.y:.0f})"


def column_counts(idx: DxfIndex, region, dup_tol: float = 300.0) -> dict[str, int]:
    seen = defaultdict(list)
    for t in idx.texts_in(*region):
        for part in re.split(r"[,/&]", t.text):
            m = COL_MARK.match(part.strip())
            if m:
                mk = norm_mark(m.group(1), m.group(2))
                if all(math.dist((t.x, t.y), p) > dup_tol for p in seen[mk]):
                    seen[mk].append((t.x, t.y))
    return {k: len(v) for k, v in seen.items()}


def _label_counts(idx: DxfIndex, region, rx: re.Pattern, dup_tol: float) -> dict[str, int]:
    seen = defaultdict(list)
    for t in idx.texts_in(*region):
        for part in re.split(r"[,/&]", t.text):
            m = rx.match(part.strip())
            if m:
                mk = norm_mark(m.group(1), m.group(2))
                if all(math.dist((t.x, t.y), p) > dup_tol for p in seen[mk]):
                    seen[mk].append((t.x, t.y))
    return {k: len(v) for k, v in seen.items()}


def footing_counts(idx: DxfIndex, region, dup_tol: float = 300.0) -> dict[str, int]:
    """One label per footing on a foundation or raft plan (F-2 labelled 15 times = 15 footings)."""
    return _label_counts(idx, region, FOOT_MARK, dup_tol)


def pedestal_counts(idx: DxfIndex, region, dup_tol: float = 300.0) -> dict[str, int]:
    return _label_counts(idx, region, PED_MARK, dup_tol)


def slab_panel_counts(idx: DxfIndex, region) -> dict[str, list[tuple[float, float]]]:
    out = defaultdict(list)
    for t in idx.texts_in(*region):
        m = re.fullmatch(r"S-?(\d{1,2}[A-Z]?)", t.text.strip(), re.I)
        if m:
            out["S" + m.group(1).upper()].append((t.x, t.y))
    return dict(out)
