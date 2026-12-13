"""Code-only BBS for drawings whose readers need no Claude (flat-slab floor sets, column schedules).

    python -m app.services.bbs.code_run --preset gbpl_c3_site \
        --floor "EIGHTH FLOOR FRAMING AND DETAIL.dwg" --floor "GF to 2nd.dwg:1" \
        --columns "COLUMN SCHEDUL & RING DETAILS.dwg" --storeys storeys.json --out BBS.xlsx

--floor FILE[:SET]   a file with one or more floor sets (framing / beam / bottom extra / top extra sheets)
--columns FILE       column schedule + ring details
--storeys JSON       [["FIFTH FLOOR", "SIXTH FLOOR", 3500, "5th-6th columns"], ...] storey bands to take off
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
from .extract.column_schedule import column_members, read_schedule, ring_sets
from .models import BBSResult


def run(floors: list[str], columns: str | None, storeys: list, preset: str, out: str, project: str = "",
        beams: list[str] | None = None) -> BBSResult:
    conv = get_conventions(preset)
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
        mems, rv = column_members(read_schedule(msp), ring_sets(msp), [tuple(s) for s in storeys], conv, sheet_id=Path(columns).stem[:40])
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
    write_xlsx(res, conv, out)
    Path(out).with_suffix(".json").write_text(res.model_dump_json(indent=1))
    return res


def main(argv=None):
    ap = argparse.ArgumentParser(prog="bbs-code-run")
    ap.add_argument("--floor", action="append", default=[])
    ap.add_argument("--columns")
    ap.add_argument("--beams", action="append", default=[])
    ap.add_argument("--storeys")
    ap.add_argument("--preset", default="is_code_default")
    ap.add_argument("--project", default="")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    storeys = json.loads(Path(a.storeys).read_text()) if a.storeys else []
    res = run(a.floor, a.columns, storeys, a.preset, a.out, a.project, a.beams)
    conv = get_conventions(a.preset)
    t = sum(r.kg(conv) for m in res.members for r in m.rows) / 1000
    print(f"{len(res.members)} members, {t:.2f} t, {len(res.review)} review items -> {a.out}")


if __name__ == "__main__":
    main()
