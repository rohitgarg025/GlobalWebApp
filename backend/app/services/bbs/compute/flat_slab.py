"""Flat-slab floor read by code (no Claude): Vijaytech-style floor set of four sheets in paper space -
framing plan (main mesh note, drops), beam details, bottom extra plan, top extra plan.

Checked on Commercial-3 (Jagatpura): 17 floors read in about 20 s each; typical floors come out 4-13 %
under the site BBS (drops, beam rings and projections are where the site takes more)."""
from __future__ import annotations

import collections
import math
import re

from ..conventions import Conventions
from ..dxf.dimbars import associate, bar_counts, clean, collect, parse_spec
from ..dxf.paperspace import floor_sets
from ..models import BBSMember, BBSRow, ReviewItem


def _inbox(p, b, m=0):
    return b[0] - m <= p[0] <= b[2] + m and b[1] - m <= p[1] <= b[3] + m


def _texts(msp, box):
    out = []
    for e in msp:
        if e.dxftype() in ("TEXT", "MTEXT"):
            p = e.dxf.insert
            if _inbox((p.x, p.y), box):
                out.append((p.x, p.y, clean(e.plain_text() if e.dxftype() == "MTEXT" else e.dxf.text)))
    return out


def _pts(e):
    if e.dxftype() == "LWPOLYLINE":
        return [(p[0], p[1]) for p in e.get_points("xy")]
    if e.dxftype() == "LINE":
        return [(e.dxf.start.x, e.dxf.start.y), (e.dxf.end.x, e.dxf.end.y)]
    return []


def _laps(L, d, conv):
    return int(max(0, math.ceil(L / conv.stock_length_mm) - 1)) * conv.slab_lap_d * d


