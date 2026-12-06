"""Column schedule sheets -> column entries for one floor band, plus the tie legend."""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor

from ..config import settings
from ..dxf.index import DxfIndex
from ..dxf.render import render_region
from ..dxf.textdump import region_dump
from ..llm.client import ClaudeExtractor, image_block, text_block
from ..llm.prompts import COLUMN_TASK, SYSTEM_PROMPT
from ..models import ColumnEntryExtract, ColumnSheetExtract, SheetInfo, TieLegendEntry
from .tiling import grid_tiles


def extract_column_sheets(idx: DxfIndex, sheets: list[SheetInfo], llm: ClaudeExtractor, band_hint: str):
    built = []
    for sh in sheets:
        for k, t in enumerate(grid_tiles(idx, sh.bbox)):
            c = t.core
            blocks = [text_block(f"Sheet {sh.id}: {sh.title} ({sh.drawing_no} {sh.revision} {sh.date})"),
                      image_block(render_region(idx, t.region, settings.tile_long_edge_px, core=c)),
                      text_block(region_dump(idx, t.region)),
                      text_block(COLUMN_TASK.format(band_hint=band_hint, core_x0=c[0], core_x1=c[2], core_y0=c[1], core_y1=c[3]))]
            built.append((f"{sh.id}_col_{k:02d}", sh, blocks))

    def run(item):
        tag, sh, blocks = item
        return sh, llm.extract(ColumnSheetExtract, SYSTEM_PROMPT, blocks, tag=tag)

    entries: dict[str, tuple[ColumnEntryExtract, str]] = {}
    legend: dict[str, TieLegendEntry] = {}
    bands, issues = set(), []
    with ThreadPoolExecutor(max_workers=settings.max_concurrency) as ex:
        for sh, res in ex.map(run, built):
            bands.update(res.band_labels_seen)
            issues += [f"[{sh.id}] {i}" for i in res.issues]
            for e in res.entries:
                key = "/".join(sorted(m.upper().replace("-", "").replace(" ", "") for m in e.marks))
                old = entries.get(key)
                if old is None or (len(e.bars) > len(old[0].bars)) or (old[0].confidence == "low" and e.confidence != "low"):
                    entries[key] = (e, sh.id)
            for lg in res.tie_legend:
                legend.setdefault(re.sub(r"\s", "", lg.legend_id), lg)
    return list(entries.values()), legend, sorted(bands), issues
