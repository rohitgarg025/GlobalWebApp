"""Beams of one drawing set, done in code: elevations read by extract/beam_elevations.py, member counts
from the framing plan (dxf/plan_counts.py, with each beam's length from its elevation), rows by
compute/beams.py with the preset. No Claude call."""
from __future__ import annotations

from collections import Counter

from ..compute.beams import beam_members
from ..conventions import Conventions
from ..dxf.index import DxfIndex
from ..dxf.levels import same_level
from ..dxf.plan_counts import beam_counts
from ..models import BBSMember, ReviewItem, SheetInfo
from .beam_elevations import read_elevations

def pair_sheets(sheets: list[SheetInfo]) -> list[tuple[SheetInfo, SheetInfo | None]]:
    """Each beam detail sheet with its framing plan: the plan of the same level (TOC, else the floor named in
    the title, IN5 - a 'ground floor roof' detail sheet goes with the 'first floor framing' plan), or the only
    plan of the file when the titles name no level. A detail sheet with no plan is returned with None."""
    details = [s for s in sheets if s.kind == "beam_detail" and not s.off_sheet and not s.superseded_by]
    plans = [s for s in sheets if s.kind == "framing_plan" and not s.off_sheet and not s.superseded_by]
    out = []
    for d in details:
        same = [p for p in plans if same_level(p.title, d.title)]
        unknown = [p for p in plans if same_level(p.title, d.title) is None]
        out.append((d, same[0] if same else (unknown[0] if len(plans) == 1 and unknown else None)))
    return out


def read_sheet(idx: DxfIndex, conv: Conventions, detail: SheetInfo):
    """Elevations of one beam detail sheet, read in code. Returns (lines, review, info); info["usable"] says
    whether the code read is good enough to stand in for the Claude reader: labels found, and at least
    min_share of them read."""
    beams, rep = read_elevations(idx, detail.bbox, conv.layer_roles or None, cover=conv.beam_cover_mm)
    review: list[ReviewItem] = []
    ref = f"{detail.id} {detail.title}".strip()
    review.append(ReviewItem(element="beam", severity="info", ref=ref,
                             text="layers read as: " + "; ".join(f"{k} = {', '.join(v) or '-'}" for k, v in rep["roles"].items())))
    for role in ("bar", "beam_edge"):
        if not rep["roles"].get(role):
            review.append(ReviewItem(element="beam", ref=ref, text=f"no layer matched role '{role}': set layer_roles in the preset"))
    lines, seen, dups = [], {}, []
    for b in beams:
        if b.line is None:
            review.append(ReviewItem(element="beam", ref=ref, text=f"{b.mark}: not read - {'; '.join(b.notes)}"))
            continue
        if b.mark in seen:
            dups.append(b)                       # BM6: weighed in beam_set, listed with both weights
            continue
        seen[b.mark] = b
        lines.append(b.line)
    hs = rep["hscale"]
    odd = [b.mark for b in seen.values() if abs(b.hscale / hs - 1) > 0.02]
    if odd:
        review.append(ReviewItem(element="beam", ref=ref, text=f"{', '.join(odd)}: drawn at another horizontal scale "
                                 f"than the sheet ({hs:.3f}) - lengths of these beams need checking"))
    if abs(hs - 1) > 0.02:
        review.append(ReviewItem(element="beam", severity="assumption", ref=ref,
                                 text=f"Elevations not to scale horizontally: lengths scaled by {hs:.3f} from dimension values"))
    groups = len(beams)
    info = dict(report={k: v for k, v in rep.items() if k != "label_points"}, label_points=rep["label_points"],
                totals={m: b.total_mm for m, b in seen.items()}, hscale=hs, groups=groups, read=len(lines),
                duplicates=[(b.mark, seen[b.mark].line, b.line) for b in dups],
                usable=groups > 0 and len(lines) >= MIN_SHARE * groups)
    return lines, review, info


MIN_SHARE = 0.8      # share of a sheet's beam labels the code reader must read to be used in place of Claude


def beam_set(idx: DxfIndex, conv: Conventions, detail: SheetInfo, plan: SheetInfo | None,
             counts_override: dict[str, int] | None = None) -> tuple[list[BBSMember], list[ReviewItem], dict]:
    lines, review, info = read_sheet(idx, conv, detail)
    ref = f"{detail.id} {detail.title}".strip()
    counts: dict[str, int] = {}
    if plan is not None:
        bc = beam_counts(idx, plan.bbox, lengths=info["totals"], exclude=info["label_points"])
        counts = {m: v["count"] for m, v in bc.items()}
        for m in info["totals"]:
            if m in bc:
                review.append(ReviewItem(element="beam", severity="assumption", ref=f"{plan.id} {plan.title}".strip(),
                                         text=f"{m}: {bc[m]['count']} no. from {bc[m]['labels']} plan label(s)"
                                              + (" (" + ", ".join(f"plan {r + 1}: {n}" for r, n in sorted(bc[m]['by_region'].items()))
                                                 + ")" if bc[m]["regions"] > 1 else "") + " - confirm"))
        # span-by-span labels: the plan labels each span (PB1A, PB1B, ...), the beam is read as PB1
        for ln in lines:
            base = ln.marks[0]
            span_marks = sorted({sp.mark for sp in ln.spans if sp.mark != base})
            if not span_marks or base in counts:
                continue
            got = {m: counts[m] for m in span_marks if counts.get(m)}
            if not got:
                continue
            n = Counter(got.values()).most_common(1)[0][0]
            counts[base] = n
            miss = [m for m in span_marks if m not in got]
            odd = {m: v for m, v in got.items() if v != n}
            review.append(ReviewItem(element="beam", severity="assumption", ref=f"{plan.id} {plan.title}".strip(),
                                     text=f"{base}: {n} no. from the plan labels of its spans ({', '.join(span_marks)})"
                                          + (f"; spans counted differently: {odd}" if odd else "")
                                          + (f"; spans not on the plan: {miss}" if miss else "") + " - confirm"))
    counts.update(counts_override or {})
    mems, rv = beam_members(lines, [], counts, conv, info["hscale"], sheet_id=ref)
    for mark, used, other in info["duplicates"]:
        one = {k: 1 for ln in (used, other) for k in ln.marks}
        kg = [sum(r.kg(conv) for mm in beam_members([ln], [], one, conv, info["hscale"], sheet_id=ref)[0]
                  for r in mm.rows) for ln in (used, other)]
        review.append(ReviewItem(element="beam", ref=ref,
                                 text=f"{mark}: two different elevations are drawn under this mark: {kg[0]:.1f} kg "
                                      f"(used) and {kg[1]:.1f} kg per member ({kg[1] - kg[0]:+.1f} kg) - confirm which is current"))
    return mems, review + rv, dict(info, counts=counts)
