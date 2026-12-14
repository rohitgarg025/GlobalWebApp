"""Phase-2 gate: every sheet classified, none silently dropped.

    python -m app.services.bbs.sheet_report DRAWING.dxf [...] [--json report.json]

Per file: sheets found (paper-space viewports or model-space sheets), how many have a title, how many are
still 'other', how many the job selects, model-space drawing on no sheet, and any sheet that is neither
selected nor explained by a review line ('silent'). Exits 1 if any sheet is silent."""
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from . import pipeline


def report(paths: list[str]) -> list[dict]:
    rows = []
    for f in paths:
        _, sheets = pipeline.load_all([f])
        sel, review = pipeline.select_sheets(sheets, pipeline.JobOptions())
        chosen = {s.id for v in sel.values() for s in v}
        said = " ".join(r.text + " " + r.ref for r in review)
        # column layout plans are left out on purpose unless asked for (one per floor)
        silent = [s.id for s in sheets if s.id not in chosen and s.id not in said and s.kind != "column_layout"]
        rows.append(dict(file=Path(f).name, silent=silent, review=[r.text for r in review],
                         sheets=[dict(id=s.id, kind=s.kind, source=s.kind_source, drawing_no=s.drawing_no, revision=s.revision,
                                      date=s.date, title=s.title, entities=s.n_entities, off_sheet=s.off_sheet,
                                      selected=s.id in chosen, superseded_by=s.superseded_by) for s in sheets]))
    return rows


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="bbs-sheet-report")
    ap.add_argument("dxf", nargs="+")
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    logging.disable(logging.CRITICAL)
    rows = report(a.dxf)
    for r in rows:
        on = [s for s in r["sheets"] if not s["off_sheet"]]
        print(f"{r['file'][:58]:60} sheets {len(on):3d} titled {sum(1 for s in on if s['title']):3d} "
              f"other {sum(1 for s in on if s['kind'] == 'other'):2d} selected {sum(1 for s in on if s['selected']):3d} "
              f"off-sheet {len(r['sheets']) - len(on):2d} silent {r['silent'] or '-'}")
    if a.json:
        Path(a.json).write_text(json.dumps(rows, indent=1))
    return 1 if any(r["silent"] for r in rows) else 0


if __name__ == "__main__":
    sys.exit(main())
