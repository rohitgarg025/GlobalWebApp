"""The foundation part of a BBS run: raft (through mesh, lift pits, extras), pedestals / coded
zones, footings and pit / STP walls. Geometry and legend tables are read by code; what only a
reader can get (extra bars drawn as callouts, footing schedules, wall sections, notes) by Claude."""
from __future__ import annotations

import json
import re
from pathlib import Path

from shapely.geometry import Point

from .compute.footings import footing_members, missing_footings
from .compute.pedestals import pedestal_members
from .compute.raft import extra_members, raft_members
from .conventions import Conventions
from .dxf import outline as O
from .dxf.plan_counts import footing_counts
from .compute.generic import generic_members
from .dxf.details import bar_callouts
from .extract.foundations import extract_footings, extract_raft_extras, read_foundation_notes
from .extract.generic import extract_generic
from .models import BBSResult, ReviewItem

PEDESTAL_HATCH = re.compile(r"PEDESTAL|PEDESTEL|PADESTAL|DROP")


def run_foundations(sel, ix, llm, opt, conv: Conventions, res: BBSResult, out_dir: Path, progress,
                    anchors: dict | None = None) -> None:
    anchors = {} if anchors is None else anchors
    els = set(opt.elements)
    mesh_sheets = sel.get("raft_mesh", [])
    be_sheets = sel.get("raft_bottom_extra", [])
    te_sheets = sel.get("raft_top_extra", [])
    sec_sheets = sel.get("raft_section", [])
    raft_like = mesh_sheets + be_sheets + te_sheets
    rv = res.review

    # ---------------- notes: raft depth, cover, laps, pedestal detail, mesh legend fallback
    notes = None
    if raft_like or sec_sheets:
        progress("foundations: notes", 0.80)
        for s in (mesh_sheets + sec_sheets)[:2]:
            n = read_foundation_notes(ix(s), s, llm)
            if notes is None:
                notes = n
            else:
                for k in ("raft_depth_mm", "cover_mm", "lap_d", "pedestal_drop_mm", "pedestal_main_dia", "pedestal_main_spacing_mm"):
                    if getattr(notes, k) is None and getattr(n, k) is not None:
                        setattr(notes, k, getattr(n, k))
                notes.mesh += [r for r in n.mesh if r not in notes.mesh]
                notes.other_relevant_notes += n.other_relevant_notes
    if notes:
        upd = {}
        if notes.cover_mm and "foundation_cover_mm" not in opt.conventions:
            upd["foundation_cover_mm"] = float(notes.cover_mm)
        if notes.lap_d and "raft_lap_d" not in opt.conventions:
            upd["raft_lap_d"] = float(notes.lap_d)
        if upd:
            conv = conv.model_copy(update=upd)
        for t in notes.other_relevant_notes:
            rv.append(ReviewItem(element="raft", severity="info", text=f"Drawing note: {t}"))
    depth = (conv.raft_depth_mm or (notes.raft_depth_mm if notes else None)) or None

    # ---------------- raft geometry (from the through-mesh plan)
    geo, ms = None, (mesh_sheets[0] if mesh_sheets else None)
    if ms:
        geo = O.raft_outline(ix(ms), ms.bbox, conv.raft_min_area_m2)
        rv += [ReviewItem(element="raft", severity="assumption", text=t, ref=ms.id) for t in geo.notes]

    face_sheets = sel.get("raft_face", [])
    if "raft" in els and face_sheets:     # RF6: one sheet per face and direction, read by code
        from .extract.raft_faces import face_rafts
        by_file: dict[int, list] = {}
        for s in face_sheets:           # sheets of one file share one index
            by_file.setdefault(id(ix(s)), []).append(s)
        for ss in by_file.values():
            progress(f"raft faces: {', '.join(s.id for s in ss)}", 0.82)
            others = [x for k_, xs in sel.items() for x in xs if x not in ss and k_ != "raft_face"]
            mems, r, info = face_rafts(ix(ss[0]), ss, conv, depth, depth_sources=[(ix(x), x) for x in others])
            res.members += mems
            rv += r
            for sid, inf in info.items():
                rv.append(ReviewItem(element="raft", severity="info", ref=sid,
                                     text=f"{inf['face']} {inf['dir'].upper()} sheet read by code: {inf.get('zones', 0)} extra zones from "
                                          f"{inf.get('dims', 0)} distribution dimensions and {inf.get('callouts', 0)} callouts "
                                          f"({inf.get('callouts_unused', 0)} callouts unused); rafts {inf['rafts']} m2"))
    if "raft" in els and not face_sheets:
        if not ms:
            rv.append(ReviewItem(element="raft", severity="info", text="No raft plan found - raft not taken off"))
        else:
            progress(f"raft: {ms.id} {ms.title}", 0.82)
            mesh = O.mesh_legend(ix(ms), ms.bbox)
            if not mesh and notes:
                mesh = {(r.part, r.direction): (r.dia, r.spacing_mm, r.layers) for r in notes.mesh}
                if mesh:
                    rv.append(ReviewItem(element="raft", severity="assumption", ref=ms.id,
                                         text="Mesh legend read from the notes: " + ", ".join(f"{k[0]} {k[1]}: {v[0]}@{v[1]} {v[2]}" for k, v in mesh.items())))
            outlines = geo.outlines or [geo.outline]
            for k, outline in enumerate(outlines):      # RF1: a plan can carry several rafts
                pits = [p for p in geo.pits if outline is not None and outline.contains(p.centroid)]
                voids = [p for p in geo.voids if outline is not None and outline.contains(p.centroid)]
                mems, r = raft_members(outline, pits, mesh, conv, depth, ms.id, voids=voids)
                if len(outlines) > 1:
                    for m_ in mems:
                        m_.item = f"Raft {k + 1} of {len(outlines)}: {m_.item}"
                res.members += mems
                rv += r
        for s in te_sheets + be_sheets:
            progress(f"raft extras: {s.id} {s.title}", 0.85)
            skip = []
            if s.kind == "raft_bottom_extra":
                skip = sorted(O.code_table(ix(s), s.bbox))
            bars, issues = extract_raft_extras(ix(s), s, llm, skip)
            label = "Bottom extra" if s.kind == "raft_bottom_extra" else "Top extra"
            # typical details (pedestal sections etc.) are drawn beside the plan: their bars are not plan zones
            if geo and geo.outline is not None and ms is not None and ms.id.split("-")[0] == s.id.split("-")[0]:
                off = O.shift_between(ix(s), ms.bbox, s.bbox)
                if off:
                    raft_here = O.moved(geo.outline, off).buffer(1000)
                    outside = [b for b in bars if not raft_here.contains(Point(b.anchor_x, b.anchor_y))]
                    if outside:
                        bars = [b for b in bars if b not in outside]
                        rv.append(ReviewItem(element="raft", severity="info", ref=s.id,
                                             text=f"{label}: {len(outside)} bar set(s) read outside the raft plan (typical details) left out: "
                                                  + "; ".join(sorted({f'{b.dia}@{b.spacing_mm} {b.label}'[:60] for b in outside}))[:400]))
            anchors.setdefault(s.id, []).extend((b.anchor_x, b.anchor_y) for b in bars)
            mems, r = extra_members(bars, label, conv, s.id)
            res.members += mems
            rv += r + [ReviewItem(element="raft", text=i, ref=s.id) for i in issues]
            (out_dir / f"{s.id}_raft_extra.json").write_text(json.dumps([b.model_dump() for b in bars], indent=1))

    # ---------------- pedestals: coded zones (geometry) + pedestal hatches
    if "pedestals" in els and be_sheets:
        progress("pedestals", 0.88)
        s = be_sheets[0]
        codes = O.code_table(ix(s), s.bbox)
        if not codes:
            rv.append(ReviewItem(element="pedestal", text="No CODE table found on the bottom extra plan - coded zones not taken off", ref=s.id))
        else:
            outline = None
            if geo and geo.outline is not None and ms is not None and ms.id.split("-")[0] == s.id.split("-")[0]:
                off = O.shift_between(ix(s), ms.bbox, s.bbox)
                outline = O.moved(geo.outline, off) if off else None
            zones, znotes = O.coded_zones(ix(s), s.bbox, codes, outline)
            rv += [ReviewItem(element="pedestal", text=t, ref=s.id) for t in znotes]
            hatches = []
            for o in raft_like:
                if o.id.split("-")[0] != s.id.split("-")[0]:
                    continue
                leg = O.hatch_legend(ix(o), o.bbox)
                hp = [p for p in O.hatches_labelled(ix(o), o.bbox, leg, PEDESTAL_HATCH) if p.area < 60e6]
                off = (0.0, 0.0) if o is s else O.shift_between(ix(s), o.bbox, s.bbox)
                if hp and off:
                    hatches += [O.moved(p, off) for p in hp]
            anchors.setdefault(s.id, []).extend(O.code_table_points(ix(s), s.bbox) + [(z.poly.centroid.x, z.poly.centroid.y) for z in zones])
            is_drop = [any(p.intersection(z.poly).area > 0.5 * z.poly.area for p in hatches) for z in zones]
            main = (notes.pedestal_main_dia, notes.pedestal_main_spacing_mm) if notes and notes.pedestal_main_dia and notes.pedestal_main_spacing_mm else None
            mems, r = pedestal_members(zones, codes, is_drop, conv, notes.pedestal_drop_mm if notes else None, main, s.id)
            res.members += mems
            rv += r
            rv.append(ReviewItem(element="pedestal", severity="assumption", ref=s.id,
                                 text=f"{len(zones)} coded zones read from the plan ({sum(is_drop)} hatched as pedestals); "
                                      "codes: " + "; ".join(f"{k}={'+'.join(f'{d}@{sp}' for d, sp in v)}" for k, v in sorted(codes.items()))))

    # ---------------- footings
    if "footings" in els:
        plan = (sel.get("foundation_layout") or mesh_sheets or [None])[0]
        counts = footing_counts(ix(plan), plan.bbox) if plan else {}
        counts.update({k.upper().replace("-", ""): v for k, v in getattr(opt, "footing_counts", {}).items()})
        fs = sel.get("footing_detail", []) + [x for x in face_sheets if re.search(r"FOOTING\s*(SCHEDULE|DETAIL)", x.title or "", re.I)]
        entries = []
        # RF11: footings drawn as small rafts (outline + main mesh note + extra plan) are read in code
        from .extract.mesh_footings import mesh_footing_members, mesh_footings
        mesh_read, mesh_ids = set(), set()
        for x in fs:
            found = mesh_footings(ix(x), x.bbox)
            if found:
                mems, r = mesh_footing_members(found, conv, x.id)
                res.members += mems
                rv += r
                mesh_read |= {re.sub(r"[\s\-]", "", f["mark"].upper()) for f in found}
                mesh_ids.add(x.id)
                (out_dir / f"{x.id}_mesh_footings.json").write_text(json.dumps(
                    [dict(mark=f["mark"], area_m2=f["outline"].area / 1e6, mesh=f["mesh"], depth=f["depth"],
                          zones=[[z.area / 1e6, D] for z, D in f["zones"]], extras=[e.model_dump() for e in f["extras"]])
                     for f in found], indent=1))
        fs = [x for x in fs if x.id not in mesh_ids]
        if fs:
            progress(f"footings: {len(fs)} sheet(s)", 0.9)
            for fid in sorted({x.id.split("-")[0] for x in fs}):
                e, issues = extract_footings(ix([x for x in fs if x.id.startswith(fid)][0]), [x for x in fs if x.id.startswith(fid)], llm)
                entries += e
                rv += [ReviewItem(element="footing", text=i) for i in issues]
        mems, r = footing_members(entries, counts, conv)
        res.members += mems
        rv += r
        read = {re.sub(r"[\s\-]", "", m_.upper()) for e, _ in entries for m_ in e.marks} | mesh_read
        rv += missing_footings(counts, read, plan.id if plan else "")
        if counts:
            rv.append(ReviewItem(element="footing", severity="assumption", ref=plan.id if plan else "",
                                 text="Footing counts from plan labels: " + ", ".join(f"{k}={v}" for k, v in sorted(counts.items()))))

    # ---------------- any other member (pits, walls, stairs, tanks, lintels, dowels...)
    if els & {"others", "walls"}:
        gs = [x for k in ("raft_section", "wall_detail", "pedestal_detail", "other") for x in sel.get(k, [])]
        gs = [x for x in gs if bar_callouts(ix(x), x)]          # only sheets that show bars
        plan_counts = _plan_label_counts(sel, ix)
        for k, s in enumerate(gs):
            progress(f"other members: {s.id} {s.title}", 0.9 + 0.04 * k / max(len(gs), 1))
            sets, notes = extract_generic(ix(s), s, llm)
            anchors.setdefault(s.id, []).extend((b.anchor_x, b.anchor_y) for b in sets)
            mems, r = generic_members(sets, plan_counts, conv, s.id)
            res.members += mems
            rv += r + [ReviewItem(element="other", severity="check", ref=s.id, text=f"Not taken off: {n}") for n in notes]
            (out_dir / f"{s.id}_other.json").write_text(json.dumps([b.model_dump() for b in sets], indent=1))


def _plan_label_counts(sel, ix) -> dict[str, int]:
    """How often each mark-like label appears on the plans (the largest count over plan sheets,
    because raft layers repeat the same labels)."""
    from collections import Counter
    out: dict[str, int] = {}
    for kind in ("framing_plan", "foundation_layout", "column_layout", "raft_mesh"):
        for s in sel.get(kind, []):
            c = Counter(re.sub(r"[\s\-]", "", t.text.upper()) for t in ix(s).texts_in(*s.bbox)
                        if re.fullmatch(r"[A-Z]{1,4}\s*-?\s*\d{1,3}[A-Z]?", t.text.strip(), re.I))
            for k, v in c.items():
                out[k] = max(out.get(k, 0), v)
    return out
