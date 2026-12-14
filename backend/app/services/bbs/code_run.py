"""Code-only BBS for drawings whose readers need no Claude (flat-slab floor sets, column schedules).

    python -m app.services.bbs.code_run --preset gbpl_c3_site \
        --floor "EIGHTH FLOOR FRAMING AND DETAIL.dwg" --floor "GF to 2nd.dwg:1" \
        --columns "COLUMN SCHEDUL & RING DETAILS.dwg" --storeys storeys.json --out BBS.xlsx

--floor FILE[:SET]   a file with one or more floor sets (framing / beam / bottom extra / top extra sheets)
--columns FILE       column schedule + ring details
--storeys JSON       [["FIFTH FLOOR", "SIXTH FLOOR", 3500, "5th-6th columns"], ...] storey bands to take off;
                     a null height is read from the floor levels on the drawings (--levels FILE adds a file)
--slabs FILE:PLAN    slab steel on a plan read in code (panels, tags, called-out bars); PLAN is a sheet id
--beams FILE[:DETAIL[:PLAN]]  beam elevations read in code (SG Structures style); DETAIL / PLAN are sheet ids
                     (sheet_report lists them). Without them every beam detail sheet is paired with the
                     framing plan of its level

DWG files are converted first (dxf/convert.py). Writes the usual BBS workbook plus a JSON dump."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from ezdxf import recover

from .compute.flat_slab import flat_slab_floor
from .conventions import get_conventions
from .dxf.convert import ensure_dxf
from .excel import write_xlsx
from .extract.column_schedule import column_members, core_details, read_schedule, ring_sets
from .models import BBSResult, ReviewItem


def _storey_heights(storeys: list, files: list[str], work: Path, res: BBSResult) -> list:
    """CL5: a storey given without a height ([from, to, null, label]) takes it from the floor levels written
    on the drawings; one with no level found is left out and listed, never given a constant."""
    if all(s[2] for s in storeys):
        return storeys
    from .dxf.index import load_dxf
    from .dxf.levels import floor_levels, storey_height
    texts = []
    for f in dict.fromkeys(files):
        texts += load_dxf(str(ensure_dxf(f, work))).texts
    lv, notes = floor_levels(texts)
    res.review += [ReviewItem(element="column", ref="levels", text=n) for n in notes]
    out = []
    for frm, to, H, label in storeys:
        if not H:
            H, how = storey_height(lv, frm, to)
            if H is None or H <= 0:
                res.review.append(ReviewItem(element="column", ref=label,
                                             text=f"{label}: storey height not found ({how}); give the level or the height - not taken off"))
                continue
            res.review.append(ReviewItem(element="column", severity="info", ref=label, text=f"{label}: storey height {H:.0f} mm from {how}"))
        out.append((frm, to, H, label))
    return out


def run(floors: list[str], columns: str | None, storeys: list, preset: str, out: str, project: str = "",
        beams: list[str] | None = None, slabs: list[str] | None = None, rafts: list[str] | None = None,
        overrides: dict | None = None, raft_layouts: list[str] | None = None, levels: list[str] | None = None,
        footings: list[str] | None = None) -> BBSResult:
    conv = get_conventions(preset)
    if overrides:
        conv = conv.model_copy(update=overrides)
    res = BBSResult(project=project, conventions=conv.name)
    work = Path(out).parent
    for spec in floors:
        path, _, si = spec.partition(":")
        dxf = ensure_dxf(path, work)
        doc, _ = recover.readfile(dxf)
        tag = Path(path).stem[:40] + (f" set {si}" if si else "")
        mems, rv, info = flat_slab_floor(doc, conv, sheet_id=tag, set_index=int(si or 0))
        for m in mems:
            m.description = f"{tag}" + (f", TOC {info['toc']:.0f}" if info.get("toc") else "")
        res.members += mems
        res.review += rv
    if columns:
        doc, _ = recover.readfile(ensure_dxf(columns, work))
        msp = doc.modelspace()
        cells = read_schedule(msp)
        storeys = _storey_heights(storeys, [columns] + [f.partition(":")[0] for f in floors] + list(levels or []), work, res)
        cores, core_issues = core_details(msp, cells)
        mems, rv = column_members(cells, ring_sets(msp), [tuple(s) for s in storeys], conv, sheet_id=Path(columns).stem[:40], cores=cores)
        rv += [ReviewItem(element="column", ref=Path(columns).stem[:40], text=t) for t in core_issues]
        res.members += mems
        res.review += rv
    for spec in beams or []:
        from .dxf.index import load_dxf
        from .extract.beam_set import beam_set, pair_sheets
        from .pipeline import file_sheets
        path, _, rest = spec.partition(":")
        det_id, _, plan_id = rest.partition(":")
        idx = load_dxf(ensure_dxf(path, work))
        sheets = file_sheets(idx)
        by_id = {s.id: s for s in sheets}
        pairs = [(by_id[det_id], by_id.get(plan_id) if plan_id else None)] if det_id else pair_sheets(sheets)
        for det, plan in pairs:
            mems, rv, _ = beam_set(idx, conv, det, plan)
            res.members += mems
            res.review += rv
    for spec in slabs or []:
        from .compute.slab_panels import slab_panel_members
        from .compute.two_way import two_way_members
        from .dxf.index import load_dxf
        from .dxf.panels import drawing_materials, read_slab_plan
        from .pipeline import file_sheets
        path, _, sid = spec.partition(":")
        idx = load_dxf(ensure_dxf(path, work))
        sh = {s_.id: s_ for s_ in file_sheets(idx)}[sid]
        plan = read_slab_plan(idx, sh.bbox)
        if plan is None:
            res.review.append(ReviewItem(element="slab", ref=sid, text=f"{Path(path).name} {sid}: no slab steel on the plan"))
            continue
        fck, fy, cov = drawing_materials(idx, sh.bbox)
        if conv.slab_panel_reader == "tags":
            mems, rv = two_way_members(idx, sh.bbox, plan, conv, sid, cov)
        else:
            mems, rv = slab_panel_members(plan, conv, sid, fck, fy, cov)
        res.members += mems
        res.review += rv
    for path in footings or []:      # RF11: footings drawn as small rafts (outline + main mesh + extra plan)
        from .dxf.index import load_dxf
        from .extract.mesh_footings import mesh_footing_members, mesh_footings
        from .pipeline import file_sheets
        idx = load_dxf(ensure_dxf(path, work))
        n = 0
        for sh in file_sheets(idx):
            if sh.kind != "footing_detail":
                continue
            found = mesh_footings(idx, sh.bbox)
            n += len(found)
            mems, rv = mesh_footing_members(found, conv, sh.id)
            res.members += mems
            res.review += rv
        if not n:
            res.review.append(ReviewItem(element="footing", ref=Path(path).name, text=f"{Path(path).name}: no footing drawn with a main mesh note"))
    for spec in rafts or []:         # RF6: raft drawn one sheet per face and direction; FILE[:AREA_M2]
        from .dxf.index import load_dxf
        from .extract.raft_faces import face_rafts
        from .pipeline import file_sheets
        path, _, area = spec.partition(":")
        idx = load_dxf(ensure_dxf(path, work))
        srcs = []
        for f in raft_layouts or []:          # other files that may hold the raft depth layout
            ix_ = load_dxf(ensure_dxf(f, work))
            srcs += [(ix_, s_) for s_ in file_sheets(ix_)]
        mems, rv, _ = face_rafts(idx, file_sheets(idx), conv, pick_area_m2=float(area) if area else None, depth_sources=srcs)
        res.members += mems
        res.review += rv
    write_xlsx(res, conv, out)
    Path(out).with_suffix(".json").write_text(res.model_dump_json(indent=1))
    return res


def main(argv=None):
    ap = argparse.ArgumentParser(prog="bbs-code-run")
    ap.add_argument("--floor", action="append", default=[])
    ap.add_argument("--columns")
    ap.add_argument("--beams", action="append", default=[])
    ap.add_argument("--slabs", action="append", default=[])
    ap.add_argument("--rafts", action="append", default=[], help="FILE[:AREA_M2] raft drawn one sheet per face and direction")
    ap.add_argument("--raft-layout", action="append", default=[], help="file holding the raft depth layout (RAFT DEPTH=, D= zones)")
    ap.add_argument("--footings", action="append", help="drawing with footings drawn as small rafts (main mesh note + extra plan)")
    ap.add_argument("--storeys")
    ap.add_argument("--levels", action="append", help="drawing(s) carrying the floor level table, for storeys given without a height")
    ap.add_argument("--preset", default="is_code_default")
    ap.add_argument("--project", default="")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    storeys = json.loads(Path(a.storeys).read_text()) if a.storeys else []
    res = run(a.floor, a.columns, storeys, a.preset, a.out, a.project, a.beams, a.slabs, a.rafts, raft_layouts=a.raft_layout, levels=a.levels, footings=a.footings)
    conv = get_conventions(a.preset)
    t = sum(r.kg(conv) for m in res.members for r in m.rows) / 1000
    print(f"{len(res.members)} members, {t:.2f} t, {len(res.review)} review items -> {a.out}")


if __name__ == "__main__":
    main()
