"""Find the drawing sheets laid out in model space, read their title blocks and classify them.

Approach (works without knowing the consultant's layer names):
1. Rasterise entity boxes on a coarse grid and take connected "islands" of drawing.
2. Find title-block anchors ('DRAWING TITLE', 'DRG. NO', 'TITLE', ...) in each island; an island
   with several title blocks is split along the emptiest grid line between them.
3. Read title / drawing no / revision / date near the anchors and classify by keywords.
4. Mark older revisions of the same drawing number as superseded."""
from __future__ import annotations

import re
import statistics
from collections import defaultdict
from datetime import datetime

import numpy as np
from scipy import ndimage

from ..models import SheetInfo
from .index import DxfIndex, TextItem

TITLE_ANCHOR = re.compile(r"^(DRAWING\s*TITLE|DRG\.?\s*TITLE|SHEET\s*TITLE|TITLE)\s*[:\-.]*\s*$", re.I)
DRGNO_ANCHOR = re.compile(r"^(DRG\.?\s*NO\.?|DRAWING\s*NO\.?|DWG\.?\s*NO\.?|SHEET\s*NO\.?)\s*:?$", re.I)
DATE_RE = re.compile(r"\b(\d{1,2})[./-](\d{1,2})[./-](\d{2,4})\b")
REV_RE = re.compile(r"^(R|REV\.?\s*)(\d{1,2})$", re.I)

KIND_RULES = [
    # foundations first: "RAFT ..." must not fall into the slab rule
    ("raft_section", [r"RAFT", r"SECTION"]),
    ("raft_bottom_extra", [r"RAFT", r"BOTT?OM", r"EXTRA"]),
    ("raft_top_extra", [r"RAFT", r"TOP", r"EXTRA"]),
    ("raft_mesh", [r"RAFT", r"THRU|THROUGH|MESH|TOP|BOTT?OM|R\.?\s?F|REINF|DETAIL|PLAN"]),
    ("pedestal_detail", [r"PEDESTAL|PEDESTEL|PADESTAL|POCKET|\bDROPS?\b", r"DETAIL|SCHEDULE|REINF|SECTION|LAYOUT|PLAN"]),
    # flat-slab extra bar plans ("SEVENTH FLOOR BOTTOM HORIZONTAL EXTRA REINF. PLAN-1"), read by code (flat_slab.py)
    ("slab_bottom_extra", [r"BOTT?OM", r"EXTRA"]),
    ("slab_top_extra", [r"\bTOP\b", r"EXTRA"]),
    ("slab_rf", [r"SLAB", r"R\.?\s?F|REINF|DETAIL"]),
    ("beam_detail", [r"BEAM", r"DETAIL|REINF|ELEVATION|SCHEDULE"]),
    ("column_layout", [r"COLUMN|COL\.", r"LAYOUT|CENTRE\s*LINE|CENTER\s*LINE|LOCATION"]),
    ("column_layout", [r"CENT(RE|ER)\s*LINE\s*(PLAN|LAYOUT|DRAWING)"]),
    ("column_schedule", [r"COLUMN|COL\.|SHEAR\s*WALL", r"SCHEDULE|DETAIL|REINF|BAR\s*PLACING"]),
    # ring and core panels issued as their own sheets of a column schedule set (COM3 S-03 / S-04)
    ("column_schedule", [r"^\s*(COLUMN\s*)?(RING|CORE)\s*DETAILS?\b"]),
    ("wall_detail", [r"LIFT\s*PIT|\bPIT\b|SUMP|\bSTP\b|RETAINING|\bWALLS?\b|TANK", r"DETAIL|SECTION|REINF|SCHEDULE"]),
    ("footing_detail", [r"FOOTING|FTG|PILE\s*CAP|FOUNDATION", r"DETAIL|SCHEDULE|REINF|SECTION"]),
    ("foundation_layout", [r"FOOTING|FOUNDATION|FTG", r"LAYOUT|PLAN|G\.?\s?A\b|GENERAL\s*ARRANGEMENT"]),
    ("framing_plan", [r"FRAMING|SHUTTERING|GENERAL\s*ARRANGEMENT|G\.\s?A\.|BEAM\s*LAYOUT"]),
]


def classify_title(title: str) -> str:
    t = title.upper()
    if re.search(r"STRENGTHEN|JACKET|RETROFIT|MICRO\s*CONCRETE", t):
        return "other"
    # RF6: a raft drawn one sheet per face and direction ("BOTTOM REINFORCEMENT DETAILS- X DIRECTION")
    if re.search(r"\b(TOP|BOTT?OM|BTM)\b.*?\bREINF\w*\.?.*?\b[XY]\s*[-\s]?\s*DIR", t) and not re.search(r"SLAB|FLOOR|ROOF|BEAM", t):
        return "raft_face"
    for kind, pats in KIND_RULES:
        if all(re.search(p, t) for p in pats):
            return kind
    return "other"


