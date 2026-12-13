"""Beam detail sheets -> BeamLineExtract list.

Rows of elevations are found from the beam mark labels; each row goes to Claude as one
request (a few image strips covering the row plus the exact text dump), so a 70 m continuous
beam is never cut between requests."""
from __future__ import annotations

import logging
import re
import statistics
from concurrent.futures import ThreadPoolExecutor

from ..config import settings
from ..dxf.index import DxfIndex
from ..dxf.render import render_region
from ..dxf.textdump import horizontal_scale, region_dump
from ..llm.client import ClaudeExtractor, image_block, text_block
from ..dxf.notation import member_marks
from ..llm.prompts import BEAM_ROW_TASK, SYSTEM_PROMPT
from ..models import BeamLineExtract, BeamRowExtract, SheetInfo, StirrupLegendEntry
from .tiling import CALLOUT, annotation_height, strip_chunks, tile_span

log = logging.getLogger(__name__)
# B12, B12A, B3(450X600), B3[450X600], B3 (450 x 600), LB8[230x775] ...
# beam mark labels: dxf/notation.member_marks (NT10)
MAX_IMAGES_PER_CALL = 4


def find_rows(idx: DxfIndex, sheet: SheetInfo) -> list[tuple[tuple, tuple]]:
    """Horizontal bands, one per row of elevations, each with the y-range of that row's mark labels."""
    x0, y0, x1, y1 = sheet.bbox
    texts = idx.texts_in(*sheet.bbox)
    labels = [t for t in texts if member_marks(t.text) and abs(t.rot) < 1]
    if not labels:
        return []
    h = statistics.median([t.height for t in labels if t.height > 0] or [sheet.text_height or 250])
    ys = sorted({round(t.y) for t in labels}, reverse=True)
    rows: list[list[float]] = []
    for y in ys:
        if rows and abs(rows[-1][-1] - y) < 4 * h:
            rows[-1].append(y)
        else:
            rows.append([y])
    row_y = [statistics.mean(r) for r in rows]        # top to bottom
    row_rng = [(min(r) - 1.5 * h, max(r) + 1.5 * h) for r in rows]
    callouts = [t for t in texts if CALLOUT.match(t.text.strip())]
    # are labels below their elevation (most common) or above it?
    above = below = 0
    for k, y in enumerate(row_y):
        up = row_y[k - 1] if k > 0 else y1
        dn = row_y[k + 1] if k + 1 < len(row_y) else y0
        win = 15 * h
        above += sum(1 for c in callouts if y < c.y < min(y + (up - y) * 0.5, y + win))
        below += sum(1 for c in callouts if max(y - (y - dn) * 0.5, y - win) < c.y < y)
    labels_below = above >= below
    # firmer: stirrup dimensions sit between a label row and its elevation (rows packed tight make the
    # callout count above and below come out even)
    from .beam_elevations import _stirrup_no_legs
    from ..dxf.notation import stirrup
    ring_y = [d.p0[1] for d in idx.dims_in(*sheet.bbox) if stirrup(d.text) or _stirrup_no_legs(d.text)]
    if ring_y:
        d_up = sum(1 for y in row_y for ry in ring_y if 0 < ry - y < 4 * h)
        d_dn = sum(1 for y in row_y for ry in ring_y if 0 < y - ry < 4 * h)
        if d_up != d_dn:
            labels_below = d_up > d_dn
    gaps = [a - b for a, b in zip(row_y, row_y[1:])]
    typical = statistics.median(gaps) if gaps else 40 * h

    def reach(y, sign):
        """Furthest callout belonging to the row at y, looking up (sign=1) or down (-1)."""
        near = [c.y for c in callouts if 0 < sign * (c.y - y) < 1.2 * typical]
        return y + sign * (max(sign * (cy - y) for cy in near) + 4 * h) if near else y + sign * typical

    bands = []
    for k, y in enumerate(row_y):
        if labels_below:
            top = (row_y[k - 1] - 2 * h) if k > 0 else min(y1, reach(y, 1))
            bot = y - 3 * h
        else:
            top = y + 3 * h
            bot = (row_y[k + 1] + 2 * h) if k + 1 < len(row_y) else max(y0, reach(y, -1))
        bands.append(((x0, max(bot, y0), x1, min(top, y1)), row_rng[k]))
    return bands


