"""Sheets laid out in paper space: title blocks in a layout, drawing in model space behind viewports.

Vijaytech, Mahimtura and JWC files put every sheet of a floor in one layout (A1, A5 in the cross-project
list). The model box behind a viewport = view_target + view_center +/- half the view (A2). Titles are
not reliable for telling sheets apart (A16: copied titles, one title over two sheets), so each
viewport is classified by what is inside it."""
from __future__ import annotations

import collections
import re

from .dimbars import clean


def viewports(doc) -> list[dict]:
    out = []
    for lay in doc.layouts:
        if lay.name == "Model":
            continue
        for e in lay.query("VIEWPORT"):
            if e.dxf.height <= 0 or e.dxf.get("id", 2) == 1:
                continue
            sc = e.dxf.view_height / e.dxf.height
            w, h = e.dxf.width * sc, e.dxf.view_height
            tg = e.dxf.get("view_target_point", (0, 0, 0))
            cx, cy = e.dxf.view_center_point.x + tg[0], e.dxf.view_center_point.y + tg[1]
            out.append(dict(layout=lay.name, ps=(e.dxf.center.x, e.dxf.center.y), scale=sc,
                            box=(cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)))
    return out


def _inbox(p, b):
    return b[0] <= p[0] <= b[2] and b[1] <= p[1] <= b[3]


def classify(msp, box) -> tuple[str, dict]:
    """'frame' (main mesh note), 'top' / 'bottom' (extra bar zones), 'beam' (ring zones, CONT callouts)."""
    c = collections.Counter()
    for e in msp:
        t = e.dxftype()
        if t == "DIMENSION":
            p = e.dxf.defpoint
            if not _inbox((p.x, p.y), box):
                continue
            s = clean(e.dxf.get("text", "")).upper()
            if "MAIN REINF" in s:
                c["frame"] += 5
            elif "TOP" in s and ("EXT" in s or "AT TOP" in s):
                c["top"] += 1
            elif "BOTT" in s:
                c["bottom"] += 1
            if "BEAM RINGS" in (e.dxf.layer or "").upper() or re.match(r"^\d?L?-?#?\d{1,2}@\d{2,3}\s*C/C$", s):
                c["beam"] += 1
        elif t == "TEXT":
            p = e.dxf.insert
            if _inbox((p.x, p.y), box) and re.search(r"\d-\d{2}#\s*CONT", e.dxf.text or ""):
                c["beam"] += 1
    return (c.most_common(1)[0][0] if c else "other"), dict(c)


def floor_sets(doc, msp=None, max_scale: float = 1000, band: float = 60000) -> list[list[dict]]:
    """Distinct drawing viewports, classified, grouped into sets that lie side by side (one floor each)."""
    msp = list(doc.modelspace()) if msp is None else msp
    uniq = []
    for v in viewports(doc):
        if v["scale"] > max_scale:          # a whole-model overview viewport
            continue
        if any(all(abs(a - b) < 50 for a, b in zip(v["box"], u["box"])) for u in uniq):
            continue
        uniq.append(v)
    for v in uniq:
        v["kind"], v["score"] = classify(msp, v["box"])
    uniq.sort(key=lambda v: (round(v["box"][1] / 100000), v["box"][0]))
    sets: list[list[dict]] = []
    for v in uniq:
        if sets and abs(sets[-1][0]["box"][1] - v["box"][1]) < band:
            sets[-1].append(v)
        else:
            sets.append([v])
    return sets


def title_blocks(doc) -> list[tuple]:
    """(layout, x, y, drawing no, title) for every 'DRG. NO.' in paper space."""
    res = []
    for lay in doc.layouts:
        if lay.name == "Model":
            continue
        T = [(e.dxf.insert.x, e.dxf.insert.y, clean(e.plain_text() if e.dxftype() == "MTEXT" else e.dxf.text).replace("%%U", ""))
             for e in lay.query("TEXT MTEXT")]
        for x, y, s in T:
            m = re.search(r"DRG\.?\s*NO\.?\s*-?\s*(\S+)", s)
            if not m:
                continue
            cands = [(abs(tx - x) + abs(ty - y), t) for tx, ty, t in T
                     if 0 < ty - y < 120 and abs(tx - x) < 200 and re.search(r"PLAN|DETAIL|SCHEDULE|SECTION|LAYOUT|REINF", t, re.I)
                     and not re.search(r"READ|CONCRETE DETAILS|REINFORCEMENT DETAILS|PROJECT", t, re.I)]
            res.append((lay.name, x, y, m.group(1), min(cands)[1] if cands else ""))
    return res