def classify_content(texts: list[TextItem]) -> str:
    """Fallback when there is no readable title: look at what the sheet is full of."""
    s = " ".join(t.text.upper() for t in texts[:20000])
    n_beam = len(re.findall(r"\bB-?\d{1,3}[A-Z]?\b", s))
    n_col = len(re.findall(r"\b(C|SC|SW)-?\d{1,3}[A-Z]?\b", s))
    n_slab = len(re.findall(r"\bS-?\d{1,2}[A-Z]?\b", s))
    n_callout = len(re.findall(r"\b\d{1,2}-\d{2}\b", s))
    n_legs = len(re.findall(r"[\(\[]\s*\d+\s*-?\s*L\s*[\)\]]", s))      # (2L), [4-L]
    n_sized = len(re.findall(r"\b[A-Z]{0,2}B-?\d{1,3}[A-Z]?\s*[\(\[]\s*\d{3}\s*X\s*\d{3}", s))   # B20[230X925]
    if n_legs > 5 and n_callout > 30 and n_beam > 10:
        return "beam_detail"
    if (n_legs >= 2 or re.search(r"\bTHRU\b|S\.F\.B", s)) and n_sized >= 2 and n_callout >= 6:   # small elevation sheet
        return "beam_detail"
    if "FLOOR" in s and n_col > 10 and n_callout > 20:
        return "column_schedule"
    if n_slab > 10 and re.search(r"@\s*\d{3}", s):
        return "slab_rf"
    if n_beam > 20:
        return "framing_plan"
    return "other"


def classify_sheet(title: str, texts: list[TextItem]) -> tuple[str, str]:
    """(kind, source). The title decides, except: no readable title -> content; a framing / shuttering title
    over a sheet that is full of beam elevations -> beam_detail (titles get copied between sheets, SH5)."""
    k = classify_title(title) if title else "other"
    if k == "other":
        return classify_content(texts), "content"
    if k == "framing_plan" and classify_content(texts) == "beam_detail":
        # elevations carry several bar callouts per beam label, a plan about none: only then is the title wrong
        s = " ".join(t.text.upper() for t in texts[:20000])
        n_call = len(re.findall(r"\b\d{1,2}\s*-\s*\d{2}\b", s))
        n_sized = len(re.findall(r"\b[A-Z]{0,2}B-?\d{1,3}[A-Z]?\s*[\(\[]\s*\d{3}\s*X\s*\d{3}", s))
        if n_call >= 30 and n_call > n_sized:
            return "beam_detail", "content (title says framing)"
    return k, "title"


def _islands(idx: DxfIndex, cell: float, exclude: list | None = None):
    """Islands of drawing. Entities inside an excluded box (a sheet already found by its frame) are left
    out first, so a framed sheet never becomes part of a neighbouring island (SH6)."""
    b = idx.boxes
    big = cell * 600
    keep = ((b[:, 2] - b[:, 0]) < big) & ((b[:, 3] - b[:, 1]) < big)
    if exclude:
        cx, cy = (b[:, 0] + b[:, 2]) / 2, (b[:, 1] + b[:, 3]) / 2
        for f in exclude:
            keep &= ~((cx >= f[0]) & (cx <= f[2]) & (cy >= f[1]) & (cy <= f[3]))
    if not keep.any():
        return []
    bb = b[keep]
    x_lo, y_lo = bb[:, 0].min(), bb[:, 1].min()
    x_hi, y_hi = bb[:, 2].max(), bb[:, 3].max()
    nx, ny = int((x_hi - x_lo) / cell) + 3, int((y_hi - y_lo) / cell) + 3
    i0 = np.clip(((bb[:, 0] - x_lo) / cell).astype(int) + 1, 0, nx - 1)
    i1 = np.clip(((bb[:, 2] - x_lo) / cell).astype(int) + 1, 0, nx - 1)
    j0 = np.clip(((bb[:, 1] - y_lo) / cell).astype(int) + 1, 0, ny - 1)
    j1 = np.clip(((bb[:, 3] - y_lo) / cell).astype(int) + 1, 0, ny - 1)
    diff = np.zeros((ny + 1, nx + 1), dtype=np.int32)
    np.add.at(diff, (j0, i0), 1)
    np.add.at(diff, (j0, i1 + 1), -1)
    np.add.at(diff, (j1 + 1, i0), -1)
    np.add.at(diff, (j1 + 1, i1 + 1), 1)
    occ = diff.cumsum(0).cumsum(1)[:ny, :nx]
    mask = ndimage.binary_dilation(occ > 0, iterations=1)
    lab, n = ndimage.label(mask)
    out = []
    for k, sl in enumerate(ndimage.find_objects(lab), 1):
        if sl is None:
            continue
        js, is_ = sl
        box = (x_lo + (is_.start - 1) * cell, y_lo + (js.start - 1) * cell,
               x_lo + (is_.stop - 1) * cell, y_lo + (js.stop - 1) * cell)
        sub = np.where(lab[sl] == k, occ[sl], 0)
        out += _xy_cut(sub, box, cell)
    return out


