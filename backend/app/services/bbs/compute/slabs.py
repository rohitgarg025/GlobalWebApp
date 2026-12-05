"""Slab bar sets -> BBS rows, grouped by panel mark. Panels that carry only their mark on the
drawing are taken as copies of the detailed panel(s) with the same mark."""
from __future__ import annotations

import math
from collections import defaultdict

from ..conventions import Conventions
from ..models import BBSMember, BBSRow, ReviewItem, SlabBarExtract, SlabLegendEntry
from .common import m, straight_rows


def slab_members(bars: list[SlabBarExtract], legend: list[SlabLegendEntry], panel_labels: dict[str, list[tuple]],
                 conv: Conventions, sheet_id: str = "") -> tuple[list[BBSMember], list[ReviewItem]]:
    leg = {e.letter.upper(): e for e in legend}
    review: list[ReviewItem] = []
    t, c = conv.slab_thickness_mm, conv.slab_cover_mm
    groups: dict[str, list[SlabBarExtract]] = defaultdict(list)
    for b in bars:
        groups[(b.panel_mark or "UNMARKED").upper()].append(b)
    members = []
    for mark in sorted(groups, key=lambda k: (k == "UNMARKED", len(k), k)):
        sets = groups[mark]
        labels = panel_labels.get(mark, [])
        # which labelled panels carry bars: nearest label of this mark to each anchor
        detailed = set()
        for b in sets:
            if labels:
                detailed.add(min(range(len(labels)), key=lambda i: math.dist(labels[i], (b.anchor_x, b.anchor_y))))
        n_all, n_det = len(labels), max(len(detailed), 1)
        mult = 1.0
        if n_all > n_det:
            mult = round(n_all / n_det, 2)
            review.append(ReviewItem(element="slab", severity="assumption",
                                     text=f"{mark}: {n_all} panels marked, bars drawn in {n_det}; others taken as identical (x{mult})", ref=sheet_id))
        rows: list[BBSRow] = []
        for b in sorted(sets, key=lambda b: (b.position != "bottom", b.letter or "", -b.bar_length_mm)):
            e = leg.get((b.letter or "").upper())
            d = b.dia or (e.dia if e else None)
            s = b.spacing_mm or (e.spacing_mm if e else None)
            if not (d and s):
                review.append(ReviewItem(element="slab", text=f"{mark}: bar '{b.letter}' not in legend - skipped", ref=sheet_id))
                continue
            n = math.floor(b.distribution_mm / s) + 1
            if b.position == "top":
                add = 2 * (t - 2 * c) if conv.slab_top_leg == "two_legs" else 0
                rem = f"top; {b.length_basis}; + 2 legs {t - 2 * c:.0f}" if add else f"top; {b.length_basis}"
            else:
                add = 2 * conv.slab_bottom_anchorage_mm
                rem = f"bottom; {b.length_basis}; + {conv.slab_bottom_anchorage_mm:.0f} each support"
            cut = b.bar_length_mm + add
            desc = f"{b.position.title()} bar '{b.letter or '-'}' #{d}@{s} c/c ({b.direction})"
            rows += straight_rows(desc, n, d, cut, conv, conv.beam_lap_d, mult, remark=rem, dim=f"{b.bar_length_mm:.0f}")
            if b.confidence == "low":
                review.append(ReviewItem(element="slab", text=f"{mark}: low-confidence read of bar '{b.letter}' near ({b.anchor_x:.0f},{b.anchor_y:.0f})", ref=sheet_id))
        if conv.slab_chairs_per_m2 > 0:
            xs = [b.bar_length_mm for b in sets if b.position == "bottom" and b.direction == "x"]
            ys = [b.bar_length_mm for b in sets if b.position == "bottom" and b.direction == "y"]
            if xs and ys:
                area = max(xs) * max(ys) / 1e6 * n_det
                rows.append(BBSRow(desc="Chairs", nos_members=mult, nbar=math.ceil(area / n_det * conv.slab_chairs_per_m2),
                                   dia=conv.slab_chair_dia, cut_m=m(conv.slab_chair_length_mm),
                                   remark=f"{conv.slab_chairs_per_m2}/m2 on ~{area / n_det:.0f} m2 per panel"))
        members.append(BBSMember(element="slab", item=mark, description="Slab panel", sheet_id=sheet_id,
                                 dims=f"{n_all or '?'} panel(s)", remark=f"{n_det} detailed on drawing", rows=rows))
    return members, review
