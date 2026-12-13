"""Column / wall entries for one storey -> BBS rows."""
from __future__ import annotations

import math
import re

from ..conventions import Conventions
from ..models import BBSMember, BBSRow, ColumnEntryExtract, ReviewItem, TieLegendEntry
from .common import count_at_spacing, link, m, ring


def _norm(mk: str) -> str:
    """Compare marks as written but blind to spacing, hyphens and zero padding: C-01 = C01 = C1."""
    return re.sub(r"(?<![0-9])0+(?=[0-9])", "", re.sub(r"[\s\-]", "", mk.upper()))


def faces(total: int, b: float, d: float) -> tuple[int, int]:
    """Bars per b-face and per d-face (incl. corners) when the section sketch was not read."""
    if total <= 4 or b + d <= 0:
        return 2, 2
    inter = total - 4
    nb_i = round(inter / 2 * b / (b + d))
    nd_i = inter // 2 - nb_i
    return nb_i + 2, nd_i + 2


def tie_zones(conv: Conventions, d_mm: float) -> dict[str, float]:
    H = conv.floor_height_mm
    joint = conv.beam_depth_at_top_mm
    clear = max(H - joint, 0)
    if conv.column_confining_rule == "is13920":
        l0 = max(d_mm, clear / 6, 450)
    else:
        l0 = conv.column_confining_fixed_mm
    l0 = min(l0, clear / 2)
    return {"clear": clear, "l0": l0, "mid": max(clear - 2 * l0, 0), "joint": joint if conv.column_ties_in_joint else 0}


