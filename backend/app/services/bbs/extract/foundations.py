"""Foundation sheets -> what Claude reads: legend/notes (text only), raft extra bars, footings
and pit/STP walls (image tiles + exact text dump, CORE rule as for slabs and columns)."""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor

from ..config import settings
from ..dxf.index import DxfIndex
from ..dxf.render import render_region
from ..dxf.textdump import region_dump
from ..llm.client import ClaudeExtractor, image_block, text_block
from ..llm.prompts import FOOTING_TASK, FOUNDATION_NOTES_TASK, RAFT_EXTRA_TASK, SYSTEM_PROMPT, WALL_TASK
from ..models import (FootingEntryExtract, FootingSheetExtract, FoundationNotesExtract, RaftExtraBar,
                      RaftExtraTileExtract, SheetInfo, WallEntryExtract, WallSheetExtract)
from .notes import sheet_text_for_notes
from .tiling import grid_tiles


def read_foundation_notes(idx: DxfIndex, sheet: SheetInfo, llm: ClaudeExtractor) -> FoundationNotesExtract:
    txt = sheet_text_for_notes(idx, sheet)
    blocks = [text_block(f"Sheet: {sheet.title} ({sheet.drawing_no} {sheet.revision} {sheet.date})\n\n{txt}"),
              text_block(FOUNDATION_NOTES_TASK)]
    return llm.extract(FoundationNotesExtract, SYSTEM_PROMPT, blocks, tag=f"{sheet.id}_fdn_notes",
                       model=settings.light_model, effort="medium", max_tokens=8000)


def _tiles(idx: DxfIndex, sheet: SheetInfo, tag: str, task: str, **fmt):
    built = []
    for k, t in enumerate(grid_tiles(idx, sheet.bbox)):
        c = t.core
        blocks = [text_block(f"Sheet {sheet.id}: {sheet.title} ({sheet.drawing_no} {sheet.revision} {sheet.date})"),
                  image_block(render_region(idx, t.region, settings.tile_long_edge_px, core=c)),
                  text_block(region_dump(idx, t.region)),
                  text_block(task.format(sheet_title=sheet.title, core_x0=c[0], core_x1=c[2], core_y0=c[1], core_y1=c[3], **fmt))]
        built.append((f"{sheet.id}_{tag}_{k:02d}", blocks, c))
    return built


def _run(llm: ClaudeExtractor, schema, built):
    def one(item):
        tag, blocks, core = item
        return core, llm.extract(schema, SYSTEM_PROMPT, blocks, tag=tag)
    with ThreadPoolExecutor(max_workers=settings.max_concurrency) as ex:
        return list(ex.map(one, built))


def extract_raft_extras(idx: DxfIndex, sheet: SheetInfo, llm: ClaudeExtractor, skip: list[str]) -> tuple[list[RaftExtraBar], list[str]]:
    skip_txt = ", ".join(skip) if skip else "none"
    bars: list[RaftExtraBar] = []
    issues: list[str] = []
    for core, res in _run(llm, RaftExtraTileExtract, _tiles(idx, sheet, "extra", RAFT_EXTRA_TASK, skip=skip_txt)):
        issues += [f"[{sheet.id}] {i}" for i in res.issues]
        bars += [b for b in res.bars if core[0] <= b.anchor_x <= core[2] and core[1] <= b.anchor_y <= core[3]]
    uniq: dict[tuple, RaftExtraBar] = {}
    for b in bars:
        uniq.setdefault((b.position, b.direction, b.dia, b.spacing_mm, round(b.anchor_x / 500), round(b.anchor_y / 500)), b)
    return list(uniq.values()), issues


def _mark_key(marks: list[str]) -> str:
    return "/".join(sorted(re.sub(r"[\s\-]", "", m.upper()) for m in marks))


def extract_footings(idx: DxfIndex, sheets: list[SheetInfo], llm: ClaudeExtractor):
    entries: dict[str, tuple[FootingEntryExtract, str]] = {}
    issues: list[str] = []
    for sh in sheets:
        for _, res in _run(llm, FootingSheetExtract, _tiles(idx, sh, "ftg", FOOTING_TASK)):
            issues += [f"[{sh.id}] {i}" for i in res.issues]
            for e in res.entries:
                key = _mark_key(e.marks)
                old = entries.get(key)
                if old is None or len(e.bar_sets) > len(old[0].bar_sets):
                    entries[key] = (e, sh.id)
    return list(entries.values()), issues


def extract_walls(idx: DxfIndex, sheets: list[SheetInfo], llm: ClaudeExtractor):
    walls: dict[tuple, tuple[WallEntryExtract, str]] = {}
    issues: list[str] = []
    for sh in sheets:
        for _, res in _run(llm, WallSheetExtract, _tiles(idx, sh, "wall", WALL_TASK)):
            issues += [f"[{sh.id}] {i}" for i in res.issues]
            for w in res.walls:
                walls.setdefault((w.name.upper().strip(), round(w.thickness_mm), round(w.length_mm)), (w, sh.id))
    return list(walls.values()), issues
