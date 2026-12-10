"""Member counts from plans, done in code (counting hundreds of labels is not a job for a picture).

Beams: a framing plan labels a beam with its mark at one or both ends, and the two end labels
of one beam are often offset sideways by up to ~1 m. Labels of a mark are grouped by
orientation and grid line (perpendicular tolerance); each group holds ceil(n/2) beams.
This reproduced the site engineer's counts on the Westin 7th floor plan; it is still a
heuristic, so every count is reported for confirmation and can be overridden in the request.

Columns: one label per column on a layout plan; labels closer than `dup_tol` are merged."""
from __future__ import annotations

import math
import re
from collections import defaultdict

from .index import DxfIndex

# a mark alone, or with its size attached: B19(450X600), B3[450X600]
BEAM_MARK = re.compile(r"^\(?\s*(B|RB|PB|TB|LB|CB|GB|FB|PLB)\s*-?\s*(\d{1,3}[A-Z]?)\s*\)?\s*(?:[\(\[]\s*\d{2,4}\s*[Xx]\s*\d{2,4}\s*[\)\]])?$", re.I)
# C-12, SC3, SW-1 ... and grid-style marks used by some consultants: A-13, B-2, PA-10, PB-6.
# Not F/S/B-beam prefixes that mean footings, slabs or beams on other plans (column layouts only).
COL_MARK = re.compile(r"^(C|SC|SW|CW|P|A|B|PA|PB|PC|PD|CA|CB)\s*-?\s*(\d{1,3}[A-Z]?)$", re.I)
# Foundation marks. Tune these to a consultant's drawings: F-2, IF1, CF3, SF-1, PC2 ...
FOOT_MARK = re.compile(r"^(F|IF|CF|SF|PF|PC|FTG)\s*-?\s*(\d{1,3}[A-Z]?)$", re.I)
PED_MARK = re.compile(r"^(PD|PED|DP|RP|TP)\s*-?\s*(\d{1,3}[A-Z]?)$", re.I)


def norm_mark(prefix: str, num: str) -> str:
    return f"{prefix.upper()}{num.upper()}"


def beam_counts(idx: DxfIndex, region, axis_tol: float = 1500.0) -> dict[str, dict]:
    labels = defaultdict(list)
    for t in idx.texts_in(*region):
        m = BEAM_MARK.match(t.text.strip())
        if m:
            labels[norm_mark(m.group(1), m.group(2))].append(t)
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
            for g in groups:
                if g[0] == vertical and abs(g[1] - ax) < axis_tol:
                    g[2].append(t)
                    break
            else:
                groups.append([vertical, ax, [t]])
        n = sum(max(1, math.ceil(len(g[2]) / 2)) for g in groups)
        out[mark] = {"count": n, "labels": len(ts), "groups": [len(g[2]) for g in groups]}
    return out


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