def column_members(entries: list[tuple[ColumnEntryExtract, str]], legend: dict[str, TieLegendEntry],
                   counts: dict[str, int], conv: Conventions) -> tuple[list[BBSMember], list[ReviewItem]]:
    members, review = [], []
    H = conv.floor_height_mm
    unmarked = [(e, sid) for e, sid in entries if not e.marks]
    for e, sheet_id in unmarked:
        review.append(ReviewItem(element="column", ref=sheet_id,
                                 text=f"A {e.b_mm}x{e.d_mm} {e.shape} entry ({e.band_label or 'no band'}) was read without a mark - not taken off"))
    entries = [(e, sid) for e, sid in entries if e.marks]
    counts = {_norm(k): v for k, v in counts.items()}
    scheduled = {_norm(x) for e, _ in entries for x in e.marks}
    off_sched = sorted(k for k, v in counts.items() if v and k not in scheduled)
    if counts and off_sched:
        review.append(ReviewItem(element="column", text=f"On the layout plan but in no schedule entry (not taken off): {off_sched}"))
    for e, sheet_id in sorted(entries, key=lambda t: (re.sub(r"\d.*", "", t[0].marks[0]), int(re.sub(r"\D", "", t[0].marks[0]) or 0))):
        marks = [_norm(x) for x in e.marks]
        item = "/".join(marks)
        n_by = {mk: counts.get(mk) for mk in marks}
        if all(v is None for v in n_by.values()):
            nos = len(marks)
            review.append(ReviewItem(element="column", text=f"{item}: no layout count - 1 no. per mark assumed", ref=sheet_id))
        else:
            nos = sum(v or 0 for v in n_by.values())
            missing = [k for k, v in n_by.items() if not v]
            if missing:
                review.append(ReviewItem(element="column", text=f"{item}: {missing} not found on the layout plan (counted 0)", ref=sheet_id))
        for iss in e.issues:
            review.append(ReviewItem(element="column", text=f"{item}: {iss}", ref=sheet_id))
        if e.confidence == "low":
            review.append(ReviewItem(element="column", text=f"{item}: low-confidence read - check", ref=sheet_id))
        b, d = sorted((e.b_mm, e.d_mm))
        if b <= 0:
            review.append(ReviewItem(element="column", ref=sheet_id,
                                     text=f"{item}: section size not read ({e.b_mm}x{e.d_mm}) - ties not taken off"))
        mem = BBSMember(element="column", item=item, description=f"{b}x{d}" if e.shape != "circular" else f"Ø{b}",
                        dims=e.band_label, sheet_id=sheet_id,
                        remark=f"tie legend {e.tie_legend_id or e.tie_text or '?'}; nos: " + ", ".join(f"{k}={v if v is not None else '?'}" for k, v in n_by.items()))
        rows: list[BBSRow] = []
        spec = " + ".join(f"{g.count}-{g.dia}#" for g in e.bars)
        for g in e.bars:
            rows.append(BBSRow(desc=f"Main Bar  {spec}", nos_members=nos, nbar=g.count, dia=g.dia, cut_m=m(H)))
            rows.append(BBSRow(desc="Lap", dim=f"{conv.column_lap_d:g}d", nos_members=nos, nbar=g.count, dia=g.dia,
                               cut_m=m(conv.column_lap_d * g.dia)))
        # ---------------- ties
        lg = legend.get(re.sub(r"\s", "", e.tie_legend_id or "")) if e.tie_legend_id else None
        if lg is None:
            mt = re.search(r"(\d{1,2})\s*(?:Ø|#|mm|φ)?\s*@\s*(\d{2,3})", e.tie_text or "")
            if mt:
                dd, ss = int(mt.group(1)), int(mt.group(2))
                lg = TieLegendEntry(legend_id="cell", end_zone_dia=dd, end_zone_spacing_mm=ss, mid_zone_dia=dd,
                                    mid_zone_spacing_mm=ss, inner_dia=None, inner_spacing_mm=None, description=e.tie_text)
        if lg is None:
            review.append(ReviewItem(element="column", text=f"{item}: tie legend '{e.tie_legend_id}' not found - ties not included", ref=sheet_id))
        elif b > 0:
            z = tie_zones(conv, d)
            n_end = 2 * count_at_spacing(z["l0"], lg.end_zone_spacing_mm) + count_at_spacing(z["joint"], lg.end_zone_spacing_mm)
            n_mid = count_at_spacing(z["mid"], lg.mid_zone_spacing_mm) + 1
            c = conv.column_cover_mm
            total = sum(g.count for g in e.bars)
            if e.shape == "circular":
                for zone, n, dia in (("A", n_end, lg.end_zone_dia), ("B", n_mid, lg.mid_zone_dia)):
                    circ = math.pi * (b - 2 * c)
                    cut, f = link(circ, dia, conv.column_ring_hook_d, 2, conv.bend_d("column"))
                    rows.append(BBSRow(desc=f"Hoop zone {zone} #{dia}", dim=f"Ø{b - 2 * c:.0f}", nos_members=nos, nbar=n, dia=dia,
                                       cut_m=m(cut), cut_formula=f))
            else:
                nb, nd = (e.bars_along_b, e.bars_along_d) if e.bars_along_b and e.bars_along_d else faces(total, b, d)
                if not (e.bars_along_b and e.bars_along_d):
                    review.append(ReviewItem(element="column", severity="assumption",
                                             text=f"{item}: bar layout per face not read; assumed {nb} per {b} face, {nd} per {d} face", ref=sheet_id))
                a, hh = b - 2 * c, d - 2 * c
                alt = conv.column_link_every_alternate_bar
                links_b = math.ceil((nb - 2) / 2) if alt else nb - 2     # restrain bars on the b faces: run across d
                links_d = math.ceil((nd - 2) / 2) if alt else nd - 2     # restrain bars on the d faces: run across b
                if e.shape == "wall":
                    links_b, links_d = 0, math.ceil(max(nd - 2, 0) / 2)
                for zone, n, dia, idia, lab in (("A", n_end, lg.end_zone_dia, lg.inner_dia or lg.end_zone_dia, f"@{lg.end_zone_spacing_mm}"),
                                                ("B", n_mid, lg.mid_zone_dia, lg.inner_dia or lg.mid_zone_dia, f"@{lg.mid_zone_spacing_mm}")):
                    if n <= 0:
                        continue
                    cut, f = ring(a, hh, dia, conv.column_ring_hook_d, conv.column_ring_bends, conv.bend_d("column"))
                    rows.append(BBSRow(desc=f"Ring zone {zone}  #{dia}{lab} c/c", dim=f"{a:.0f}x{hh:.0f}", nos_members=nos, nbar=n,
                                       dia=dia, cut_m=m(cut), cut_formula=f))
                    if links_d:
                        cut, f = link(a, idia, conv.column_link_hook_d, conv.column_link_bends, conv.bend_d("column"))
                        rows.append(BBSRow(desc=f"Hook (link across {b}) zone {zone}  #{idia}", dim=f"{a:.0f}", nos_members=nos,
                                           nos=links_d, nbar=n, dia=idia, cut_m=m(cut), cut_formula=f))
                    if links_b:
                        cut, f = link(hh, idia, conv.column_link_hook_d, conv.column_link_bends, conv.bend_d("column"))
                        rows.append(BBSRow(desc=f"Hook (link across {d}) zone {zone}  #{idia}", dim=f"{hh:.0f}", nos_members=nos,
                                           nos=links_b, nbar=n, dia=idia, cut_m=m(cut), cut_formula=f))
        mem.rows = rows
        members.append(mem)
    return members, review
