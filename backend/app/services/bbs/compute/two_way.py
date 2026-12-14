"""Two-way slabs on a beam grid, counted from slab tags (SL4-SL6).

How such plans are drawn (Radisson, SG Structures): every panel carries a tag (S5 over 150 = type S5,
150 thick); one panel of each type shows its bars with a pair of callouts, one per direction. Panels
of a type are not drawn again. So:

- SL4: each tag's clear spans come from rays cast from the tag to the nearest support line (beam,
  wall, column edge) in the four directions. A panel outline that holds this tag only and is
  rectangular gives the same spans; a tag whose rays do not close is listed and not taken off.
- SL6: each type's spec pair is read from the bars drawn in its sample panel and stored as (short
  span, long span), so a panel of the type turned the other way gets its main bars along its own
  short span. A type with bars in one direction only uses that spec both ways (flagged); a type with
  no bars is listed and not taken off. Two different specs read for one type are listed.
- SL5: bars by the preset's style. `alternate_cranked`: half the bars straight (clear span plus the
  support width less cover at each end), half cranked (the straight bar plus
  `slab_crank_extension_ratio` x span past each support face plus two 45 deg cranks of 0.42 x the
  crank height), and binders (`slab_binder_dia` @ `slab_binder_spacing_mm`) under the cranked ends
  over the same ratio of each span. `straight`: straight bars only. Panels of one type and size are
  one member, reported with their count (S5 x 62).

Support width at each end is measured from the plan (the gap to the support's far edge), else the
preset's `slab_support_width_mm` is used and the row says so.
"""
from __future__ import annotations

import math
from collections import Counter, defaultdict
from dataclasses import dataclass

from .. import is_code
from ..conventions import Conventions
from ..dxf.index import DxfIndex
from ..dxf.panels import MIN_PANEL_WIDTH, SUPPORT_LAYER, SlabPlan, _pts, _tags
from ..models import BBSMember, BBSRow, ReviewItem
from .common import m
from .slab_panels import count

MAX_SPAN = 15000.0        # a ray longer than this found no support
MAX_SUPPORT = 1000.0      # a support wider than this is not a beam (the next panel's edge)


@dataclass
class TagSpan:
    tag: str
    t: int | None
    x: float
    y: float
    lx: float | None = None                     # clear span along X
    ly: float | None = None
    ends: tuple = (None, None, None, None)      # support widths: left, right, bottom, top
    how: str = ""
    rect: tuple | None = None                   # clear panel x0, y0, x1, y1
    x0: float = 0.0                             # the tag's insertion point
    y0: float = 0.0
    shared: list = None                         # other tags in the same closed span (not counted)


def _support_lines(idx: DxfIndex, box):
    hor, ver = [], []                           # (y, x0, x1) / (x, y0, y1)
    for e in idx.ents_in(*box, max_rel_size=1.01):
        if not SUPPORT_LAYER.search(e.dxf.layer or ""):
            continue
        p = _pts(e)
        if not p:
            continue
        for a, b in zip(p, p[1:]):
            if abs(a[1] - b[1]) < 5 and abs(a[0] - b[0]) > 50:
                hor.append(((a[1] + b[1]) / 2, min(a[0], b[0]), max(a[0], b[0])))
            elif abs(a[0] - b[0]) < 5 and abs(a[1] - b[1]) > 50:
                ver.append(((a[0] + b[0]) / 2, min(a[1], b[1]), max(a[1], b[1])))
    return hor, ver


def _hits(lines, along: float, at: float, sign: int) -> list[float]:
    """Distances to the lines crossed by a ray from `at` in direction `sign`, nearest first."""
    out = sorted((c - at) * sign for c, lo, hi in lines if lo - 1 <= along <= hi + 1 and (c - at) * sign > 1)
    return [d for d in out if d < MAX_SPAN]


