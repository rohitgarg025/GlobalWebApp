"""Beams of one drawing set, done in code: elevations read by extract/beam_elevations.py, member counts
from the framing plan (dxf/plan_counts.py, with each beam's length from its elevation), rows by
compute/beams.py with the preset. No Claude call."""
from __future__ import annotations

import re

from ..compute.beams import beam_members
from ..conventions import Conventions
from ..dxf.index import DxfIndex
from ..dxf.plan_counts import beam_counts
from ..models import BBSMember, ReviewItem, SheetInfo
from .beam_elevations import read_elevations

_TOC = re.compile(r"TOC\s*([+-]?\s*\d+)", re.I)


def _toc(title: str) -> str:
    m = _TOC.search(title or "")
    return m.group(1).replace(" ", "") if m else ""


def pair_sheets(sheets: list[SheetInfo]) -> list[tuple[SheetInfo, SheetInfo | None]]:
    """Each beam detail sheet with its framing plan: the plan of the same level (TOC in the title), or the
    only plan of the file. A detail sheet with no plan is returned with None (1 no. per mark, flagged)."""
    details = [s for s in sheets if s.kind == "beam_detail" and not s.off_sheet and not s.superseded_by]
    plans = [s for s in sheets if s.kind == "framing_plan" and not s.off_sheet and not s.superseded_by]
    out = []
    for d in details:
        same = [p for p in plans if _toc(p.title) and _toc(p.title) == _toc(d.title)]
        out.append((d, same[0] if same else (plans[0] if len(plans) == 1 and not _toc(plans[0].title) else None)))
    return out


def beam_set(idx: DxfIndex, conv: Conventions, detail: SheetInfo, plan: SheetInfo | None,
             counts_override: dict[str, int] | None = None) -> tuple[list[BBSMember], list[ReviewItem], dict]:
    beams, rep = read_elevations(idx, detail.bbox, conv.layer_roles or None, cover=conv.beam_cover_mm)
    review: list[ReviewItem] = []
    ref = f"{detail.id} {detail.title}".strip()
    review.append(ReviewItem(element="beam", severity="info", ref=ref,
                             text="layers read as: " + "; ".join(f"{k} = {', '.join(v) or '-'}" for k, v in rep["roles"].items())))
    for role in ("bar", "beam_edge"):
        if not rep["roles"].get(role):
            review.append(ReviewItem(element="beam", ref=ref, text=f"no layer matched role '{role}': set layer_roles in the preset"))
    lines, seen = [], {}
    for b in beams:
        if b.line is None:
            review.append(ReviewItem(element="beam", ref=ref, text=f"{b.mark}: not read - {'; '.join(b.notes)}"))
            continue
        if b.mark in seen:
            review.append(ReviewItem(element="beam", ref=ref,
                                     text=f"{b.mark}: a second elevation is drawn under the same mark - listed here, not counted"))
            continue
        seen[b.mark] = b
        lines.append(b.line)
    counts: dict[str, int] = {}
    if plan is not None:
        lengths = {m: b.total_mm for m, b in seen.items()}
        bc = beam_counts(idx, plan.bbox, lengths=lengths, exclude=rep["label_points"])
        counts = {m: v["count"] for m, v in bc.items()}
        for m in seen:
            if m in bc:
                review.append(ReviewItem(element="beam", severity="assumption", ref=f"{plan.id} {plan.title}".strip(),
                                         text=f"{m}: {bc[m]['count']} no. from {bc[m]['labels']} plan label(s) - confirm"))
    counts.update(counts_override or {})
    mems, rv = beam_members(lines, [], counts, conv, sheet_id=ref)
    return mems, review + rv, dict(report={k: v for k, v in rep.items() if k != "label_points"}, counts=counts,
                                    totals={m: b.total_mm for m, b in seen.items()})
