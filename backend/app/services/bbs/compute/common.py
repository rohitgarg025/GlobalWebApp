"""Small, tested building blocks for cut lengths (all inputs in mm, outputs in m)."""
from __future__ import annotations

import math

from ..conventions import Conventions
from ..models import BBSRow


def m(x: float) -> float:
    return round(x / 1000.0, 3)


def ring(a: float, h: float, d: int, hook_d: float, bends: int, ded_d: float) -> tuple[float, str]:
    """Closed ring a x h (outer bar dims) with two 135-degree hooks. Returns (cut mm, Excel formula in m)."""
    cut = 2 * (a + h) + 2 * hook_d * d - bends * ded_d * d
    f = f"2*({a / 1000:g}+{h / 1000:g})+2*{hook_d:g}*{d / 1000:g}-{bends}*{ded_d:g}*{d / 1000:g}"
    return cut, f


def link(length: float, d: int, hook_d: float, bends: int, ded_d: float) -> tuple[float, str]:
    cut = length + 2 * hook_d * d - bends * ded_d * d
    f = f"{length / 1000:g}+2*{hook_d:g}*{d / 1000:g}-{bends}*{ded_d:g}*{d / 1000:g}"
    return cut, f


def straight_rows(desc: str, nbar: float, d: int, cut_mm: float, conv: Conventions, lap_d: float,
                  nos_members: float = 1, remark: str = "", dim: str = "") -> list[BBSRow]:
    """A bar of total length cut_mm; if longer than stock it is cut into equal pieces plus laps."""
    rows = []
    if cut_mm > conv.stock_length_mm:
        pcs = math.ceil(cut_mm / conv.stock_length_mm)
        rows.append(BBSRow(desc=f"{desc} (in {pcs} pcs)", dim=dim or f"{cut_mm / 1000:.3f} m total", nos_members=nos_members,
                           nbar=nbar * pcs, dia=d, cut_m=m(cut_mm / pcs), remark=remark))
        rows.append(BBSRow(desc="Lap", dim=f"{lap_d:g}d", nos_members=nos_members, nbar=nbar * (pcs - 1), dia=d,
                           cut_m=m(lap_d * d), remark=remark))
    else:
        rows.append(BBSRow(desc=desc, dim=dim, nos_members=nos_members, nbar=nbar, dia=d, cut_m=m(cut_mm), remark=remark))
    return rows


def count_at_spacing(length: float, spacing: float, plus_one: bool = False) -> int:
    if length <= 0 or spacing <= 0:
        return 0
    return math.ceil(length / spacing - 1e-6) + (1 if plus_one else 0)