def tag_spans(idx: DxfIndex, box, plan: SlabPlan | None) -> list[TagSpan]:
    hor, ver = _support_lines(idx, box)
    out: list[TagSpan] = []
    for tag, th, x0, y0, h in _tags(idx, box, with_height=True):
        if any(o.tag == tag and math.dist((o.x0, o.y0), (x0, y0)) < 600 for o in out):
            continue                             # an attribute definition is also indexed as text: one tag
        best = None
        # rays start from the tag's middle, else its insertion point: either can sit on the support the
        # tag is written beside. The first origin that gives a panel wider than a beam is used.
        for x, y in ((x0 + 0.4 * h * len(tag), y0 + 0.5 * h), (x0, y0), (x0 + 0.8 * h * len(tag), y0 + 0.5 * h)):
            ts = TagSpan(tag, th, x, y)
            ts.x0, ts.y0 = x0, y0
            rays = [_hits(ver, y, x, -1), _hits(ver, y, x, 1), _hits(hor, x, y, -1), _hits(hor, x, y, 1)]
            if all(rays):
                ts.lx, ts.ly = rays[0][0] + rays[1][0], rays[2][0] + rays[3][0]
                ts.rect = (x - rays[0][0], y - rays[2][0], x + rays[1][0], y + rays[3][0])
                ends = []
                for r in rays:                   # the support's far edge: the next line beyond the face
                    w = r[1] - r[0] if len(r) > 1 else None
                    ends.append(w if w and w <= MAX_SUPPORT else None)
                ts.ends = tuple(ends)
                ts.how = "rays to the support lines"
            else:
                # rays found no support: a panel outline around the tag (rectangular)
                p = plan.panel_at((x, y)) if plan else None
                if p is not None:
                    bx0, by0, bx1, by1 = p.poly.bounds
                    if p.poly.area > 0.9 * (bx1 - bx0) * (by1 - by0):
                        ts.lx, ts.ly, ts.how, ts.rect = bx1 - bx0, by1 - by0, "panel outline", (bx0, by0, bx1, by1)
            if best is None or (best.lx is None and ts.lx is not None):
                best = ts
            if ts.lx is not None and min(ts.lx, ts.ly) >= MIN_PANEL_WIDTH:
                best = ts
                break
        out.append(best)
    return out


def _within(ts: TagSpan, pt) -> bool:
    if ts.rect is None:
        return False
    x0, y0, x1, y1 = ts.rect
    return x0 <= pt[0] <= x1 and y0 <= pt[1] <= y1


def _key(ts: TagSpan):
    return tuple(round(v / 50) for v in ts.rect)


def merge_shared(spans: list[TagSpan], plan: SlabPlan) -> tuple[list[TagSpan], list[str]]:
    """Several tags in one closed span are one panel. Its type: the tags' type when they agree; else the
    type of the bars drawn in it when that type has no sample panel of its own; else the commonest tag."""
    by: dict[tuple, list[TagSpan]] = defaultdict(list)
    for ts in spans:
        if ts.rect is not None:
            by[_key(ts)].append(ts)
    drawn = [b.bottom_mid() for b in plan.bars if b.dia and b.dir in ("X", "Y")]
    single_types = {g[0].tag for g in by.values()            # types with a sample panel of their own
                    if len({t.tag for t in g}) == 1 and any(_within(g[0], pt) for pt in drawn)}
    keep, notes = [ts for ts in spans if ts.rect is None], []
    for g in by.values():
        types = Counter(t.tag for t in g)
        if len(g) == 1:
            keep.append(g[0])
            continue
        has_bars = any(_within(g[0], pt) for pt in drawn)
        lacking = [t for t in types if t not in single_types]
        owner = lacking[0] if has_bars and len(lacking) == 1 else types.most_common(1)[0][0]
        main = next(t for t in g if t.tag == owner)
        main.shared = [t for t in g if t is not main]
        keep.append(main)
        x0, y0, x1, y1 = main.rect
        notes.append(f"one closed span ({x1 - x0:.0f} x {y1 - y0:.0f} near {main.x0:.0f}, {main.y0:.0f}) holds tags "
                     + ", ".join(t.tag for t in g) + f": counted once as {owner}"
                     + (" (the type of the bars drawn in it)" if has_bars and len(lacking) == 1 and len(types) > 1 else ""))
    return keep, notes