def extract_beam_sheet(idx: DxfIndex, sheet: SheetInfo, llm: ClaudeExtractor,
                       legend: list[StirrupLegendEntry]) -> tuple[list[BeamLineExtract], list[str]]:
    legend_txt = "; ".join(f"{e.code}={e.dia}({e.legs}L)@{e.spacing_mm}" for e in legend) or "not found - read it from the drawing"
    bands = find_rows(idx, sheet)
    issues = []
    if not bands:
        issues.append(f"{sheet.id}: no beam mark labels found - sheet skipped")
        return [], issues
    jobs = []
    for r, (band, lab_rng) in enumerate(bands):
        bx0, by0, bx1, by1 = band
        texts = [t for t in idx.texts_in(*band) if t.text.strip()]
        if not texts:
            continue
        b = idx.boxes
        inside = (b[:, 1] >= by0) & (b[:, 3] <= by1) & (b[:, 0] >= bx0) & (b[:, 2] <= bx1) & ((b[:, 2] - b[:, 0]) < 0.9 * (bx1 - bx0))
        if inside.any():
            bx0, bx1 = max(bx0, b[inside, 0].min() - 500), min(bx1, b[inside, 2].max() + 500)
        h = annotation_height(idx, (bx0, by0, bx1, by1))
        span = max(tile_span(h), (by1 - by0) * 1.2)
        chunks = strip_chunks(bx0, bx1, span)
        # one request per group of chunks; one extra chunk on the right as context
        step = MAX_IMAGES_PER_CALL - 1 if len(chunks) > MAX_IMAGES_PER_CALL else MAX_IMAGES_PER_CALL
        for g in range(0, len(chunks), step):
            core = (chunks[g][0] if g else bx0, chunks[min(g + step, len(chunks)) - 1][1])
            use = chunks[g:g + MAX_IMAGES_PER_CALL]
            jobs.append((r, g, (use[0][0], by0, use[-1][1], by1), core, use, lab_rng))

    def build(job):            # rendering is not thread-safe: done sequentially
        r, g, region, core, use, lab_rng = job
        hs = horizontal_scale(idx, region)
        blocks = []
        for cx0, cx1 in use:
            blocks.append(text_block(f"Image: x {cx0:.0f}..{cx1:.0f}, y {region[1]:.0f}..{region[3]:.0f}"))
            blocks.append(image_block(render_region(idx, (cx0, region[1], cx1, region[3]), settings.tile_long_edge_px)))
        blocks.append(text_block(region_dump(idx, region)))
        blocks.append(text_block(BEAM_ROW_TASK.format(core_x0=core[0], core_x1=core[1], label_y0=lab_rng[0], label_y1=lab_rng[1], legend=legend_txt,
                                                      hscale=f"{hs:.3f}" if hs else "unknown")))
        return r, g, blocks

    def run(item):
        r, g, blocks = item
        res = llm.extract(BeamRowExtract, SYSTEM_PROMPT, blocks, tag=f"{sheet.id}_beamrow{r:02d}_{g:02d}")
        for ln in res.lines:
            ln.issues = [f"[{sheet.id} row {r + 1}] {i}" for i in ln.issues]
        return res

    built = [build(j) for j in jobs]
    out: dict[tuple, BeamLineExtract] = {}
    with ThreadPoolExecutor(max_workers=settings.max_concurrency) as ex:
        for res in ex.map(run, built):
            issues += res.row_issues
            for ln in res.lines:
                key = (tuple(ln.marks[:1]), round(ln.label_x / 500))
                if key not in out or len(ln.bars) > len(out[key].bars):
                    out[key] = ln
    return list(out.values()), issues
