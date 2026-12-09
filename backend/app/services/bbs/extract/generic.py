"""Any member: Claude takes off every bar set on sheets no specialised reader covers
(sections, pits, walls, stairs, tanks, lintels, dowels...)."""
from __future__ import annotations

from ..llm.client import ClaudeExtractor
from ..llm.prompts import GENERIC_TASK
from ..models import GenericBarSet, GenericTileExtract, SheetInfo
from ..dxf.index import DxfIndex
from .foundations import _run, _tiles


def extract_generic(idx: DxfIndex, sheet: SheetInfo, llm: ClaudeExtractor) -> tuple[list[GenericBarSet], list[str]]:
    sets: list[GenericBarSet] = []
    notes: list[str] = []
    for core, res in _run(llm, GenericTileExtract, _tiles(idx, sheet, "gen", GENERIC_TASK)):
        notes += [f"[{sheet.id}] {n}" for n in res.not_taken_off]
        sets += [b for b in res.bar_sets if core[0] <= b.anchor_x <= core[2] and core[1] <= b.anchor_y <= core[3]]
    uniq: dict[tuple, GenericBarSet] = {}
    for b in sets:
        uniq.setdefault((b.callout.strip().upper(), round(b.anchor_x / 100), round(b.anchor_y / 100)), b)
    return list(uniq.values()), notes