def type_specs(spans: list[TagSpan], plan: SlabPlan) -> tuple[dict, list[str]]:
    """{type: {"short": (dia, s), "long": (dia, s), "note": str}} from the bars drawn in each type's
    sample panel."""
    seen: dict[str, dict[str, Counter]] = defaultdict(lambda: defaultdict(Counter))
    for b in plan.bars:
        if not b.dia or not b.spacing or b.dir not in ("X", "Y"):
            continue
        pt = b.bottom_mid()
        near = [ts for ts in spans if _within(ts, pt)]
        if not near:
            continue
        ts = min(near, key=lambda q: math.dist((q.x, q.y), pt))
        short = "X" if ts.lx <= ts.ly else "Y"
        seen[ts.tag]["short" if b.dir == short else "long"][(b.dia, b.spacing)] += 1
    specs, notes = {}, []
    for tag, d in seen.items():
        rec = {}
        for side in ("short", "long"):
            if d[side]:
                (best, _), *rest = d[side].most_common()
                rec[side] = best
                if rest:
                    notes.append(f"{tag}: {side}-span bars read as " + ", ".join(f"{a}@{s}" for (a, s), _ in d[side].most_common())
                                 + f"; {best[0]}@{best[1]} used")
        if "short" not in rec or "long" not in rec:
            one = rec.get("short") or rec.get("long")
            rec = {"short": one, "long": one, "note": "bars drawn in one direction only: same spec both ways"}
        specs[tag] = rec
    return specs, notes


def two_way_members(idx: DxfIndex, box, plan: SlabPlan, conv: Conventions, sheet_id: str,
                    cover_note_mm: float | None = None) -> tuple[list[BBSMember], list[ReviewItem]]:
    rv: list[ReviewItem] = []
    spans, shared = merge_shared(tag_spans(idx, box, plan), plan)
    rv += [ReviewItem(element="slab", ref=sheet_id, text=n) for n in shared]
    specs, notes = type_specs(spans, plan)
    rv += [ReviewItem(element="slab", ref=sheet_id, text=n) for n in notes]
    cover = cover_note_mm or conv.slab_cover_mm
    cover_top = conv.slab_cover_top_mm or cover
    cover_src = "drawing" if cover_note_mm else "assumption"
    style = conv.slab_bar_style
    ratio = conv.slab_crank_extension_ratio
    groups: dict[tuple, list[TagSpan]] = defaultdict(list)
    for ts in spans:
        if ts.lx is None:
            rv.append(ReviewItem(element="slab", ref=sheet_id,
                                 text=f"{ts.tag} at ({ts.x0:.0f}, {ts.y0:.0f}): no support found on every side - not taken off"))
            continue
        if ts.tag not in specs:
            continue
        ends = tuple(round(e / 5) * 5 if e else None for e in ts.ends)
        groups[(ts.tag, round(ts.lx / 5) * 5, round(ts.ly / 5) * 5, ts.t, ends)].append(ts)
    for b in plan.bars:                          # bars called out where no tagged panel is: listed, not guessed
        if b.dia and b.dir in ("X", "Y") and not any(_within(ts, b.bottom_mid()) for ts in spans):
            x, y = b.bottom_mid()
            rv.append(ReviewItem(element="slab", ref=sheet_id,
                                 text=f"{b.callout} near ({x:.0f}, {y:.0f}): bars outside every tagged panel - not taken off"))
    for ts in spans:
        if ts.lx is not None and min(ts.lx, ts.ly) < MIN_PANEL_WIDTH:
            rv.append(ReviewItem(element="slab", ref=sheet_id,
                                 text=f"{ts.tag} at ({ts.x0:.0f}, {ts.y0:.0f}): span {min(ts.lx, ts.ly):.0f} is narrower than a "
                                      "panel (a ledge, or the tag sits on a beam): check"))
    for tag in sorted({ts.tag for ts in spans} - set(specs)):
        n = sum(1 for ts in spans if ts.tag == tag)
        rv.append(ReviewItem(element="slab", ref=sheet_id,
                             text=f"{tag} ({n} panel(s)): no bars drawn for this type on the plan - not taken off"))
    for tag, rec in sorted(specs.items()):
        if rec.get("note"):
            rv.append(ReviewItem(element="slab", severity="assumption", ref=sheet_id, text=f"{tag}: {rec['note']}"))

    members = []
    for (tag, lx, ly, t, ends), lst in sorted(groups.items(), key=lambda kv: (kv[0][0], kv[0][1], kv[0][2])):
        rec = specs[tag]
        thick, t_src = (t, "drawing") if t else (conv.slab_thickness_mm, "assumption")
        widths = []
        for e in ends:
            widths.append((e, "drawing") if e else (conv.slab_support_width_mm, "assumption"))
        rows = []
        short_x = lx <= ly
        # IS 456 cl 24.4: a panel more than twice as long as it is wide spans one way; its long-way bars
        # are distribution bars (straight, no cranks or binders)
        one_way = max(lx, ly) > 2 * min(lx, ly)
        for along_x in (True, False):
            L, other = (lx, ly) if along_x else (ly, lx)
            (wa, sa), (wb, sb) = (widths[0], widths[1]) if along_x else (widths[2], widths[3])
            side = "short" if along_x == short_x else "long"
            d, s = rec[side]
            n = count(other, s)
            embed = (wa - conv.beam_cover_mm) + (wb - conv.beam_cover_mm)
            straight = L + embed
            src = "assumption" if "assumption" in (sa, sb, t_src) or rec.get("note") else "drawing"
            name = f"{'X' if along_x else 'Y'} ({side} span) {d}#@{s}"
            basis = (f"span {L:.0f} + into supports {wa:.0f}-{conv.beam_cover_mm:g} and {wb:.0f}-{conv.beam_cover_mm:g}"
                     f"; {n} bars over {other:.0f}")
            if style == "alternate_cranked" and not (one_way and side == "long"):
                h = thick - cover - cover_top - d
                crank = straight + 2 * ratio * L + 2 * is_code.CRANK_FACTOR * h
                rows += _cut(f"{name} straight", math.ceil(n / 2), d, straight, conv, src,
                             basis + "; alternate bars straight", f"{L:.0f}")
                rows += _cut(f"{name} cranked", n // 2, d, crank, conv, src,
                             basis + f"; + {ratio:g} x span past each face + 2 cranks 0.42 x {h:.0f}"
                                     f" (cover {cover:g} / {cover_top:g}, {cover_src})", f"{L:.0f}")
                if conv.slab_binder_dia:
                    bs = conv.slab_binder_spacing_mm
                    nb = 2 * (math.ceil(ratio * L / bs - 1e-6) + 1)
                    rows += _cut(f"binder {conv.slab_binder_dia}#@{bs:g} under {name} cranks", nb, conv.slab_binder_dia,
                                 other + embed_other(widths, along_x, conv), conv, "assumption",
                                 f"preset: binders over {ratio:g} x {L:.0f} at each end, length {other:.0f} + into supports")
            else:
                why = "; one-way panel: distribution bars straight" if one_way and side == "long" else ""
                rows += _cut(name, n, d, straight, conv, src, basis + why, f"{L:.0f}")
        for r in rows:
            r.nos_members = len(lst)
        members.append(BBSMember(element="slab", item=f"{tag} ({lx:.0f} x {ly:.0f}, {thick:g} thick) x {len(lst)}",
                                 description=("one-way" if max(lx, ly) > 2 * min(lx, ly) else "two-way") + " slab panel(s) by slab tag", dims=f"{lx / 1000:.2f} x {ly / 1000:.2f}",
                                 remark=f"{len(lst)} panel(s) tagged {tag}; spans by {lst[0].how}", sheet_id=sheet_id, rows=rows))
    counts = Counter(ts.tag for ts in spans if ts.lx is not None and ts.tag in specs)
    rv.append(ReviewItem(element="slab", severity="assumption", ref=sheet_id,
                         text="Slab panels counted from the slab tags: " + ", ".join(f"{k} x {v}" for k, v in sorted(counts.items()))
                              + f". Bar style {style} (preset {conv.name})."))
    return members, rv


