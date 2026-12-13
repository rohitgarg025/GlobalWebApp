"""Plan regions inside one sheet (SH6): a sheet often carries several plans side by side (two wings,
part 1 / part 2, a key plan). Each is an island of drawing, found by rasterising entity extents at a
cell size taken from the sheet and joining touching cells. Counts and lookups are then made per region,
so labels of one plan are never grouped with labels of another that happen to share a grid line."""
from __future__ import annotations

import numpy as np
from scipy import ndimage

from .index import DxfIndex


class Regions:
    """Plan regions of a sheet: `boxes` (largest first) and `at(x, y)`, the index of the region whose
    drawing holds the point (by raster cell, so overlapping boxes are no problem), -1 when none."""
    def __init__(self, boxes, lab=None, ids=None, origin=(0.0, 0.0), cell=1.0):
        self.boxes, self._lab, self._ids, self._o, self._cell = boxes, lab, ids or {}, origin, cell

    def at(self, x: float, y: float) -> int:
        if self._lab is None:
            return -1
        i, j = int((x - self._o[0]) / self._cell), int((y - self._o[1]) / self._cell)
        ny, nx = self._lab.shape
        if not (0 <= i < nx and 0 <= j < ny):
            return -1
        return self._ids.get(int(self._lab[j, i]), -1)

    def __len__(self):
        return len(self.boxes)


def plan_regions(idx: DxfIndex, box, cells: int = 400, min_entities: int = 50,
                 min_share: float = 0.02) -> Regions:
    """Regions of drawing inside box, largest first. `cells` sets the raster (cells along the longer side);
    a gap of more than about two cells separates regions. Regions with fewer than min_entities entities or
    smaller than min_share of the sheet's area (title block bits, notes) are left out."""
    x0, y0, x1, y1 = box
    b = idx.boxes
    w, h = x1 - x0, y1 - y0
    inside = (b[:, 0] >= x0) & (b[:, 2] <= x1) & (b[:, 1] >= y0) & (b[:, 3] <= y1)
    # frames and borders would join everything: leave out entities spanning most of the sheet
    inside &= ((b[:, 2] - b[:, 0]) < 0.8 * w) & ((b[:, 3] - b[:, 1]) < 0.8 * h)
    bb = b[inside]
    if len(bb) == 0:
        return Regions([])
    cell = max(w, h) / cells
    nx, ny = int(w / cell) + 2, int(h / cell) + 2
    i0 = np.clip(((bb[:, 0] - x0) / cell).astype(int), 0, nx - 1)
    i1 = np.clip(((bb[:, 2] - x0) / cell).astype(int), 0, nx - 1)
    j0 = np.clip(((bb[:, 1] - y0) / cell).astype(int), 0, ny - 1)
    j1 = np.clip(((bb[:, 3] - y0) / cell).astype(int), 0, ny - 1)
    diff = np.zeros((ny + 1, nx + 1), dtype=np.int32)
    np.add.at(diff, (j0, i0), 1)
    np.add.at(diff, (j0, i1 + 1), -1)
    np.add.at(diff, (j1 + 1, i0), -1)
    np.add.at(diff, (j1 + 1, i1 + 1), 1)
    occ = diff.cumsum(0).cumsum(1)[:ny, :nx] > 0
    lab, n = ndimage.label(ndimage.binary_dilation(occ, iterations=2))
    cx = ((bb[:, 0] + bb[:, 2]) / 2 - x0) / cell
    cy = ((bb[:, 1] + bb[:, 3]) / 2 - y0) / cell
    owner = lab[np.clip(cy.astype(int), 0, ny - 1), np.clip(cx.astype(int), 0, nx - 1)]
    counts = np.bincount(owner, minlength=n + 1)
    found = []
    for k, sl in enumerate(ndimage.find_objects(lab), 1):
        if sl is None or counts[k] < min_entities:
            continue
        js, is_ = sl
        r = (x0 + is_.start * cell, y0 + js.start * cell, x0 + is_.stop * cell, y0 + js.stop * cell)
        if (r[2] - r[0]) * (r[3] - r[1]) < min_share * w * h:
            continue
        found.append((k, r))
    found.sort(key=lambda kr: -(kr[1][2] - kr[1][0]) * (kr[1][3] - kr[1][1]))
    return Regions([r for _, r in found], lab, {k: n for n, (k, _) in enumerate(found)}, (x0, y0), cell)
