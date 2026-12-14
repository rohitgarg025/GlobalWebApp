"""Compact, exact text of a region for the prompt: every text, dimension and leader with
model coordinates. Claude reads numbers from here (exact) and layout from the image."""
from __future__ import annotations

import re

from .index import DxfIndex

_DIA_SYMBOL = re.compile(r"^(0|Ø|%%C|ϕ|φ|#)$")


def region_dump(idx: DxfIndex, region, max_lines: int = 6000, skip_dia_symbols: bool = True) -> str:
    x0, y0, x1, y1 = region
    lines = []
    texts = idx.texts_in(x0, y0, x1, y1)
    texts.sort(key=lambda t: (-round(t.y / max(t.height, 1) / 2), t.x))
    for t in texts:
        if skip_dia_symbols and _DIA_SYMBOL.match(t.text):
            continue
        rot = f" rot={t.rot:.0f}" if abs(t.rot) > 1 else ""
        lines.append(f'T ({t.x:.0f},{t.y:.0f}) h={t.height:.0f}{rot} [{t.layer}] "{t.text}"')
    for d in idx.dims_in(x0, y0, x1, y1):
        lines.append(f'D "{d.text}" value={d.value:.0f} ext1=({d.p1[0]:.0f},{d.p1[1]:.0f}) ext2=({d.p2[0]:.0f},{d.p2[1]:.0f}) '
                     f'line=({d.p0[0]:.0f},{d.p0[1]:.0f}) angle={d.angle:.0f} [{d.layer}]')
    for l in idx.leaders_in(x0, y0, x1, y1):
        pts = " -> ".join(f"({p[0]:.0f},{p[1]:.0f})" for p in l[:4])
        lines.append(f"L arrow {pts}")
    if len(lines) > max_lines:
        lines = lines[:max_lines] + [f"... {len(lines) - max_lines} more items cut"]
    head = (f"Region x {x0:.0f}..{x1:.0f}, y {y0:.0f}..{y1:.0f} (model units). "
            "T = text at insertion point, h = text height; D = dimension (value = measured length, ext1/ext2 = the two "
            "points it measures between, line = where the dimension line sits); L = leader, first point is the arrow tip.")
    return head + "\n" + "\n".join(lines)


def horizontal_scale(idx: DxfIndex, region) -> float | None:
    """Ratio of dimension text value to measured length for plain numeric horizontal dims.
    1.0 means the drawing is to scale in x. Returns None if it cannot tell."""
    rs = []
    for d in idx.dims_in(*region):
        m = re.fullmatch(r"\s*(\d{2,6})\s*", d.text.split("[")[0])
        if m and d.value > 50 and abs(d.angle) % 180 < 1:
            rs.append(float(m.group(1)) / d.value)
    if len(rs) < 3:
        return None
    rs.sort()
    return rs[len(rs) // 2]
