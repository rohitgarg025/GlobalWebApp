"""Sheet-level legends and general notes, read from the sheet text only (cheap model)."""
from __future__ import annotations

import re

from ..config import settings
from ..dxf.index import DxfIndex
from ..llm.client import ClaudeExtractor, text_block
from ..llm.prompts import NOTES_TASK, SYSTEM_PROMPT
from ..models import SheetInfo, SheetNotesExtract

_SKIP = re.compile(r"^(\+?\s*\d{1,3}\s*-\s*\d{1,2}.*|0|Ø|\d{1,6}|[A-Z]\d{0,2}|\(.*X.*\))$", re.I)


def sheet_text_for_notes(idx: DxfIndex, sheet: SheetInfo, max_lines: int = 2500) -> str:
    """Legend rows and notes, without the thousands of bar callouts and dimension numbers.
    Legend rows ('C4' next to '10 (2L)@175c/c') are kept by pairing short codes with the
    text to their right on the same line."""
    texts = idx.texts_in(*sheet.bbox)
    h = sheet.text_height or 200
    keep = [t for t in texts if not _SKIP.match(t.text.strip())]
    codes = [t for t in texts if re.fullmatch(r"[A-Z]{1,2}\d{0,2}[A-Z]?", t.text.strip())]
    lines = []
    for t in sorted(keep, key=lambda t: (-round(t.y / (1.5 * h)), t.x)):
        left = [c for c in codes if abs(c.y - t.y) < 0.8 * h and 0 < t.x - c.x < 25 * h]
        prefix = (min(left, key=lambda c: t.x - c.x).text + "  ") if left and re.search(r"@|c/c|\dL", t.text, re.I) else ""
        lines.append(f"({t.x:.0f},{t.y:.0f}) {prefix}{t.text}")
    return "\n".join(lines[:max_lines])


def read_notes(idx: DxfIndex, sheet: SheetInfo, llm: ClaudeExtractor) -> SheetNotesExtract:
    txt = sheet_text_for_notes(idx, sheet)
    blocks = [text_block(f"Sheet: {sheet.title} ({sheet.drawing_no} {sheet.revision} {sheet.date})\n\n{txt}"),
              text_block(NOTES_TASK)]
    return llm.extract(SheetNotesExtract, SYSTEM_PROMPT, blocks, tag=f"{sheet.id}_notes",
                       model=settings.light_model, effort="medium", max_tokens=8000)
