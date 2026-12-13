"""Grid names on a plan (PC3): every counted member is listed with its grid location, so a site
count that disagrees can be checked bay by bay.

A grid bubble is a short name (A, B', AA, 1, 12, 3A) centred in a circle, drawn loose or as a small
block (circle plus text or attribute). Bubbles of one family (letters, or numbers) spread along one
direction: when their x positions spread more than their y positions they name vertical grid lines
at those x, else horizontal lines at those y. Nothing here depends on a layer or a block name.
Without bubbles the plan has no grids and callers keep plan coordinates."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from statistics import pstdev

from .index import DxfIndex

GRID_NAME = re.compile(r"[A-Z]{1,2}'?|\d{1,2}[A-Z]?'?")


@dataclass
class Grids:
    vertical: list[tuple[str, float]] = field(default_factory=list)     # (name, x), sorted by x
    horizontal: list[tuple[str, float]] = field(default_factory=list)   # (name, y), sorted by y

    def __bool__(self) -> bool:
        return bool(self.vertical and self.horizontal)

    @staticmethod
    def _near(lines: list[tuple[str, float]], v: float) -> str:
        if not lines:
            return "?"
        i = min(range(len(lines)), key=lambda k: abs(lines[k][1] - v))
        name, at = lines[i]
        # between two grids (more than a quarter of the bay off the nearest): name both
        j = i + (1 if v > at else -1)
        if 0 <= j < len(lines):
            bay = abs(lines[j][1] - at)
            if bay and abs(v - at) > 0.25 * bay:
                a, b = sorted([(at, name), (lines[j][1], lines[j][0])])
                return f"{a[1]}-{b[1]}"
        return name

    def at(self, x: float, y: float) -> str:
        """'C/4', or 'C-D/4' between grids C and D."""
        return f"{self._near(self.vertical, x)}/{self._near(self.horizontal, y)}"


def _circles(idx: DxfIndex, region) -> list[tuple[float, float, float]]:
    out = []
    for e in idx.ents_in(*region):
        t = e.dxftype()
        if t == "CIRCLE":
            c = e.dxf.center
            out.append((c.x, c.y, e.dxf.radius))
        elif t == "INSERT" and idx.doc is not None:
            blk = idx.doc.blocks.get(e.dxf.name)
            if blk is None or len(blk) > 12:
                continue
            circ = [c for c in blk if c.dxftype() == "CIRCLE"]
            if len(circ) == 1:
                s = abs(e.dxf.get("xscale", 1.0))
                p = e.dxf.insert
                c = circ[0].dxf.center
                out.append((p.x + s * c.x, p.y + s * c.y, s * circ[0].dxf.radius))
    return out


def read_grids(idx: DxfIndex, region) -> Grids:
    circles = _circles(idx, region)
    if not circles:
        return Grids()
    bubbles: dict[str, list[tuple[float, float]]] = {}
    for t in idx.texts_in(*region):
        name = t.text.strip().upper()
        if not GRID_NAME.fullmatch(name):
            continue
        # text is placed by its insertion point: try it and the text's middle
        mid = (t.x + 0.35 * t.height * len(name), t.y + 0.5 * t.height)
        for cx, cy, r in circles:
            if 0.6 * t.height < r < 4 * t.height and min(math.dist(p, (cx, cy)) for p in ((t.x, t.y), mid)) < 0.8 * r:
                bubbles.setdefault(name, []).append((cx, cy))
                break
    letters = {k: v for k, v in bubbles.items() if k[0].isalpha()}
    numbers = {k: v for k, v in bubbles.items() if k[0].isdigit()}
    g = Grids()
    for fam in (letters, numbers):
        if len(fam) < 2:
            continue
        pts = [p for v in fam.values() for p in v]
        vertical = pstdev(p[0] for p in pts) > pstdev(p[1] for p in pts)
        lines = sorted(((k, sum(p[0 if vertical else 1] for p in v) / len(v)) for k, v in fam.items()),
                       key=lambda kv: kv[1])
        if vertical and not g.vertical:
            g.vertical = lines
        elif not vertical and not g.horizontal:
            g.horizontal = lines
    return g