def _xy_cut(occ, box, cell, min_gap: int = 3, depth: int = 0):
    """Recursive XY-cut: split at fully empty bands at least `min_gap` cells wide."""
    x0, y0, x1, y1 = box
    if depth > 12 or occ.size == 0:
        return [(box, occ)]
    best = None
    for axis in (0, 1):                       # 0: split columns (x), 1: split rows (y)
        prof = occ.sum(axis=axis)
        empty = prof == 0
        k = 0
        while k < len(empty):
            if empty[k]:
                j = k
                while j < len(empty) and empty[j]:
                    j += 1
                if k > 0 and j < len(empty) and j - k >= min_gap and (best is None or j - k > best[0]):
                    best = (j - k, axis, k, j)
                k = j
            else:
                k += 1
    if best is None:
        return [(box, occ)]
    _, axis, k, j = best
    mid = (k + j) // 2
    if axis == 0:
        a = ((x0, y0, x0 + mid * cell, y1), occ[:, :mid])
        b = ((x0 + mid * cell, y0, x1, y1), occ[:, mid:])
    else:
        a = ((x0, y0, x1, y0 + mid * cell), occ[:mid, :])
        b = ((x0, y0 + mid * cell, x1, y1), occ[mid:, :])
    out = []
    for bx, oc in (a, b):
        nz = np.nonzero(oc)
        if len(nz[0]) == 0:
            continue
        r0, r1, c0, c1 = nz[0].min(), nz[0].max() + 1, nz[1].min(), nz[1].max() + 1
        sub = oc[r0:r1, c0:c1]
        bb = (bx[0] + c0 * cell, bx[1] + r0 * cell, bx[0] + c1 * cell, bx[1] + r1 * cell)
        out += _xy_cut(sub, bb, cell, min_gap, depth + 1)
    return out


def _cluster_anchors(anchors: list[TextItem], gap: float) -> list[list[TextItem]]:
    """Anchors of one title block. The gap also scales with the anchors' own text height, because
    sheets in one file can be drawn at different sizes (a 1:20 detail sheet next to a 1:100 plan)."""
    groups: list[list[TextItem]] = []
    for a in sorted(anchors, key=lambda t: (t.x, t.y)):
        for g in groups:
            if any(abs(a.x - b.x) < (gg := max(gap, 30 * max(a.height, b.height)))
                   and abs(a.y - b.y) < gg for b in g):
                g.append(a)
                break
        else:
            groups.append([a])
    return groups


def _first_gap(prof, start: int, stop: int, step: int) -> int:
    """First near-empty line scanning from start towards stop (the gap right after a title block)."""
    lo, hi = sorted((start, stop))
    lo, hi = max(lo, 0), min(hi, len(prof) - 1)
    if hi <= lo:
        return max(min(start, len(prof) - 1), 0)
    seg = prof[lo:hi + 1]
    thr = max(seg.min(), 0.03 * np.median(seg[seg > 0])) if (seg > 0).any() else 0
    rng = range(start - lo, -1, -1) if step < 0 else range(max(start - lo, 0), len(seg))
    for k in rng:
        if 0 <= k < len(seg) and seg[k] <= thr:
            return lo + k
    return lo + int(np.argmin(seg))


