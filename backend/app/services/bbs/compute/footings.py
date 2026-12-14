"""Footings and pit / STP walls -> BBS rows."""
from __future__ import annotations

import math
import re

from ..conventions import Conventions
from ..models import BBSMember, BBSRow, FootingEntryExtract, FoundationBarSet, ReviewItem, WallEntryExtract
from .common import m, straight_rows


def _norm(mk: str) -> str:
    return re.sub(r"[\s\-]", "", mk.upper())


def spread(width: float, spacing: float, cover: float) -> int:
    if not spacing or spacing <= 0:
        return 0
    return math.floor(max(width - 2 * cover, 0) / spacing + 1e-6) + 1


def _n(bs: FoundationBarSet, across: float, cover: float) -> int | None:
    if bs.count:
        return bs.count
    if bs.spacing_mm:
        return spread(across, bs.spacing_mm, cover)
    return None


def footing_members(entries: list[tuple[FootingEntryExtract, str]], counts: dict[str, int], conv: Conventions
                    ) -> tuple[list[BBSMember], list[ReviewItem]]:
    members, review = [], []
    c = conv.foundation_cover_mm
    for e, sheet_id in entries:
        if not e.marks:
            review.append(ReviewItem(element="footing", ref=sheet_id,
                                     text=f"A {e.length_mm:.0f}x{e.width_mm:.0f} footing was read without a mark - not taken off"))
            continue
        marks = [_norm(x) for x in e.marks]
        item = "/".join(marks)
        got = {mk: counts.get(mk) for mk in marks}
        nos = sum(v for v in got.values() if v) or len(marks)
        if not any(got.values()):
            review.append(ReviewItem(element="footing", text=f"{item}: not found on the plan - 1 no. per mark assumed", ref=sheet_id))
        if e.confidence == "low":
            review.append(ReviewItem(element="footing", text=f"{item}: low-confidence read - check", ref=sheet_id))
        review += [ReviewItem(element="footing", text=f"{item}: {i}", ref=sheet_id) for i in e.issues]
        L, W = max(e.length_mm, e.width_mm), min(e.length_mm, e.width_mm)
        D = e.depth_mm or 0
        rows: list[BBSRow] = []
        for bs in e.bar_sets:
            label = bs.callout or f"{bs.dia}"
            if bs.role in ("bottom", "top", "extra_bottom", "extra_top"):
                top = "top" in bs.role
                fixed = conv.footing_top_leg_mm if top else conv.footing_bottom_leg_mm
                if bs.leg_mm:
                    leg = bs.leg_mm
                elif fixed:
                    leg = fixed
                elif bs.legs != "none" and D:
                    leg = D - 2 * c
                else:
                    leg = 0
                ends = {"none": 0, "one": 1, "both": 2}[bs.legs] if not fixed else 2
                dirs = [bs.direction] if bs.direction in ("along_length", "along_width") else ["along_length", "along_width"]
                for dr in dirs:
                    run, across = (L, W) if dr == "along_length" else (W, L)
                    cut = (bs.bar_length_mm or run - 2 * c) + ends * leg
                    n = _n(bs, across, c)
                    if n is None:
                        review.append(ReviewItem(element="footing", text=f"{item}: '{label}' has no spacing or count - skipped", ref=sheet_id))
                        continue
                    span = "long" if dr == "along_length" else "short"
                    rows += straight_rows(f"{'Top' if top else 'Bottom'} {span} span {bs.dia}" + (f"@{bs.spacing_mm}" if bs.spacing_mm else ""),
                                          n * bs.faces, bs.dia, cut, conv, conv.raft_lap_d, nos_members=nos,
                                          remark=f"{label}; legs {ends}x{leg:.0f}" if ends and leg else label)
            elif bs.role in ("dowel", "vertical"):
                cut = bs.bar_length_mm or (D - c + (bs.leg_mm or 12 * bs.dia) + conv.column_lap_d * bs.dia)
                if not bs.bar_length_mm:
                    review.append(ReviewItem(element="footing", severity="assumption", ref=sheet_id,
                                             text=f"{item}: dowel length taken as D - c + leg + {conv.column_lap_d:g}d lap"))
                rows.append(BBSRow(desc=f"Dowel {label}", nos_members=nos, nbar=(bs.count or 1) * bs.faces, dia=bs.dia, cut_m=m(cut)))
            elif bs.bar_length_mm:
                rows.append(BBSRow(desc=f"{bs.role.title()} {label}", nos_members=nos, nbar=(bs.count or 1) * bs.faces,
                                   dia=bs.dia, cut_m=m(bs.bar_length_mm)))
            else:
                review.append(ReviewItem(element="footing", text=f"{item}: '{label}' ({bs.role}) has no length - skipped", ref=sheet_id))
        members.append(BBSMember(element="footing", item=item, description=f"{e.kind} footing",
                                 dims=f"{e.length_mm:.0f}x{e.width_mm:.0f}" + (f", D={D:.0f}" if D else ""),
                                 remark="nos: " + ", ".join(f"{k}={v or '?'}" for k, v in got.items()), sheet_id=sheet_id, rows=rows))
    return members, review