def _cut(desc: str, nbar: float, d: int, cut_mm: float, conv: Conventions, src: str, basis: str, dim: str = "") -> list[BBSRow]:
    """A bar longer than stock is cut into equal pieces with laps (slab_lap_d)."""
    if cut_mm <= conv.stock_length_mm:
        return [BBSRow(desc=desc, dim=dim, nbar=nbar, dia=d, cut_m=m(cut_mm), source=src, basis=basis)]
    pcs = math.ceil(cut_mm / conv.stock_length_mm)
    return [BBSRow(desc=f"{desc} (in {pcs} pcs)", dim=dim, nbar=nbar * pcs, dia=d, cut_m=m(cut_mm / pcs), source=src,
                   basis=basis + f"; {cut_mm:.0f} over stock {conv.stock_length_mm:g}"),
            BBSRow(desc=f"lap {desc}", dim=f"{conv.slab_lap_d:g}d", nbar=nbar * (pcs - 1), dia=d, cut_m=m(conv.slab_lap_d * d),
                   source=src, basis=f"lap {conv.slab_lap_d:g}d")]


def embed_other(widths, along_x: bool, conv: Conventions) -> float:
    """Binders run across the other span: into its two supports."""
    (wa, _), (wb, _) = (widths[2], widths[3]) if along_x else (widths[0], widths[1])
    return (wa - conv.beam_cover_mm) + (wb - conv.beam_cover_mm)