# ------------------------------------------------------------------ bar zones (mesh, extras)
def zone_rows(msp, box, conv: Conventions, label: str, mesh: bool = False) -> tuple[list[BBSRow], list[str], list]:
    dims, bars, dots = collect(msp, box)
    associate(dims, bars, dots)
    rows, issues = [], []
    for g in dims:
        if not g.bars:
            issues.append(f"{label}: '{g.text}' over {g.width:.0f} - no drawn bar crosses its dimension line")
    for bar, dia, n, gs in bar_counts(dims):
        g = gs[0]
        faces = 2 if re.search(r"TOP\s*&\s*BOT", g.text, re.I) else 1
        L = bar.length + _laps(bar.length, dia, conv)
        why = f"zone {g.width:.0f} / {g.spec.get('spacing', '-')} + 1, shared by {len(g.bars)} drawn bar(s)"
        rows.append(BBSRow(desc=f"{g.text}", dim=f"over {g.width:.0f}", nbar=math.ceil(n) * faces, dia=dia, cut_m=round(L) / 1000,
                           basis=why + (", both faces" if faces == 2 else "") + (f", +{L - bar.length:.0f} laps" if L > bar.length else "")))
        if mesh and g.spec.get("bw"):
            n2 = int(bar.length // g.spec["spacing"]) + 1
            L2 = g.width + _laps(g.width, dia, conv)
            rows.append(BBSRow(desc=f"{g.text} (other direction)", dim=f"over {bar.length:.0f}", nbar=math.ceil(n2 / len(g.bars)) * faces,
                               dia=dia, cut_m=round(L2) / 1000, basis="B/W: other direction counted over the drawn bar's length"))
    return rows, issues, dims


# ------------------------------------------------------------------ drops (column capitals)
def find_drops(msp, box, texts):
    dtext = [(x, y, int(m.group(1))) for x, y, s in texts for m in [re.match(r"^D\s*-\s*(\d{3})$", s)] if m]
    caps = []
    for e in msp:
        if e.dxftype() != "LWPOLYLINE" or not re.search(r"capital|drop", e.dxf.layer or "", re.I):
            continue
        pts = _pts(e)
        if len(pts) < 4:
            continue
        xs = [p[0] for p in pts]; ys = [p[1] for p in pts]
        bb = (min(xs), min(ys), max(xs), max(ys)); w, h = bb[2] - bb[0], bb[3] - bb[1]
        if not _inbox(((bb[0] + bb[2]) / 2, (bb[1] + bb[3]) / 2), box) or not (1000 <= w <= 9000 and 1000 <= h <= 9000):
            continue
        ins = [d for x, y, d in dtext if _inbox((x, y), bb) and d > 250]
        if not ins or any(abs(c["bb"][0] - bb[0]) < 50 and abs(c["bb"][1] - bb[1]) < 50 for c in caps):
            continue
        caps.append(dict(bb=bb, w=w, h=h, D=max(ins)))
    for x, y, d in dtext:                       # drop text with no closed outline round it
        if d < 400 or any(_inbox((x, y), c["bb"]) for c in caps):
            continue
        same = [c for c in caps if c["D"] == d and not c.get("assumed")]
        if same:
            w, h = collections.Counter((c["w"], c["h"]) for c in same).most_common(1)[0][0]
            caps.append(dict(bb=(x - w / 2, y - h / 2, x + w / 2, y + h / 2), w=w, h=h, D=d, assumed=True))
    return caps


def drop_members(caps, conv: Conventions, sheet_id: str) -> list[BBSMember]:
    out = []
    d, s, ext = conv.flat_drop_bottom_dia, conv.flat_drop_bottom_spacing_mm, conv.flat_drop_bottom_ext_mm
    pd, ps = conv.flat_shear_pin_dia, conv.flat_shear_pin_spacing_mm
    by = collections.Counter((round(c["w"] / 25) * 25, round(c["h"] / 25) * 25, c["D"], bool(c.get("assumed"))) for c in caps)
    for (w, h, D, assumed), k in sorted(by.items()):
        leg = D - 2 * conv.beam_cover_mm
        ded = 4 * conv.bend_deduction_d * d
        m = BBSMember(element="slab", item=f"Drop {w:.0f}x{h:.0f} D{D}", dims=f"{w:.0f}x{h:.0f}x{D}", sheet_id=sheet_id,
                      remark="size assumed (no outline)" if assumed else "")
        src = "assumption" if assumed else "drawing"
        m.rows.append(BBSRow(desc=f"Bottom #{d}@{s:.0f} along X", nos_members=k, nbar=int(h // s) + 1, dia=d,
                             cut_m=round(w + 2 * ext + 2 * leg - ded) / 1000, source=src,
                             basis=f"typical shear-pin section: #{d}@{s:.0f} B/W, {ext:.0f} past the drop, legs D-2c"))
        m.rows.append(BBSRow(desc=f"Bottom #{d}@{s:.0f} along Y", nos_members=k, nbar=int(w // s) + 1, dia=d,
                             cut_m=round(h + 2 * ext + 2 * leg - ded) / 1000, source=src, basis="as above"))
        npin = (int(w // ps) + 1) * (int(h // ps) + 1)
        m.rows.append(BBSRow(desc=f"Shear pins #{pd}@{ps:.0f} each way", nos_members=k, nbar=npin, dia=pd,
                             cut_m=round(D - 2 * conv.beam_cover_mm + 12 * pd) / 1000, source=src, basis="pin = D - 2c + 2 x 6d hooks"))
        out.append(m)
    return out


# ------------------------------------------------------------------ beams (elevations, read by code)
LABEL = re.compile(r"^(?:S\.?B|B|SB|LB|RB)\s*-?\s*(\d{1,3}[A-Z]{0,2})\s*[\(\[\{]\s*(\d{2,4})\s*X\s*(?:(\d{2,4})|AS\s*/?\s*SECTION)\s*[\)\]\}]?$", re.I)
CALL = re.compile(r"^\+?\s*(\d{1,2}\s*-\s*\d{1,2}(?:\s*\+\s*\d{1,2}\s*-\s*\d{1,2})*)\s*#\s*(CONT|EXT)", re.I)


def beam_members_code(msp, box, conv: Conventions, sheet_id: str) -> tuple[list[BBSMember], list[str]]:
    T = _texts(msp, box)
    labels = []
    for x, y, s in T:
        m = LABEL.match(s.replace(" ", "").upper())
        if m:
            labels.append(dict(x=x, y=y, mark="B-" + m.group(1), b=int(m.group(2)), D=int(m.group(3) or 600)))
    zones = []
    for e in msp:
        if e.dxftype() != "DIMENSION":
            continue
        p = e.dxf.defpoint
        if not _inbox((p.x, p.y), box):
            continue
        t = clean(e.dxf.get("text", ""))
        sp = parse_spec(t)
        if not sp or "spacing" not in sp or "B/W" in t.upper():
            continue
        a, b2 = (e.dxf.defpoint2.x, e.dxf.defpoint2.y), (e.dxf.defpoint3.x, e.dxf.defpoint3.y)
        if abs(a[1] - b2[1]) > 50:
            continue
        try:
            w = e.get_measurement()
        except Exception:
            continue
        zones.append(dict(x0=min(a[0], b2[0]), x1=max(a[0], b2[0]), y=p.y, w=w, sp=sp, text=t))
    calls = [(x, y, s) for x, y, s in T if CALL.match(s.strip())]
    steel = []
    for e in msp:
        if e.dxftype() in ("LWPOLYLINE", "LINE") and re.search(r"STEEL|EXT", e.dxf.layer or "", re.I) and not re.search(r"TEXT|DIM", e.dxf.layer or "", re.I):
            pts = _pts(e)
            if pts and _inbox(pts[0], box):
                L = sum(math.dist(p, q) for p, q in zip(pts, pts[1:]))
                if L > 400:
                    steel.append((pts, L))
    rows_: list[dict] = []
    for z in sorted(zones, key=lambda r: (-round(r["y"] / 400), r["x0"])):
        for R in rows_:
            if abs(R["y"] - z["y"]) < 400 and z["x0"] <= R["x1"] + 600 and z["x1"] >= R["x0"] - 600:
                R["z"].append(z); R["x0"] = min(R["x0"], z["x0"]); R["x1"] = max(R["x1"], z["x1"]); break
        else:
            rows_.append(dict(y=z["y"], x0=z["x0"], x1=z["x1"], z=[z]))
    out, issues, used = [], [], set()
    c = conv.beam_cover_mm
    for R in rows_:
        labs = [L for L in labels if R["x0"] - 1500 <= L["x"] <= R["x1"] + 1500 and 0 < R["y"] - L["y"] < 2500]
        if not labs:
            continue
        used |= {L["mark"] for L in labs}
        b = collections.Counter(L["b"] for L in labs).most_common(1)[0][0]
        D = collections.Counter(L["D"] for L in labs).most_common(1)[0][0]
        m = BBSMember(element="beam", item=", ".join(sorted({L["mark"] for L in labs})), dims=f"{b}x{D}", sheet_id=sheet_id)
        for z in R["z"]:
            n = int(z["w"] // z["sp"]["spacing"]) + 1
            d = z["sp"]["dia"]; legs = z["sp"].get("legs", 2)
            a1, a2 = b - 2 * c, D - 2 * c
            ring = 2 * (a1 + a2) + 2 * conv.beam_ring_hook_d * d - 3 * conv.bend_deduction_d * d
            m.rows.append(BBSRow(desc=f"Rings {z['text']}", dim=f"zone {z['w']:.0f}", nbar=n, dia=d, cut_m=round(ring) / 1000))
            if legs > 2:
                inner = 2 * (a1 / (legs - 1) + a2) + 2 * conv.beam_ring_hook_d * d - 3 * conv.bend_deduction_d * d
                m.rows.append(BBSRow(desc=f"Inner rings ({legs}L)", dim=f"zone {z['w']:.0f}", nbar=n * ((legs - 2) // 2), dia=d,
                                     cut_m=round(inner) / 1000, source="assumption", basis="inner ring width = (b-2c)/(legs-1)"))
        seen = set()
        ybeam = R["y"] + 300 + D * 1.2
        xs = sorted(L["x"] for L in labs)
        for x, y, s in [(x, y, s) for x, y, s in calls if R["x0"] - 800 <= x <= R["x1"] + 800 and R["y"] - 2500 < y < R["y"] + 2800 + 3 * D]:
            mm = CALL.match(s.strip()); kind = mm.group(2).upper()
            face = "Top" if y > ybeam else "Bottom"
            lab = min(labs, key=lambda L: abs(L["x"] - x))
            spec = [(int(a), int(d)) for a, d in re.findall(r"(\d{1,2})\s*-\s*(\d{1,2})", mm.group(1))]
            if kind == "CONT":
                key = (lab["mark"], face, mm.group(1).replace(" ", ""))
                if key in seen:
                    continue
                seen.add(key)
                i = xs.index(lab["x"])
                s0 = R["x0"] if i == 0 else (xs[i - 1] + xs[i]) / 2
                s1 = R["x1"] if i == len(xs) - 1 else (xs[i] + xs[i + 1]) / 2
                for nb, d in spec:
                    Lb = (s1 - s0) - 2 * c + conv.beam_lap_d * d + _laps(s1 - s0, d, conv)
                    m.rows.append(BBSRow(desc=f"{face} {nb}-{d}# CONT ({lab['mark']})", nbar=nb, dia=d, cut_m=round(Lb) / 1000,
                                         basis="span of the mark + anchorage Ld/2 each end"))
            else:
                best = None
                for pts, Lp in steel:
                    if Lp > 0.8 * (R["x1"] - R["x0"]):
                        continue
                    dd = min(math.dist((x, y), p) for p in pts)
                    if best is None or dd < best[0]:
                        best = (dd, Lp)
                ok = best is not None and best[0] < 3000
                for nb, d in spec:
                    m.rows.append(BBSRow(desc=f"{face} +{nb}-{d}# EXT", nbar=nb, dia=d, cut_m=round(best[1] if ok else 0.3 * (R["x1"] - R["x0"])) / 1000,
                                         source="drawing" if ok else "assumption", basis="drawn bar nearest the callout" if ok else "length assumed 0.3 x beam"))
        out.append(m)
    left = sorted({L["mark"] for L in labels} - used)
    if left:
        issues.append(f"beam labels with no ring dimensions (not taken off): {left}")
    return out, issues


# ------------------------------------------------------------------ one floor
def flat_slab_floor(doc, conv: Conventions, sheet_id: str = "", set_index: int = 0) -> tuple[list[BBSMember], list[ReviewItem], dict]:
    msp = list(doc.modelspace())
    sets = floor_sets(doc, msp)
    if not sets:
        return [], [ReviewItem(element="slab", text=f"{sheet_id}: no viewports found in paper space")], {}
    S = {v["kind"]: v for v in sets[min(set_index, len(sets) - 1)]}
    members, review, info = [], [], dict(sets=len(sets), kinds=sorted(S))
    if "frame" in S:
        box = S["frame"]["box"]
        T = _texts(msp, box)
        tocs = [float(m.group(1)) for x, y, s in T for m in [re.search(r"T\.?O\.?C\.?[_\s.]*\+?\s*(-?\d{3,6})", s)] if m]
        info["toc"] = collections.Counter(tocs).most_common(1)[0][0] if tocs else None
        rows, iss, dims = zone_rows(msp, box, conv, "framing plan", mesh=True)
        members.append(BBSMember(element="slab", item="Main mesh", sheet_id=sheet_id, rows=rows))
        review += [ReviewItem(element="slab", text=i, ref=sheet_id) for i in iss]
        caps = find_drops(msp, box, T)
        members += drop_members(caps, conv, sheet_id)
        na = sum(1 for c in caps if c.get("assumed"))
        if na:
            review.append(ReviewItem(element="slab", severity="assumption", ref=sheet_id,
                                     text=f"{na} drop(s) have no closed outline: size taken as the commonest drop of the same depth"))
        bw = [g for g in dims if g.spec.get("bw") and g.bars]
        if bw and conv.flat_chairs_kg_per_m2:
            g = max(bw, key=lambda g: g.width)
            area = g.width * max(b.length for b in g.bars) / 1e6
            kg = conv.flat_chairs_kg_per_m2 * area
            members.append(BBSMember(element="slab", item="Chairs and spacers", sheet_id=sheet_id, rows=[
                BBSRow(desc=f"Chairs {conv.flat_chairs_kg_per_m2} kg/m2 x {area:.0f} m2", nbar=1, dia=12, cut_m=round(kg / conv.unit_weight(12), 1),
                       source="assumption", basis=f"preset {conv.name}: site practice")]))
    else:
        review.append(ReviewItem(element="slab", text=f"{sheet_id}: no framing plan (main mesh note) found in this set"))
    for k, name in (("bottom", "Bottom extras"), ("top", "Top extras")):
        if k in S:
            rows, iss, _ = zone_rows(msp, S[k]["box"], conv, name.lower())
            members.append(BBSMember(element="slab", item=name, sheet_id=sheet_id, rows=rows))
            review += [ReviewItem(element="slab", text=i, ref=sheet_id) for i in iss]
        else:
            review.append(ReviewItem(element="slab", text=f"{sheet_id}: no {name.lower()} plan found"))
    if "beam" in S:
        bms, iss = beam_members_code(msp, S["beam"]["box"], conv, sheet_id)
        members += bms
        review += [ReviewItem(element="beam", text=i, ref=sheet_id) for i in iss]
    return members, review, info