def missing_footings(counts: dict[str, int], read: set[str], ref: str = "") -> list[ReviewItem]:
    """Footing marks seen on the plan with no detail read: listed, not guessed."""
    return [ReviewItem(element="footing", ref=ref,
                       text=f"{mk}: {n} on the plan, but no footing detail (size, depth, bars) was found - not taken off")
            for mk, n in sorted(counts.items()) if mk not in read]


def wall_members(walls: list[tuple[WallEntryExtract, str]], conv: Conventions) -> tuple[list[BBSMember], list[ReviewItem]]:
    members, review = [], []
    c = conv.wall_cover_mm
    for w, sheet_id in walls:
        item = w.name.upper()
        if w.thickness_mm <= 0 or w.length_mm <= 0 or w.height_mm <= 0:
            review.append(ReviewItem(element="wall", ref=sheet_id,
                                     text=f"{item}: size not read (t={w.thickness_mm:.0f}, length={w.length_mm:.0f}, "
                                          f"height={w.height_mm:.0f}) - not taken off"))
            continue
        if w.confidence == "low":
            review.append(ReviewItem(element="wall", text=f"{item}: low-confidence read - check", ref=sheet_id))
        review += [ReviewItem(element="wall", text=f"{item}: {i}", ref=sheet_id) for i in w.issues]
        rows: list[BBSRow] = []
        for bs in w.bar_sets:
            label = bs.callout or f"{bs.dia}"
            if bs.role == "vertical" or bs.direction == "vertical":
                n = bs.count or (spread(w.length_mm, bs.spacing_mm, c) if bs.spacing_mm else None)
                cut = bs.bar_length_mm or (w.height_mm + (w.embed_mm or 0) - c + (bs.leg_mm or 0))
                if not bs.bar_length_mm and not w.embed_mm:
                    review.append(ReviewItem(element="wall", severity="assumption", ref=sheet_id,
                                             text=f"{item}: vertical anchorage into the base not read - verticals taken as wall height"))
            elif bs.role == "horizontal" or bs.direction in ("horizontal", "ring"):
                n = bs.count or (spread(w.height_mm, bs.spacing_mm, c) if bs.spacing_mm else None)
                cut = bs.bar_length_mm or (w.length_mm - 2 * c + (2 * bs.leg_mm if bs.leg_mm else 0))
            else:
                n, cut = bs.count, bs.bar_length_mm
            if not (n and cut):
                review.append(ReviewItem(element="wall", text=f"{item}: '{label}' ({bs.role}) not complete - skipped", ref=sheet_id))
                continue
            rows += straight_rows(f"{bs.role.title()} {label}", n * bs.faces, bs.dia, cut, conv, conv.raft_lap_d,
                                  nos_members=w.count, remark=label)
        members.append(BBSMember(element="wall", item=item, description=f"t={w.thickness_mm:.0f}",
                                 dims=f"{w.length_mm:.0f} x {w.height_mm:.0f} h, {w.count} nos", sheet_id=sheet_id, rows=rows))
    return members, review