def _split_by_titles(box, occ, cell, groups):
    """Split one island into one box per title block, cutting along the emptiest grid lines."""
    x0, y0, x1, y1 = box
    if len(groups) <= 1:
        return [box]
    pts = sorted(((statistics.mean(t.x for t in g), statistics.mean(t.y for t in g)) for g in groups))
    # rows of title blocks
    rows: list[list] = []
    tol = (y1 - y0) * 0.25
    for p in sorted(pts, key=lambda p: p[1]):
        for r in rows:
            if abs(r[0][1] - p[1]) < tol:
                r.append(p)
                break
        else:
            rows.append([p])
    rows.sort(key=lambda r: r[0][1])
    col_occ = occ.sum(axis=0)
    row_occ = occ.sum(axis=1)
    out = []
    ycuts = [y0]
    for ra, rb in zip(rows, rows[1:]):
        ja = int((max(p[1] for p in ra) - y0) / cell)
        jb = int((min(p[1] for p in rb) - y0) / cell)
        # title blocks sit at the bottom of a sheet: cut just below the upper row's title block
        ycuts.append(y0 + _first_gap(row_occ, jb - 1, ja + 1, step=-1) * cell)
    ycuts.append(y1)
    for r, ya, yb in zip(rows, ycuts, ycuts[1:]):
        r.sort()
        xcuts = [x0]
        for pa, pb in zip(r, r[1:]):
            ia = int((pa[0] - x0) / cell) + 1      # title block is at the sheet's right edge
            ib = int((pb[0] - x0) / cell) - 1
            xcuts.append(x0 + (_first_gap(col_occ, ia, ib, step=1) + 0.5) * cell)
        xcuts.append(x1)
        for xa, xb in zip(xcuts, xcuts[1:]):
            out.append((xa, ya, xb, yb))
    return out


def _read_title_block(texts: list[TextItem], anchor_group: list[TextItem], h: float) -> dict:
    ax = min(t.x for t in anchor_group)
    ay = statistics.mean(t.y for t in anchor_group)
    reach = 60 * h
    near = [t for t in texts if abs(t.x - ax) < reach and abs(t.y - ay) < reach]
    title_a = [t for t in anchor_group if TITLE_ANCHOR.match(t.text)]
    title = ""
    if title_a:
        a = title_a[0]
        below = [t for t in near if a.y - 8 * max(a.height, h) < t.y < a.y - 0.2 * h and t.x > a.x - 3 * h
                 and not DRGNO_ANCHOR.match(t.text) and not REV_RE.match(t.text.strip()) and len(t.text) > 2
                 and not re.fullmatch(r"SCALE\s*[:\-.]*.*|N\.?T\.?S\.?", t.text.strip(), re.I)]
        below.sort(key=lambda t: (-t.y, t.x))
        title = " ".join(t.text for t in below[:3])
    drg = ""
    dn = [t for t in anchor_group if DRGNO_ANCHOR.match(t.text)]
    if dn:
        a = dn[0]
        cands = [t for t in near if re.search(r"\d", t.text) and re.search(r"[A-Z]", t.text, re.I) and not DATE_RE.search(t.text)
                 and -8 * h < t.y - a.y < 1.0 * h and -2 * h < t.x - a.x < 40 * h and t is not a]
        if cands:
            drg = min(cands, key=lambda t: abs(t.y - a.y) * 2 + abs(t.x - a.x) * 0.2).text
    revs = [int(m.group(2)) for t in near if (m := REV_RE.match(t.text.strip()))]
    dates = []
    for t in near:
        for m in DATE_RE.finditer(t.text):
            d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
            y = y + 2000 if y < 100 else y
            try:
                dates.append(datetime(y, mo, d))
            except ValueError:
                pass
    return {"title": title, "drawing_no": drg, "revision": f"R{max(revs)}" if revs else "",
            "date": max(dates).strftime("%d.%m.%Y") if dates else ""}


def _frame_for(idx: DxfIndex, ax: float, ay: float, h: float):
    """Sheet border around a title block: the long vertical line just right of the title
    anchor and the long horizontal line along the bottom that ends at it."""
    V, H = idx.vsegs, idx.hsegs
    if V is None or len(V) == 0 or H is None or len(H) == 0:
        return None
    min_len = 60 * h
    cand = V[(V[:, 0] > ax) & (V[:, 0] < ax + 60 * h) & (V[:, 1] < ay) & (V[:, 2] > ay) & ((V[:, 2] - V[:, 1]) > min_len)]
    if len(cand) == 0:
        return None
    best = None
    for x, vy0, vy1 in sorted(cand.tolist(), key=lambda r: r[0])[:6]:
        bot = H[(np.abs(H[:, 0] - vy0) < 3 * h) & (np.abs(H[:, 2] - x) < 3 * h) & ((H[:, 2] - H[:, 1]) > min_len)]
        if len(bot) == 0:
            continue
        bx0 = bot[:, 1].min()
        w, hh = x - bx0, vy1 - vy0
        if 0.8 < w / hh < 3.2:
            area = w * hh
            if best is None or area > best[0]:
                best = (area, (bx0, vy0, x, vy1))
    return best[1] if best else None


