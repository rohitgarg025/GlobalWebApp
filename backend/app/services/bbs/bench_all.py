"""Re-run every benchmark after a change, record the scores, and check each against its target.

    python -m app.services.bbs.bench_all MANIFEST.json [--record scores.jsonl] [--only NAME]

The manifest and everything it names (drawings, site benchmarks, references) stay with the project
files, outside the repository. Relative paths are taken from the manifest's folder.

    {"benchmarks": [
      {"name": "COM3 8th floor", "kind": "code_run", "preset": "gbpl_c3_site",
       "floors": ["EIGHTH FLOOR FRAMING AND DETAIL.dwg"], "site": "c3_site_benchmark.json",
       "map": {"Slab Steel": "8th Floor Roof Slab"}, "target_pct": 3},
      {"name": "COM3 columns", "kind": "code_run", "preset": "gbpl_c3_site",
       "columns": "COLUMN SCHEDUL & RING DETAILS.dwg", "storeys": "storeys.json", "site": "c3_site_benchmark.json"},
      {"name": "RAD Haveli LG roof (code)", "kind": "code_run", "preset": "radisson_site",
       "beams": ["Radisson_collection_Upper_Part_Basement_Roof_layout_130526.dxf:S03:S02"],
       "site": "radisson_ref_haveli_lg_roof.json", "elements": ["Beam"],
       "marks": "radisson_ref_beam_marks.json", "marks_set": "haveli_lg_roof", "marks_sheets": ["Beam Steel"]},
      {"name": "RAD Haveli LG roof", "kind": "workbook", "workbook": "runs/haveli_lg.xlsx",
       "site": "radisson_ref_haveli_lg_roof.json", "marks": "radisson_ref_beam_marks.json",
       "marks_set": "haveli_lg_roof", "marks_sheets": ["Beam Steel"], "target_pct": 3, "mark_tol_pct": 2}
    ]}

kind "code_run" runs the code readers (code_run.py) on the drawings; kind "workbook" scores a BBS made
by the web job (readers that use Claude). "map" adds to or replaces the site file's own sheet map. An
element counts as within target when its total and every dia with more than min_dia_t tonnes are within
target_pct. A benchmark whose files are missing is reported as skipped, never as passed.
"mark_waivers" {mark: reason} names marks whose reference is known to be wrong: they are listed with the
reason, and the benchmark is judged on the rest ("pass (waivers)"), never silently."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import subprocess
import sys
from pathlib import Path

from .benchmark import element_scores, load_mark_ref, score, score_marks, workbook_marks, workbook_tonnes


def _git_commit() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True,
                              cwd=Path(__file__).parent, check=True).stdout.strip()
    except Exception:       # noqa: BLE001 - outside a checkout the record just has no commit
        return ""


def run_one(b: dict, base: Path, out_dir: Path) -> dict:
    p = lambda x: str((base / x).resolve())          # noqa: E731
    need = [b["site"]] + ([b["workbook"]] if b.get("kind") == "workbook" else b.get("floors", []) + [x.split(":")[0] for x in b.get("beams", []) + b.get("slabs", []) + b.get("rafts", [])] + b.get("raft_layouts", []) + b.get("levels", []) + b.get("footings", [])
                                                                   + ([b["columns"]] if b.get("columns") else []))
    if b.get("storeys"):
        need.append(b["storeys"])
    if b.get("marks"):
        need.append(b["marks"])
    missing = [x for x in need if not Path(p(x)).exists()]
    if missing:
        return dict(name=b["name"], status="skipped", missing=missing)
    if b.get("kind") == "workbook":
        wbk = p(b["workbook"])
    else:
        from .code_run import run as code_run      # needs ezdxf and, for DWG, LibreDWG
        wbk = str(out_dir / (b["name"].replace(" ", "_").replace("/", "_") + ".xlsx"))
        storeys = json.loads(Path(p(b["storeys"])).read_text()) if b.get("storeys") else []
        code_run([p(f) for f in b.get("floors", [])], p(b["columns"]) if b.get("columns") else None, storeys,
                 b.get("preset", "is_code_default"), wbk, b["name"],
                 beams=[(p(x.split(":")[0]) + x[len(x.split(":")[0]):]) for x in b.get("beams", [])],
                 slabs=[(p(x.split(":")[0]) + x[len(x.split(":")[0]):]) for x in b.get("slabs", [])],
                 rafts=[(p(x.split(":")[0]) + x[len(x.split(":")[0]):]) for x in b.get("rafts", [])],
                 overrides=b.get("conventions"), raft_layouts=[p(x) for x in b.get("raft_layouts", [])],
                 levels=[p(x) for x in b.get("levels", [])], footings=[p(x) for x in b.get("footings", [])])
    site = json.loads(Path(p(b["site"])).read_text())
    site["map"] = {**site.get("map", {}), **b.get("map", {})}
    if b.get("elements"):
        site["elements"] = {k: v for k, v in site["elements"].items() if k in b["elements"]}
    else:       # score only the elements the map points at (a whole-building site file holds many more)
        mapped = set(site["map"].values())
        if mapped:
            site["elements"] = {k: v for k, v in site["elements"].items() if k in mapped}
    run = workbook_tonnes(wbk)
    els = element_scores(run, site)
    tgt, min_t = b.get("target_pct", 3.0), b.get("min_dia_t", 0.5)
    fails = []
    for name, e in els.items():
        bad = [d for d, v in e["per_dia"].items() if abs(v) > tgt and site["elements"][name].get(str(d), 0) >= min_t]
        if e["pct"] is None or abs(e["pct"]) > tgt or bad:
            fails.append(dict(element=name, pct=e["pct"], dias=bad))
    rec = dict(name=b["name"], status="pass" if not fails else "fail", workbook=wbk, elements=els, fails=fails,
               table=score(run, site))
    if b.get("marks"):
        ref = load_mark_ref(json.loads(Path(p(b["marks"])).read_text()), b.get("marks_set"), b.get("marks_sheets"))
        text, summ = score_marks(workbook_marks(wbk, b.get("marks_sheets")), ref, b.get("mark_tol_pct", 2.0),
                                 b.get("mark_waivers"))
        rec.update(marks=summ, marks_table=text)
        if summ["waived"]:
            # the reference is wrong on these marks: judge the rest. The element passes when its total less the
            # waived marks (on both sides) is within target and every other mark is within its tolerance;
            # per-dia figures are not judged, the reference has no dia split per mark
            wr = sum(v["ref_kg"] for v in summ["waived"].values()) / 1000
            wg = sum(v["run_kg"] for v in summ["waived"].values()) / 1000
            adj = {}
            for name, e in els.items():
                ss, rr = e["site"] - wr, e["run"] - wg
                adj[name] = round((rr / ss - 1) * 100, 1) if ss > 0 else None
            ok = all(v is not None and abs(v) <= tgt for v in adj.values()) and not summ["outside"] and not summ["missing"]
            rec.update(adjusted_pct=adj, status="pass (waivers)" if ok else "fail")
    return rec


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="bbs-bench-all")
    ap.add_argument("manifest")
    ap.add_argument("--record", help="append one JSON line per run to this file")
    ap.add_argument("--only", action="append", help="run only benchmarks whose name contains this")
    ap.add_argument("--out", help="folder for workbooks made by code runs (default: next to the manifest)")
    ap.add_argument("-v", "--verbose", action="store_true", help="print the full tables")
    a = ap.parse_args(argv)
    mpath = Path(a.manifest).resolve()
    man = json.loads(mpath.read_text())
    out_dir = Path(a.out or mpath.parent / "bench_runs")
    out_dir.mkdir(parents=True, exist_ok=True)
    results = []
    for b in man["benchmarks"]:
        if a.only and not any(o.lower() in b["name"].lower() for o in a.only):
            continue
        try:
            r = run_one(b, mpath.parent, out_dir)
        except Exception as e:     # noqa: BLE001 - one broken benchmark must not hide the others
            r = dict(name=b["name"], status="error", error=f"{type(e).__name__}: {e}")
        results.append(r)
        line = f"{r['status'].upper():8} {r['name']}"
        if "elements" in r:
            line += "  " + ", ".join(f"{k} {v['pct']:+.1f}%" for k, v in r["elements"].items() if v["pct"] is not None)
            if r.get("adjusted_pct"):
                line += " (" + ", ".join(f"{k} {v:+.1f}%" for k, v in r["adjusted_pct"].items() if v is not None) \
                    + " without waived marks)"
            if "marks" in r:
                line += f"  | marks within: {r['marks']['within']}, outside: {r['marks']['outside']}"
                if r["marks"].get("waived"):
                    line += f", waived: {', '.join(r['marks']['waived'])}"
        elif r["status"] == "skipped":
            line += f"  (missing: {', '.join(r['missing'])})"
        else:
            line += f"  ({r['error']})"
        print(line)
        if a.verbose and r.get("table"):
            print(r["table"])
            if r.get("marks_table"):
                print(r["marks_table"])
    if a.record:
        stamp = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
        with open(a.record, "a", encoding="utf-8") as f:
            for r in results:
                f.write(json.dumps(dict(at=stamp, commit=_git_commit(), **{k: v for k, v in r.items() if not k.endswith("table")})) + "\n")
    bad = [r for r in results if not r["status"].startswith("pass")]
    waived = sum(1 for r in results if r["status"] == "pass (waivers)")
    print(f"{len(results) - len(bad)} of {len(results)} benchmarks pass" + (f" ({waived} with waived marks)" if waived else ""))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
