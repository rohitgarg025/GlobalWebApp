"""Command line:  python -m app.services.bbs.cli drawing1.dxf [drawing2.dxf ...] --out out_dir [options]

  --sheets-only          list the sheets found and the default selection, no Claude calls
  --sheet-ids F1-S15 ... use exactly these sheets
  --title-filter REGEX   e.g. "SEVENTH FLOOR"
  --column-band TEXT     e.g. "6th floor (5TH TO 7TH FLOOR)"
  --preset NAME          is_code_default | gbpl_site
  --set key=value        convention override, repeatable (e.g. --set floor_height_mm=3200)"""
from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path

from . import pipeline


def main(argv=None):
    ap = argparse.ArgumentParser(prog="bbs")
    ap.add_argument("dxf", nargs="+")
    ap.add_argument("--out", default="bbs_out")
    ap.add_argument("--project", default="")
    ap.add_argument("--subtitle", default="")
    ap.add_argument("--elements", nargs="+", default=["beams", "slab", "columns"])
    ap.add_argument("--sheet-ids", nargs="+")
    ap.add_argument("--title-filter")
    ap.add_argument("--column-band", default="")
    ap.add_argument("--preset", default="is_code_default")
    ap.add_argument("--set", action="append", default=[])
    ap.add_argument("--sheets-only", action="store_true")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    conv = {}
    for kv in a.set:
        k, v = kv.split("=", 1)
        try:
            conv[k] = json.loads(v)
        except json.JSONDecodeError:
            conv[k] = v
    opt = pipeline.JobOptions(project=a.project, subtitle=a.subtitle, elements=a.elements, sheet_ids=a.sheet_ids,
                              title_filter=a.title_filter, column_band=a.column_band, conventions_preset=a.preset,
                              conventions=conv)
    if a.sheets_only:
        indexes, sheets = pipeline.load_all(a.dxf)
        sel, review = pipeline.select_sheets(sheets, opt)
        for s in sheets:
            mark = "*" if any(s.id in [x.id for x in v] for v in sel.values()) else " "
            print(f"{mark} {s.id:9s} {s.kind:16s} {s.drawing_no[:32]:32s} {s.revision:3s} {s.date:10s} {s.title[:70]}")
        print("\n".join(r.text for r in review))
        print(json.dumps(pipeline.estimate(sel, indexes, opt), indent=1))
        return
    res = pipeline.run(a.dxf, opt, Path(a.out))
    print(json.dumps(pipeline.summarise(res, opt), indent=1))
    print(f"Workbook: {Path(a.out) / 'BBS.xlsx'}")


if __name__ == "__main__":
    main()
