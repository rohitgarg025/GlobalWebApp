"""Cut a sheet into image tiles whose text stays legible for Claude."""
from __future__ import annotations

import math
import re
import statistics
from dataclasses import dataclass

from ..config import settings
from ..dxf.index import DxfIndex

CALLOUT = re.compile(r"^\+?\s*\d{1,3}\s*-\s*\d{1,2}")


@dataclass
class Tile:
    region: tuple[float, float, float, float]   # what is rendered and dumped
    core: tuple[float, float, float, float]     # what this tile is responsible for


def annotation_height(idx: DxfIndex, box) -> float:
    """Height of the small annotation texts (bar callouts) - the text that must stay legible."""
    hs = [t.height for t in idx.texts_in(*box) if t.height > 0 and CALLOUT.match(t.text)]
    if len(hs) < 5:
        hs = [t.height for t in idx.texts_in(*box) if t.height > 0]
    if not hs:
        return max(box[2] - box[0], box[3] - box[1]) / 400
    hs.sort()
    return hs[len(hs) // 4]          # lower quartile: the smallest common text


def tile_span(h: float) -> float:
    """Model width that one tile image may cover."""
    px_per_unit = settings.min_text_px / h
    return settings.tile_long_edge_px / px_per_unit


def grid_tiles(idx: DxfIndex, box, overlap: float = 0.12) -> list[Tile]:
    x0, y0, x1, y1 = box
    h = annotation_height(idx, box)
    span = tile_span(h)
    # tiles keep the image aspect of ~16:9
    tw, th = span, span * 9 / 16
    nx = max(1, math.ceil((x1 - x0) / tw))
    ny = max(1, math.ceil((y1 - y0) / th))
    while nx * ny > settings.max_tiles_per_sheet:
        tw *= 1.15
        th *= 1.15
        nx = max(1, math.ceil((x1 - x0) / tw))
        ny = max(1, math.ceil((y1 - y0) / th))
    cw, ch = (x1 - x0) / nx, (y1 - y0) / ny
    tiles = []
    for j in range(ny):
        for i in range(nx):
            cx0, cy0 = x0 + i * cw, y0 + j * ch
            core = (cx0, cy0, cx0 + cw, cy0 + ch)
            ox, oy = cw * overlap, ch * overlap
            region = (max(x0, cx0 - ox), max(y0, cy0 - oy), min(x1, cx0 + cw + ox), min(y1, cy0 + ch + oy))
            if idx.count_in(*region) > 20:
                tiles.append(Tile(region, core))
    return tiles


def strip_chunks(x0: float, x1: float, span: float, overlap: float = 0.06) -> list[tuple[float, float]]:
    n = max(1, math.ceil((x1 - x0) / span))
    w = (x1 - x0) / n
    return [(max(x0, x0 + k * w - w * overlap), min(x1, x0 + (k + 1) * w + w * overlap)) for k in range(n)]