def find_sheets(idx: DxfIndex) -> list[SheetInfo]:
    if len(idx.ents) == 0:
        return []
    b = idx.boxes
    extent = max(np.percentile(b[:, 2], 99.5) - np.percentile(b[:, 0], 0.5),
                 np.percentile(b[:, 3], 99.5) - np.percentile(b[:, 1], 0.5))
    heights = [t.height for t in idx.texts if t.height > 0]
    # cells of ~4 text heights: gaps between sheets (usually > 10 text heights) stay open
    cell = max(extent / 6000.0, 4 * statistics.median(heights)) if heights else extent / 4000.0
    h_med = statistics.median(heights) if heights else extent / 500
    anchors_all = [t for t in idx.texts if TITLE_ANCHOR.match(t.text) or DRGNO_ANCHOR.match(t.text)]
    boxes = []
    # 1) sheets with a recognisable border around a title block
    framed = []
    for g in _cluster_anchors(anchors_all, 40 * h_med):
        a = min(g, key=lambda t: t.x)
        fr = _frame_for(idx, a.x, statistics.mean(t.y for t in g), max(a.height, h_med))
        if fr and not any(_overlap(fr, f) > 0.6 for f in framed):
            framed.append(fr)
    boxes += framed
    # 2) everything else: islands of drawing, split by title blocks
    def in_frame(t):
        return any(f[0] <= t.x <= f[2] and f[1] <= t.y <= f[3] for f in framed)

    for box, occ in _islands(idx, cell, framed):
        if any(_overlap(box, f) > 0.5 for f in framed):
            continue
        x0, y0, x1, y1 = box
        if idx.count_in(*box) < 50:
            continue
        anchors = [t for t in anchors_all if x0 <= t.x <= x1 and y0 <= t.y <= y1]
        has_frames = any(_overlap(f, box) > 0.8 for f in framed)
        if has_frames:
            anchors = [t for t in anchors if not in_frame(t)]
            if not anchors:
                continue          # island is covered by bordered sheets; loose bits outside are ignored
        groups = _cluster_anchors(anchors, 40 * h_med)
        groups = [g for g in groups if any(TITLE_ANCHOR.match(t.text) for t in g) or len(g) >= 1]
        for sb in _split_by_titles(box, occ, cell, groups):
            boxes.append(sb)
    sheets: list[SheetInfo] = []
    for k, (x0, y0, x1, y1) in enumerate(sorted(boxes, key=lambda bx: (-round(bx[1] / (extent / 20)), bx[0])), 1):
        texts = idx.texts_in(x0, y0, x1, y1)
        hs = [t.height for t in texts if t.height > 0]
        h = statistics.median(hs) if hs else h_med
        anchors = [t for t in texts if TITLE_ANCHOR.match(t.text) or DRGNO_ANCHOR.match(t.text)]
        info = {"title": "", "drawing_no": "", "revision": "", "date": ""}
        if anchors:
            g = max(_cluster_anchors(anchors, 40 * h), key=len)
            info = _read_title_block(texts, g, h)
        kind, src = classify_sheet(info["title"], texts)
        sheets.append(SheetInfo(id=f"S{k:02d}", bbox=(x0, y0, x1, y1), kind=kind, kind_source=src,
                                n_entities=idx.count_in(x0, y0, x1, y1), text_height=h, **info))
    _mark_superseded(sheets)
    return sheets


def _overlap(a, b) -> float:
    """Share of box a covered by box b."""
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    area = max((a[2] - a[0]) * (a[3] - a[1]), 1e-9)
    return ix * iy / area


def _rev_key(s: SheetInfo):
    r = int(re.sub(r"\D", "", s.revision) or -1)
    try:
        d = datetime.strptime(s.date, "%d.%m.%Y")
    except ValueError:
        d = datetime(1900, 1, 1)
    return (r, d)


def _mark_superseded(sheets: list[SheetInfo]) -> None:
    by_no = defaultdict(list)
    for s in sheets:
        if s.drawing_no:
            key = re.sub(r"[\s_]", "", s.drawing_no.upper())
            # sheet numbers like '(1 of 2)' or 'SH-2' keep separate entries
            sub = re.search(r"(SH(EET)?\.?\s*\d+|\d+\s*OF\s*\d+)", s.title.upper())
            by_no[(key, sub.group(0) if sub else "")].append(s)
    for group in by_no.values():
        if len(group) < 2:
            continue
        best = max(group, key=_rev_key)
        for s in group:
            if s is not best and _rev_key(s) < _rev_key(best):
                s.superseded_by = best.id
