"""Slab reinforcement plans -> bar sets per panel."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from ..config import settings
from ..dxf.index import DxfIndex
from ..dxf.render import render_region
from ..dxf.textdump import region_dump
from ..llm.client import ClaudeExtractor, image_block, text_block
from ..llm.prompts import SLAB_TASK, SYSTEM_PROMPT
from ..models import SheetInfo, SlabBarExtract, SlabLegendEntry, SlabTileExtract
from .tiling import grid_tiles


def extract_slab_sheet(idx: DxfIndex, sheet: SheetInfo, llm: ClaudeExtractor, legend: list[SlabLegendEntry]):
    leg = "; ".join(f"{e.letter}={e.dia}@{e.spacing_mm}" for e in legend) or "not found - read it from the drawing"
    built = []
    for k, t in enumerate(grid_tiles(idx, sheet.bbox)):
        c = t.core
        blocks = [image_block(render_region(idx, t.region, settings.tile_long_edge_px, core=c)),
                  text_block(region_dump(idx, t.region)),
                  text_block(SLAB_TASK.format(core_x0=c[0], core_x1=c[2], core_y0=c[1], core_y1=c[3], legend=leg))]
        built.append((f"{sheet.id}_slab_{k:02d}", blocks, c))

    def run(item):
        tag, blocks, core = item
        return core, llm.extract(SlabTileExtract, SYSTEM_PROMPT, blocks, tag=tag)

    bars: list[SlabBarExtract] = []
    issues: list[str] = []
    with ThreadPoolExecutor(max_workers=settings.max_concurrency) as ex:
        for core, res in ex.map(run, built):
            issues += [f"[{sheet.id}] {i}" for i in res.issues]
            for b in res.bars:
                # keep only sets anchored in this tile's core (Claude is asked to do the same)
                if core[0] <= b.anchor_x <= core[2] and core[1] <= b.anchor_y <= core[3]:
                    bars.append(b)
    # duplicates from overlapping tiles
    uniq: dict[tuple, SlabBarExtract] = {}
    for b in bars:
        key = (b.letter, b.position, b.direction, round(b.anchor_x / 300), round(b.anchor_y / 300))
        uniq.setdefault(key, b)
    return list(uniq.values()), issues
