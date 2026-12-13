"""Bar sets of any member -> BBS rows, through the shape library."""
from __future__ import annotations

import re
from collections import OrderedDict

from ..conventions import Conventions
from ..models import BBSMember, BBSRow, GenericBarSet, ReviewItem
from .common import m, straight_rows
from .shapes import bar_count, cut_length


def _norm(mk: str) -> str:
    return re.sub(r"[\s\-]", "", mk.upper())


_ELEMENT_WORDS = (("footing", "footing"), ("raft", "raft"), ("pile cap", "footing"), ("wall", "wall"),
                  ("tank", "wall"), ("beam", "beam"), ("column", "column"), ("slab", "slab"), ("stair", "slab"))


def _element(member_type: str) -> str | None:
    t = member_type.lower()
    return next((e for w, e in _ELEMENT_WORDS if w in t), None)


def generic_members(sets: list[GenericBarSet], plan_counts: dict[str, int], conv: Conventions,
                    sheet_id: str = "") -> tuple[list[BBSMember], list[ReviewItem]]:
    review: list[ReviewItem] = []
    groups: "OrderedDict[tuple, list[GenericBarSet]]" = OrderedDict()
    for b in sets:
        groups.setdefault((b.member_type.strip().upper(), b.member_mark.strip().upper(), b.detail_title.strip().upper()), []).append(b)
    members = []
    for (mtype, mark, title), bs in groups.items():
        name = mark or title or mtype
        stated = next((b.members_count for b in bs if b.members_count), None)
        if stated:
            nos, how = stated, "as stated on the drawing"
        elif mark and plan_counts.get(_norm(mark)):
            nos, how = plan_counts[_norm(mark)], "from plan labels"
        else:
            nos, how = 1, "not stated - 1 assumed"
            review.append(ReviewItem(element="other", ref=sheet_id, severity="assumption",
                                     text=f"{name} ({mtype.lower()}): number of members not stated - 1 assumed"))
        rows: list[BBSRow] = []
        for b in bs:
            cut, basis = cut_length(b.shape, b.dia, b.a_mm, b.b_mm, b.c_mm, conv, b.bar_length_mm,
                                     element=_element(mtype))
            n = bar_count(b.count, b.spacing_mm, b.distribution_mm)
            if cut is None or cut <= 0 or not n:
                why = basis if cut is None or cut <= 0 else "no count, or spacing without the length it is spread over"
                review.append(ReviewItem(element="other", ref=sheet_id, text=f"{name}: '{b.callout}' not taken off - {why}"))
                continue
            if b.confidence == "low":
                review.append(ReviewItem(element="other", ref=sheet_id, text=f"{name}: low-confidence read of '{b.callout}' - check"))
            desc = f"{b.shape.replace('_', ' ')} {b.dia}" + (f"@{b.spacing_mm}" if b.spacing_mm else "") + f"  ({b.callout})"
            if b.shape in ("straight", "other", "hook_180", "l_bar", "u_bar", "crank"):
                rows += straight_rows(desc, n * b.faces, b.dia, cut, conv, conv.raft_lap_d, nos_members=nos, remark=basis)
            else:
                rows.append(BBSRow(desc=desc, nos_members=nos, nbar=n * b.faces, dia=b.dia, cut_m=m(cut), remark=basis))
        members.append(BBSMember(element="other", item=name[:40], description=mtype.title()[:40],
                                 dims=title[:30], remark=f"{nos} nos ({how})", sheet_id=sheet_id, rows=rows))
    return members, review
