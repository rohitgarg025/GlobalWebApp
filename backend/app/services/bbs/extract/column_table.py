"""Column schedules written as a text table (CL1, CL2), read in code.

The style (JAG, Vijaytech): one cell per column mark and floor band. Each cell carries labelled rows,
SIZE (230X1050), MIX. (M-30), REINF. (4#16 over +18#12, count then dia) and RINGS (8@190C/C), with the
values written to the right of each label and a section sketch further right (its face labels are
not the bar total). Floor bands are written on the left of each row of cells, often turned 90 deg,
one line each ("FOURTEENTH FLOOR" / "TO" / "TERRACE FLOOR"). The column marks run along a row under
or over the table, one under each column of cells; a header may name several marks (CA-2/CA-8).

Nothing here is a layer name or a project position: cells are found from their labels, and every
distance is a share of the cell's own width or of the gap between its labels. A sheet without SIZE /
REINF. labels returns None and goes to the Claude reader.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from ..dxf.index import DxfIndex
from ..dxf.notation import parse
from ..dxf.plan_counts import COL_MARK
from ..models import BarGroup, ColumnEntryExtract, TieLegendEntry

SIZE = re.compile(r"^\s*(\d{3,4})\s*[X*×]\s*(\d{3,4})\s*$", re.I)
ORD = ["GROUND", "FIRST", "SECOND", "THIRD", "FOURTH", "FIFTH", "SIXTH", "SEVENTH", "EIGHTH", "NINTH", "TENTH",
       "ELEVENTH", "TWELFTH", "THIRTEENTH", "FOURTEENTH", "FIFTEENTH", "SIXTEENTH", "SEVENTEENTH", "EIGHTEENTH",
       "NINETEENTH", "TWENTIETH"]
TOP_WORDS = ("TERRACE", "ROOF", "MUMTY", "MUMMTY", "OHT")
BELOW_WORDS = {"FOUNDATION": -3, "FOOTING": -3, "RAFT": -3, "PLINTH": -1, "STILT": 0, "LOWER GROUND": -1, "BASEMENT": -2}


def floor_no(text: str) -> float | None:
    """'TENTH FLOOR' -> 10, '10TH FLOOR' -> 10, 'TERRACE' -> 99 (above every numbered floor)."""
    t = text.upper()
    m = re.search(r"(\d{1,2})\s*(?:ST|ND|RD|TH)\b", t)
    if m:
        return float(m.group(1))
    for k in sorted(BELOW_WORDS, key=len, reverse=True):
        if k in t:
            return float(BELOW_WORDS[k])
    for i, w in enumerate(ORD):
        if re.search(rf"\b{w}\b", t):
            return float(i)
    if any(w in t for w in TOP_WORDS):
        return 99.0
    return None


def band_range(label: str) -> tuple[float, float] | None:
    parts = re.split(r"\bTO\b|-|–", label.upper())
    nums = [n for p in parts if (n := floor_no(p)) is not None]
    if not nums:
        return None
    return min(nums), max(nums)


@dataclass
class Cell:
    x: float                 # the SIZE label
    y: float
    w: float                 # cell width (to the next SIZE label along the row)
    size: tuple[int, int] | None = None
    bars: list = None
    rings: str = ""
    band: str = ""
    marks: list = None


def _labels(texts, word):
    return [t for t in texts if t.text.strip().upper().rstrip(".") == word]


def read_text_table(idx: DxfIndex, box) -> tuple[list[Cell], list[str]] | None:
    texts = idx.texts_in(*box)
    sizes = _labels(texts, "SIZE")
    reinf = _labels(texts, "REINF")
    if len(sizes) < 2 or not reinf:
        return None
    issues: list[str] = []
    xs = sorted({round(t.x / 50) * 50 for t in sizes})
    cells: list[Cell] = []
    for t in sizes:
        right = [s.x for s in sizes if abs(s.y - t.y) < t.height and s.x > t.x + t.height]
        below = [s.y for s in sizes if abs(s.x - t.x) < t.height and s.y < t.y - t.height]
        w = (min(right) - t.x) if right else (xs[1] - xs[0] if len(xs) > 1 else 30 * t.height)
        h = (t.y - max(below)) if below else None
        cells.append(Cell(t.x, t.y, w))
        cells[-1].h = h
    hs = [c.h for c in cells if c.h]
    row_h = sorted(hs)[len(hs) // 2] if hs else 16 * sizes[0].height
    for c in cells:
        c.h = c.h or row_h
        inside = [t for t in texts if c.x - 0.05 * c.w <= t.x < c.x + 0.95 * c.w and c.y - c.h + 0.05 * c.h < t.y <= c.y + 0.1 * c.h]

        def row_of(word):
            lab = [t for t in inside if t.text.strip().upper().rstrip(".") == word]
            return lab[0] if lab else None
        gap = 0.4 * (row_h / 4)                  # four labelled rows per cell
        s_lab, r_lab, g_lab = row_of("SIZE"), row_of("REINF"), row_of("RINGS")
        # values: right of the label, before the section sketch (the cell's first half)
        vals = lambda lab: [t for t in inside if lab and lab.x < t.x < c.x + 0.5 * c.w and abs(t.y - lab.y) < gap  # noqa: E731
                            and t is not lab]
        for t in vals(s_lab):
            m = SIZE.match(t.text)
            if m:
                a, b = int(m.group(1)), int(m.group(2))
                c.size = (min(a, b), max(a, b))
        c.bars = []
        for t in sorted(vals(r_lab), key=lambda t: -t.y):
            for sp in parse(t.text).specs:
                if sp.count and sp.dia and not sp.spacing:
                    c.bars.append(BarGroup(count=sp.count, dia=sp.dia))
        c.rings = " ".join(t.text.strip() for t in vals(g_lab))
    # floor bands: texts left of the first column of cells, within each row; turned lines read left to right
    x_min = min(c.x for c in cells)
    for c in cells:
        lab = [t for t in texts if t.x < x_min - 0.05 * c.w and c.y - c.h < t.y <= c.y + 0.1 * c.h
               and (re.search(r"FLOOR|TERRACE|ROOF|FOUND|FOOT|PLINTH|STILT|BASEMENT|GROUND|\bTO\b", t.text, re.I))]
        if lab and (any(45 < (t.rot % 180) < 135 for t in lab) or _stacked_by_x(lab)):
            lab.sort(key=lambda t: t.x)
        else:
            lab.sort(key=lambda t: -t.y)
        c.band = " ".join(t.text.strip() for t in lab)
    # marks: the row of marks under or over each column of cells
    marks = [t for t in texts if any(COL_MARK.match(p.strip()) for p in re.split(r"[/,&]", t.text) if p.strip())
             and all(not (c.x - 0.05 * c.w <= t.x < c.x + 0.95 * c.w and c.y - c.h < t.y <= c.y) for c in cells)]
    for c in cells:
        col = [t for t in marks if c.x - 0.05 * c.w <= t.x < c.x + 0.95 * c.w]
        if not col:
            c.marks = []
            continue
        near = min(col, key=lambda t: abs(t.y - c.y))
        c.marks = [p.strip().upper() for p in re.split(r"[/,&]", near.text) if COL_MARK.match(p.strip())]
    for c in cells:
        if c.size is None or not c.bars:
            issues.append(f"cell at ({c.x:.0f}, {c.y:.0f}) {'/'.join(c.marks or []) or 'no mark'} {c.band or 'no band'}: "
                          + ("size" if c.size is None else "bars") + " not read")
    return cells, issues


def _stacked_by_x(lab) -> bool:
    """Band lines written as turned text stand side by side: their x differ more than their y."""
    xs = [t.x for t in lab]
    ys = [t.y for t in lab]
    return (max(xs) - min(xs)) > (max(ys) - min(ys))


def pick_band(cells: list[Cell], wanted: str) -> tuple[list[Cell], str]:
    """Cells of the band asked for: written the same way, else the band whose floor range holds the asked
    floor, else the lowest band (said so)."""
    bands = sorted({c.band for c in cells if c.band}, key=lambda b: (band_range(b) or (1e9, 1e9))[0])
    if not bands:
        return cells, "no floor band labels read: every cell used"
    norm = lambda s: re.sub(r"[^A-Z0-9]", "", s.upper())   # noqa: E731
    if wanted:
        for b in bands:
            if norm(b) and norm(b) in norm(wanted) or norm(wanted) in norm(b):
                return [c for c in cells if c.band == b], f"band '{b}' (as asked)"
        n = floor_no(wanted)
        if n is not None:
            for b in bands:
                r = band_range(b)
                if r and r[0] <= n < max(r[1], r[0] + 1):
                    return [c for c in cells if c.band == b], f"band '{b}' holds floor {n:g} asked for"
    b = bands[0]
    return [c for c in cells if c.band == b], f"band '{b}' (the lowest shown; no band asked for or none matched '{wanted}')"


def table_entries(idx: DxfIndex, sheets, band: str) -> tuple[list, list[str], list[str], list[str]] | None:
    """(entries, notes, bands seen, sheet ids read) for one band from every text-table schedule sheet, or
    None when no sheet is a text table."""
    out, notes, seen, ids = [], [], set(), []
    for sh in sheets:
        got = read_text_table(idx, sh.bbox)
        if got is None:
            continue
        ids.append(sh.id)
        cells, issues = got
        seen |= {c.band for c in cells if c.band}
        chosen, how = pick_band(cells, band)
        notes.append(f"{sh.id}: {len(cells)} schedule cells read in code; {how}")
        notes += [f"{sh.id}: {i}" for i in issues]
        for c in chosen:
            if c.size is None or not c.bars:
                continue
            b, d = c.size
            out.append((ColumnEntryExtract(marks=c.marks or [], shape="rectangular", b_mm=b, d_mm=d, bars=c.bars,
                                           bars_along_b=None, bars_along_d=None, tie_legend_id=None, tie_text=c.rings,
                                           band_label=c.band, confidence="high", issues=[]), sh.id))
    return (out, notes, sorted(seen), ids) if ids else None


# CL8: tie spacing given by reference ("As Per Detail "A"") -> read the referenced detail on the drawing
PER_DETAIL = re.compile(r"PER\s*DET(?:AIL)?\.?\s*[\"'\u201c\u201d]?\s*([A-Z0-9]{1,3})\b", re.I)
DETAIL_TITLE = re.compile(r"DETAIL\s*[\"'\u201c\u201d]?\s*([A-Z0-9]{1,3})[\"'\u201c\u201d]?\s.*\b(RINGS?|TIES?|LINKS?|STIRRUPS?)\b", re.I)
TIE_SPEC = re.compile(r"(\d{1,2})\s*(?:mm)?\s*[#\u00d8\u03c6]?\s*@\s*(\d{2,3})", re.I)
DETAIL_REACH_MM = (12000, 30000)     # a detail's notes lie within this (across, above) of its title


def detail_ref(text: str | None) -> str | None:
    m = PER_DETAIL.search(text or "")
    return m.group(1).upper() if m else None


def detail_ties(idx: DxfIndex, ref: str, boxes) -> tuple[TieLegendEntry | None, str]:
    """The tie spacings of 'DETAIL "A" OF RING SPACING' drawn on the sheet: every d@s note in reach of the
    title; the closest spacing is the end (confining) zone, the widest the middle. The title inside
    the given sheet boxes is preferred, then the nearest one anywhere in the file."""
    titles = [t for t in idx.texts if (m := DETAIL_TITLE.search(t.text)) and m.group(1).upper() == ref]
    if not titles:
        return None, f'detail "{ref}" referred to for ties is not on the drawing: ties not taken off'
    inside = [t for t in titles if any(b[0] <= t.x <= b[2] and b[1] <= t.y <= b[3] for b in boxes)]
    cx = sum((b[0] + b[2]) / 2 for b in boxes) / max(len(boxes), 1)
    cy = sum((b[1] + b[3]) / 2 for b in boxes) / max(len(boxes), 1)
    t = min(inside or titles, key=lambda t: (t.x - cx) ** 2 + (t.y - cy) ** 2)
    ax, up = DETAIL_REACH_MM
    specs = [(int(m.group(1)), int(m.group(2))) for u in idx.texts_in(t.x - ax, t.y - 1000, t.x + ax, t.y + up)
             if (m := TIE_SPEC.search(u.text))]
    if not specs:
        return None, f'detail "{ref}" at ({t.x:.0f}, {t.y:.0f}) carries no d@s note: ties not taken off'
    dia = max({d for d, _ in specs}, key=[d for d, _ in specs].count)
    end, mid = min(s for _, s in specs), max(s for _, s in specs)
    return (TieLegendEntry(legend_id=f"DETAIL{ref}", end_zone_dia=dia, end_zone_spacing_mm=end, mid_zone_dia=dia,
                           mid_zone_spacing_mm=mid, inner_dia=None, inner_spacing_mm=None,
                           description=f'Detail "{ref}" ({t.text.strip()[:40]}): {dia}@{end} ends, {dia}@{mid} middle'),
            f'ties "as per detail {ref}" read from the detail at ({t.x:.0f}, {t.y:.0f}): {dia}@{end} end zones, {dia}@{mid} middle')


def resolve_detail_ties(entries, legend: dict, idx: DxfIndex, boxes) -> list[str]:
    """Point every entry whose ties are given by a detail reference at that detail's legend entry."""
    notes, done = [], {}
    for e in entries:
        e = e[0] if isinstance(e, tuple) else e
        if e.tie_legend_id and re.sub(r"\s", "", e.tie_legend_id) in legend:
            continue
        ref = detail_ref(e.tie_text) or detail_ref(e.tie_legend_id)
        if not ref:
            continue
        if ref not in done:
            lg, note = detail_ties(idx, ref, boxes)
            done[ref] = lg
            notes.append(note)
            if lg:
                legend[lg.legend_id] = lg
        if done[ref]:
            e.tie_legend_id = done[ref].legend_id
    return notes
