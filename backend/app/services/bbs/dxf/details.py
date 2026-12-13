"""Bar callouts on a sheet, for the Coverage sheet: every callout ("16#@200c/c", "3-25",
"8# RINGS @100") is either matched to a bar set that was taken off, or listed as not taken off
with the nearest detail title. A drawing then never loses steel silently."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

from ..models import SheetInfo
from .index import DxfIndex
from .notation import is_bar_text

TITLE_RX = re.compile(r"\b(SECTION|SEC\.|DETAIL|DETAILS|ELEVATION|SCHEDULE|TYPICAL|TYP\.|STAIR|STAIRCASE|"
                      r"TABLE|PEDESTAL|FOOTING|WALL|PIT|TANK|SUMP|RAMP|LINTEL|CHAJJA|PARAPET|CORE|"
                      r"RAFT|BEAM|SLAB|COLUMN|PILE|CAP|TRENCH|FLIGHT|LANDING)\b", re.I)
TITLE_BLOCK_RX = re.compile(r"DRG\.?\s*(TITLE|NO)|DRAWING\s*(TITLE|NO)|PROJECT\s*TITLE|CONSULTANT|CHECK|DRAFT|APPROVED", re.I)


@dataclass
class Callout:
    sheet_id: str
    text: str
    x: float
    y: float
    height: float
    title: str = ""          # nearest detail title


def _title_block_region(idx: DxfIndex, sheet: SheetInfo):
    """Box of the title block (a strip on the right or along the bottom), or None."""
    x0, y0, x1, y1 = sheet.bbox
    anchors = [t for t in idx.texts_in(*sheet.bbox) if TITLE_BLOCK_RX.search(t.text)]
    if not anchors:
        return None
    ax = min(t.x for t in anchors)
    ay = max(t.y for t in anchors)
    h = max(t.height for t in anchors) or (sheet.text_height or 100)
    if ax > x0 + 0.7 * (x1 - x0):
        return (ax - 3 * h, y0, x1, y1)
    if ay < y0 + 0.3 * (y1 - y0):
        return (x0, y0, x1, ay + 3 * h)
    return None


def bar_callouts(idx: DxfIndex, sheet: SheetInfo) -> list[Callout]:
    tb = _title_block_region(idx, sheet)
    texts = idx.texts_in(*sheet.bbox)
    titles = [t for t in texts if TITLE_RX.search(t.text) and len(t.text) < 80 and not is_bar_text(t.text)]
    out, seen = [], set()
    for t in texts:
        if not is_bar_text(t.text):
            continue
        if tb and tb[0] <= t.x <= tb[2] and tb[1] <= t.y <= tb[3]:
            continue
        key = (t.text.strip(), round(t.x), round(t.y))
        if key in seen:
            continue
        seen.add(key)
        near = min(titles, key=lambda q: math.dist((q.x, q.y), (t.x, t.y)), default=None)
        out.append(Callout(sheet.id, t.text.strip(), t.x, t.y, t.height or sheet.text_height or 100,
                           near.text.strip() if near else ""))
    # NT5: specs written as dimension text overrides ("#10@150 C/C" over a zone) are callouts too
    for d in idx.dims_in(*sheet.bbox):
        if not d.text or not is_bar_text(d.text):
            continue
        if tb and tb[0] <= d.x <= tb[2] and tb[1] <= d.y <= tb[3]:
            continue
        key = (d.text.strip(), round(d.x), round(d.y))
        if key in seen:
            continue
        seen.add(key)
        near = min(titles, key=lambda q: math.dist((q.x, q.y), (d.x, d.y)), default=None)
        out.append(Callout(sheet.id, d.text.strip(), d.x, d.y, sheet.text_height or 100,
                           near.text.strip() if near else ""))
    return out


def match(callouts: list[Callout], anchors: list[tuple[float, float]], tol_h: float = 25.0) -> tuple[list[Callout], list[Callout]]:
    """Split callouts into (matched, unmatched) against points where bar sets were read,
    within tol_h text heights."""
    hit, miss = [], []
    for c in callouts:
        r = tol_h * c.height
        (hit if any(abs(c.x - x) < r and abs(c.y - y) < r for x, y in anchors) else miss).append(c)
    return hit, miss
