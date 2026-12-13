"""BeamLineExtract -> BBS rows."""
from __future__ import annotations

import math
import re

from .. import is_code
from ..conventions import Conventions
from ..dxf.notation import DIAS
from ..models import BBSMember, BBSRow, BeamLineExtract, ReviewItem, StirrupLegendEntry
from .common import count_at_spacing, link, m, ring, straight_rows


def _norm(mk: str) -> str:
    return re.sub(r"[\s\-]", "", mk.upper())


def _span_at(line: BeamLineExtract, x: float):
    best = None
    for sp in line.spans:
        dist = 0 if sp.x_start <= x <= sp.x_end else min(abs(x - sp.x_start), abs(x - sp.x_end))
        if best is None or dist < best[0]:
            best = (dist, sp)
    return best[1] if best else None


def _leg(conv: Conventions, depth: float, d: int) -> float:
    if conv.beam_end_leg == "full_depth":
        return depth - 2 * conv.beam_cover_mm
    if conv.beam_end_leg == "12d":
        return 12 * d
    if conv.beam_end_leg == "half_depth_plus":
        return depth / 2 + conv.beam_end_leg_extra_mm
    return depth / 2


def beam_members(lines: list[BeamLineExtract], legend: list[StirrupLegendEntry], counts: dict[str, int],
                 conv: Conventions, hscale: float = 1.0, sheet_id: str = "",
                 rule=None) -> tuple[list[BBSMember], list[ReviewItem]]:
    """`rule`: the drawing's typical stirrup rule (dxf.rules.StirrupRule) for stirrups given without spacing."""
    leg = {_norm(e.code): e for e in legend}
    members, review = [], []
    for line in sorted(lines, key=lambda l: (-round(l.label_y / 1000), l.label_x)):
        marks = [_norm(x) for x in line.marks] or [_norm(sp.mark) for sp in line.spans if sp.mark]
        item = "-".join(marks) or "UNMARKED"
        if line.deleted:
            review.append(ReviewItem(element="beam", severity="info", text=f"{item}: marked deleted on the drawing - not included", ref=sheet_id))
            continue
        cnts = {mk: counts.get(mk) for mk in marks}
        known = [v for v in cnts.values() if v]
        nos = min(known) if known else 1
        if not known:
            review.append(ReviewItem(element="beam", text=f"{item}: not found on the framing plan - 1 no. assumed", ref=sheet_id))
        elif len(set(known)) > 1:
            review.append(ReviewItem(element="beam", text=f"{item}: plan counts differ {cnts}; {nos} used for the whole line", ref=sheet_id))
        if line.confidence == "low":
            review.append(ReviewItem(element="beam", text=f"{item}: low-confidence read of the drawing - check every row", ref=sheet_id))
        for iss in line.issues:
            review.append(ReviewItem(element="beam", text=f"{item}: {iss}", ref=sheet_id))
        mem = BBSMember(element="beam", item=item, sheet_id=sheet_id,
                        description=", ".join(dict.fromkeys(f"{s.width_mm}x{s.depth_mm}" for s in line.spans)),
                        dims=f"L={(max(s.x_end for s in line.spans) - min(s.x_start for s in line.spans)) * hscale / 1000:.2f} m" if line.spans else "",
                        remark="Plan nos: " + ", ".join(f"{k}={v if v else '?'}" for k, v in cnts.items()))
        rows: list[BBSRow] = []
        # ---------------- longitudinal bars
        order = {"top": 0, "bottom": 1, "side": 2}
        for b in sorted(line.bars, key=lambda b: (order[b.position], b.x_start)):
            if b.position == "side" and conv.beam_side_face_bars == "report_only":
                review.append(ReviewItem(element="beam", severity="info", ref=sheet_id,
                                         text=f"{item}: side-face bars '{b.callout}' left out (preset {conv.name} reports them only)"))
                continue
            if b.dia not in DIAS:                  # NT3: whichever reader read it, never a made-up bar size
                review.append(ReviewItem(element="beam", ref=sheet_id,
                                         text=f"{item}: bar '{b.callout}' reads {b.dia} mm, not a bar diameter - not taken off; check the drawing"))
                continue
            L = abs(b.x_end - b.x_start) * hscale
            if L <= 0 or b.count <= 0:
                review.append(ReviewItem(element="beam", text=f"{item}: bar '{b.callout}' has no length - skipped", ref=sheet_id))
                continue
            sp_l, sp_r = _span_at(line, b.x_start), _span_at(line, b.x_end)
            legs, bends = 0.0, 0
            for end, given, sp in (("l", b.left_leg_mm, sp_l), ("r", b.right_leg_mm, sp_r)):
                cond = b.left_end if end == "l" else b.right_end
                if cond == "bent":
                    legs += given if given else _leg(conv, sp.depth_mm if sp else 600, b.dia)
                    bends += 1
            cut = L + legs - bends * conv.bend_d("beam") * b.dia
            covered = [s for s in line.spans if min(b.x_end, s.x_end) - max(b.x_start, s.x_start) > 0.9 * (s.x_end - s.x_start)]
            kind = "Main Bar" if covered else "Extra"
            where = [s.mark for s in line.spans if min(b.x_end, s.x_end) > max(b.x_start, s.x_start)]
            desc = f"{b.position.title()} {kind}  {b.count}-{b.dia}#"
            rows += straight_rows(desc, b.count, b.dia, cut, conv, conv.beam_lap_d, nos, remark="-".join(dict.fromkeys(where)) or "support")
        # ---------------- spacer bars between layers
        if conv.beam_spacer_bars and line.spans:
            for pos in ("top", "bottom"):
                xs = sorted({b.x_start for b in line.bars if b.position == pos} | {b.x_end for b in line.bars if b.position == pos})
                worst = 0
                for xa, xb in zip(xs, xs[1:]):
                    xm = (xa + xb) / 2
                    n = sum(b.count for b in line.bars if b.position == pos and b.x_start <= xm <= b.x_end)
                    dmax = max([b.dia for b in line.bars if b.position == pos and b.x_start <= xm <= b.x_end] or [20])
                    sp = _span_at(line, xm)
                    width = (sp.width_mm if sp else 300) - 2 * conv.beam_cover_mm - 20
                    per_layer = max(2, int((width + 25) // (dmax + 25)))
                    worst = max(worst, math.ceil(n / per_layer) - 1)
                if worst > 0:
                    length = (max(s.x_end for s in line.spans) - min(s.x_start for s in line.spans)) * hscale
                    nsp = math.ceil(length / conv.beam_spacer_every_mm) * worst
                    wmax = max(s.width_mm for s in line.spans) - 2 * conv.beam_cover_mm
                    rows.append(BBSRow(desc=f"Spacer bar ({pos}, {worst} layer gap{'s' if worst > 1 else ''})", nos_members=nos,
                                       nbar=nsp, dia=conv.beam_spacer_dia, cut_m=m(wmax), remark="estimated"))
        # ---------------- stirrups
        for sp in line.spans:
            clear = (sp.x_end - sp.x_start) * hscale
            zones = []
            src, basis = "drawing", ""
            raw = []
            for z in sp.stirrup_zones:
                e = leg.get(_norm(z.code)) if z.code else None
                raw.append((z.code, z.length_mm, z.dia or (e.dia if e else None), z.legs or (e.legs if e else None),
                            z.spacing_mm or (e.spacing_mm if e else None)))
            # "[4-L] 10# As per Sch." with no schedule on the drawing: the drawing's typical stirrup
            # rule, else IS 13920 (precedence drawing > IS > assumption)
            if raw and all(s_ is None and d_ and l_ for _, _, d_, l_, s_ in raw):
                _, _, d0, l0, _ = raw[0]
                if rule is None and conv.beam_ring_spacing_fallback == "preset":
                    zl, s_end, s_mid = conv.beam_ring_fallback_end_zone_xD * sp.depth_mm, \
                        conv.beam_ring_fallback_end_spacing_mm, conv.beam_ring_fallback_mid_spacing_mm
                    basis = (f"preset {conv.name}: {s_end:.0f} c/c over {conv.beam_ring_fallback_end_zone_xD:g}D "
                             f"from each support, {s_mid:.0f} c/c between (no spacing on the drawing)")
                    src = "assumption"
                elif rule is not None:
                    zl, s_end, s_mid, basis = rule.end_zone_d * sp.depth_mm, rule.end_spacing, rule.mid_spacing, rule.basis
                else:
                    min_d = min((b.dia for b in line.bars), default=12)
                    zl, s_end, s_mid, basis = is_code.beam_stirrup_rule(sp.depth_mm, min_d, conv.beam_cover_mm)
                    src = "IS"
                zl = min(zl, clear / 2)
                raw = [(None, zl, d0, l0, s_end), (None, None, d0, l0, s_mid), (None, zl, d0, l0, s_end)] if clear > 2 * zl \
                    else [(None, None, d0, l0, s_end)]
            if any(d_ and s_ and not l_ and not c_ for c_, _, d_, l_, s_ in raw):
                # a stirrup written without legs ('#8@200C/C') and no legend code: 2 legs, flagged
                raw = [(c_, zl_, d_, l_ or (2 if (d_ and s_ and not c_) else None), s_) for c_, zl_, d_, l_, s_ in raw]
                review.append(ReviewItem(element="beam", severity="assumption", ref=sheet_id,
                                         text=f"{sp.mark}: stirrup legs not written - 2 legs taken"))
            for z_code, z_len, d, legs_n, s in raw:
                if not (d and legs_n and s):
                    review.append(ReviewItem(element="beam", text=f"{sp.mark}: stirrup zone '{z_code}' not in legend - skipped", ref=sheet_id))
                    continue
                zones.append([z_code or f"{d}({legs_n}L)@{s}", d, legs_n, s, z_len])
            if not zones:
                review.append(ReviewItem(element="beam", text=f"{sp.mark}: no stirrups read", ref=sheet_id))
                continue
            known = sum(z[4] for z in zones if z[4])
            free = [z for z in zones if not z[4]]
            for z in free:
                z[4] = max(clear - known, 0) / len(free)
            if not free and abs(known - clear) > max(150, 0.05 * clear):
                review.append(ReviewItem(element="beam", severity="check",
                                         text=f"{sp.mark}: stirrup zones add up to {known:.0f} mm but clear span reads {clear:.0f} mm", ref=sheet_id))
            a, h = sp.width_mm - 2 * conv.beam_cover_mm, sp.depth_mm - 2 * conv.beam_cover_mm
            for k, (code, d, legs_n, s, length) in enumerate(zones):
                n = count_at_spacing(length, s, conv.beam_ring_plus_one_per_zone) + (1 if k == 0 else 0)
                tag = f"#{d} ({legs_n}L) @{s} c/c"
                cut, f = ring(a, h, d, conv.beam_ring_hook_d, conv.beam_ring_bends, conv.bend_d("beam"))
                rows.append(BBSRow(desc=f"Ring {code} {tag}", dim=f"{a:.0f}x{h:.0f}", nos_members=nos, nbar=n, dia=d,
                                   cut_m=m(cut), cut_formula=f, remark=sp.mark, source=src, basis=basis))
                inner = legs_n // 2 - 1
                if inner > 0:
                    if conv.beam_inner_ring_rule == "fixed" and legs_n in conv.beam_inner_ring_widths_mm:
                        wi = conv.beam_inner_ring_widths_mm[legs_n]
                    elif conv.beam_inner_ring_rule == "spanning_bays":
                        wi = a * (legs_n // 2 - 1) / (legs_n - 1) + conv.beam_inner_ring_extra_mm
                    else:
                        wi = a / (legs_n - 1) + conv.beam_inner_ring_extra_mm
                    cut, f = ring(wi, h, d, conv.beam_ring_hook_d, conv.beam_ring_bends, conv.bend_d("beam"))
                    rows.append(BBSRow(desc=f"Inner ring {code} {tag}", dim=f"{wi:.0f}x{h:.0f}", nos_members=nos, nos=inner, nbar=n,
                                       dia=d, cut_m=m(cut), cut_formula=f, remark=sp.mark, source=src, basis=basis))
                if legs_n % 2:
                    cut, f = link(h, d, conv.beam_ring_hook_d, 2, conv.bend_d("beam"))
                    rows.append(BBSRow(desc=f"Link {code} {tag}", dim=f"{h:.0f}", nos_members=nos, nbar=n, dia=d,
                                       cut_m=m(cut), cut_formula=f, remark=sp.mark, source=src, basis=basis))
        mem.rows = rows
        members.append(mem)
    return members, review
