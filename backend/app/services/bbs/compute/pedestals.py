"""Pedestals: coded extra-bar zones under columns, read from the plan geometry, plus the bent
main bars of pedestal drops.

A zone holds the bars of its code (e.g. F = 32@200 Layer I + 32@200 Layer II) each way, cut to
the zone size less cover. A zone that is also a pedestal (hatched as one) gets main bars each
way: flat run over the zone, down/up the 45-degree side over the drop, then Ld + 10d."""
from __future__ import annotations

import math
from collections import defaultdict

from ..conventions import Conventions
from ..models import BBSMember, BBSRow, ReviewItem
from .common import m


def zone_count(width: float, spacing: float, conv: Conventions) -> int:
    if not spacing or spacing <= 0:
        return 0
    k = conv.pedestal_count_covers
    return math.floor(max(width - k * conv.foundation_cover_mm, 0) / spacing + 1e-6) + 1


def main_bar_cut(run_side: float, drop: float, d: int, conv: Conventions) -> tuple[float, str]:
    c = conv.foundation_cover_mm
    run = run_side - conv.pedestal_run_deduct_mm
    slope = max(drop - c, 0) * math.sqrt(2)
    end = slope + (conv.foundation_ld_d + conv.pedestal_end_extra_d) * d
    return run + 2 * end, f"{run:.0f} + 2 x ({slope:.0f} slope + {conv.foundation_ld_d:g}d + {conv.pedestal_end_extra_d:g}d)"


def pedestal_members(zones, codes: dict[str, list[tuple[int, int]]], is_drop: list[bool], conv: Conventions,
                     drop_mm: float | None, main: tuple[int, int] | None, sheet_id: str = ""
                     ) -> tuple[list[BBSMember], list[ReviewItem]]:
    review: list[ReviewItem] = []
    c = conv.foundation_cover_mm
    groups: dict[tuple, list] = defaultdict(list)
    for z, drop in zip(zones, is_drop):
        w, h = round(z.width / 10) * 10, round(z.height / 10) * 10
        groups[(z.code, w, h, drop)].append(z)
    if any(is_drop):
        if not drop_mm:
            drop_mm = conv.pedestal_drop_mm
            review.append(ReviewItem(element="pedestal", severity="assumption", ref=sheet_id,
                                     text=f"Pedestal depth not read from the drawing: {drop_mm:.0f} mm used"))
        if not main:
            main = (conv.pedestal_main_dia, int(conv.pedestal_main_spacing_mm))
            review.append(ReviewItem(element="pedestal", severity="assumption", ref=sheet_id,
                                     text=f"Pedestal main bars not read from the typical detail: {main[0]}@{main[1]} each way used"))
    members = []
    for (code, w, h, drop), zs in sorted(groups.items(), key=lambda t: (t[0][0] or "", -t[0][1] * t[0][2])):
        nos = len(zs)
        names = ", ".join(sorted({z.name for z in zs if z.name})) or "-"
        rows: list[BBSRow] = []
        for li, (d, s) in enumerate(codes.get(code, []), 1):
            lay = f" Layer {'I' * li}" if len(codes[code]) > 1 else ""
            for axis, run, across in (("X", w, h), ("Y", h, w)):
                rows.append(BBSRow(desc=f"Bottom extra code {code}{lay} along {axis} {d}@{s}", dim=f"{run - 2 * c:.0f}",
                                   nos_members=nos, nbar=zone_count(across, s, conv), dia=d, cut_m=m(run - 2 * c)))
        if drop and main:
            d, s = main
            for axis, run, across in (("X", w, h), ("Y", h, w)):
                cut, how = main_bar_cut(run, drop_mm, d, conv)
                rows.append(BBSRow(desc=f"Pedestal main bar along {axis} {d}@{s}", dim=f"D={drop_mm:.0f}", nos_members=nos,
                                   nbar=zone_count(across, s, conv), dia=d, cut_m=m(cut), remark=how))
        members.append(BBSMember(element="pedestal", item=f"{w:.0f}x{h:.0f}" + (f"x{drop_mm:.0f}" if drop and drop_mm else ""),
                                 description=f"Code {code}" + (" + pedestal" if drop else ""), dims=f"{nos} nos",
                                 remark=names, sheet_id=sheet_id, rows=rows))
    return members, review
