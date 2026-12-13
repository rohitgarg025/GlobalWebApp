"""Score a BBS workbook made by this app against a site (manual) BBS.

    python -m app.services.bbs.benchmark BBS.xlsx site.json

site.json holds the site's tonnes per element and dia (before any wastage), e.g.
    {"project": "SKY PORT",
     "elements": {"Raft": {"16": 118.68, "20": 7.59, "25": 6.57, "32": 14.17},
                  "Column": {"8": 10.60, "16": 3.85, "20": 15.67, "25": 9.70, "32": 19.63}},
     "map": {"Raft Steel": "Raft", "Column Steel": "Column"}}
"map" says which workbook sheet counts toward which site element; sheets not mapped are shown
on their own.

Per member mark (so that errors which offset each other show):
    python -m app.services.bbs.benchmark BBS.xlsx site.json --marks ref.json [--set haveli_lg_roof] [--sheet "Beam Steel"]
ref.json is either {"beams": {set: {mark: {"nos", "kg_each"}}}} (a drawing-checked reference), the "marks"
of a site_bbs.py benchmark ({sheet: {mark: {"nos", "kg"}}}), or a flat {mark: {...}}. Drawings and site BBS files stay out of the repository: keep them with the project.
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict

import openpyxl

from .conventions import SITE_UNIT_WEIGHTS
from .site_bbs import mark_key

DIAS = [8, 10, 12, 16, 20, 25, 32, 40]


def _num(v):
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str) and v.startswith("=ROUND("):
        expr = v[7:v.rindex(",")]
        if all(ch in "0123456789.+-*/() " for ch in expr):
            return float(eval(expr, {"__builtins__": {}}))       # only digits and operators
    return None


_UW = re.compile(r"\*([0-9.]+)\)")


def _rows(path: str):
    """(sheet, member item, nos members, kg, dia) per bar row of a workbook made by this app. The unit weight
    is read from the row's own weight formula, so the workbook's preset is used, not one global table."""
    wb = openpyxl.load_workbook(path)
    for ws in wb.worksheets:
        if not (ws.title.endswith("Steel") or ws.title == "Other Members"):
            continue
        item = None
        for r in ws.iter_rows(min_row=5, values_only=True):
            if r[1] not in (None, ""):
                item = str(r[1])
            vals = [_num(r[i]) for i in (4, 5, 6, 8)]
            d = r[7]
            if None in vals or not isinstance(d, int):
                continue
            uw = None
            if d in DIAS and isinstance(r[9 + DIAS.index(d)], str):
                m = _UW.search(r[9 + DIAS.index(d)])
                uw = float(m.group(1)) if m else None
            uw = uw or SITE_UNIT_WEIGHTS.get(d, d * d / 162)
            e, f, g, cut = vals
            yield ws.title, item, e, max(e * f * g * cut * uw, 0), d


def workbook_tonnes(path: str) -> dict[str, dict[int, float]]:
    """Tonnes per steel sheet and dia, recomputed from the rows (the weight cells are formulas)."""
    out: dict[str, dict[int, float]] = defaultdict(lambda: defaultdict(float))
    for sheet, _, _, kg, d in _rows(path):
        out[sheet][d] += kg / 1000
    return {k: dict(v) for k, v in out.items()}


def workbook_marks(path: str, sheets: list[str] | None = None) -> dict[str, dict]:
    """{mark: {nos, kg, kg_each}} over the chosen steel sheets (all when None)."""
    kg: dict[str, float] = defaultdict(float)
    nos: dict[str, Counter] = defaultdict(Counter)
    for sheet, item, e, w, _ in _rows(path):
        if sheets and sheet not in sheets:
            continue
        k = mark_key(item)
        if k:
            kg[k] += w
            nos[k][e] += 1
    out = {}
    for k, v in kg.items():
        n = nos[k].most_common(1)[0][0]
        out[k] = dict(nos=n, kg=round(v, 1), kg_each=round(v / n, 1) if n else None)
    return out


def load_mark_ref(data: dict, select: str | None = None, sheets: list[str] | None = None) -> dict[str, dict]:
    """Per-mark reference {mark: {nos, kg}} from any of the three formats in the module notes."""
    if "beams" in data:
        sets = data["beams"]
        chosen = [select] if select else list(sets)
        flat = {}
        for name in chosen:
            for mk, v in sets[name].items():
                a = flat.setdefault(mark_key(mk), dict(nos=0, kg=0.0))
                a["nos"] += v["nos"]
                a["kg"] += v["nos"] * v["kg_each"]
        return flat
    if "marks" in data:
        flat = {}
        for sheet, mm in data["marks"].items():
            if sheets and sheet not in sheets:
                continue
            for mk, v in mm.items():
                a = flat.setdefault(mark_key(mk), dict(nos=0, kg=0.0))
                a["nos"] += v.get("nos", 0)
                a["kg"] += v.get("kg", v.get("nos", 0) * (v.get("kg_each") or 0))
        return flat
    return {mark_key(k): dict(nos=v.get("nos", 0), kg=v.get("kg", v.get("nos", 0) * (v.get("kg_each") or 0)))
            for k, v in data.items() if isinstance(v, dict)}


def score_marks(run: dict[str, dict], ref: dict[str, dict], tol_pct: float = 2.0,
                waivers: dict[str, str] | None = None) -> tuple[str, dict]:
    """Table per mark and a summary {within, outside, missing, extra, worst, waived}. A mark is within when
    its count matches and its kg is within tol_pct of the reference. `waivers` {mark: reason}: marks whose
    reference is known to be wrong; shown with the reason and kept out of within / outside."""
    waivers = {mark_key(k): v for k, v in (waivers or {}).items()}
    lines = [f"{'mark':12}{'nos ref':>8}{'nos run':>8}{'kg ref':>10}{'kg run':>10}{'diff %':>8}  "]
    summ = dict(within=0, outside=0, missing=[], extra=[], worst=[], waived={})
    for k in sorted(set(ref) | set(run), key=lambda x: (len(x), x)):
        r, g = ref.get(k), run.get(k)
        if k in waivers and (r is None or g is None):
            summ["waived"][k] = dict(ref_kg=r["kg"] if r else 0.0, run_kg=g["kg"] if g else 0.0, reason=waivers[k])
            side = "not in the reference" if r is None else "not in the run"
            lines.append(f"{k:12}{(r or {}).get('nos', '-')!s:>8}{(g or {}).get('nos', '-')!s:>8}"
                         f"{(r or {}).get('kg', 0.0):10.1f}{(g or {}).get('kg', 0.0):10.1f}{'':>8}  {side}; waived: {waivers[k]}")
            continue
        if r is None:
            summ["extra"].append(k)
            lines.append(f"{k:12}{'-':>8}{g['nos']:8g}{'-':>10}{g['kg']:10.1f}{'':>8}  not in the reference")
            continue
        if g is None:
            summ["missing"].append(k)
            lines.append(f"{k:12}{r['nos']:8g}{'-':>8}{r['kg']:10.1f}{'-':>10}{'':>8}  not in the run")
            continue
        pct = (g["kg"] / r["kg"] - 1) * 100 if r["kg"] else 0.0
        if k in waivers:
            summ["waived"][k] = dict(ref_kg=r["kg"], run_kg=g["kg"], reason=waivers[k])
            lines.append(f"{k:12}{r['nos']:8g}{g['nos']:8g}{r['kg']:10.1f}{g['kg']:10.1f}{pct:8.1f}  waived: {waivers[k]}")
            continue
        ok = abs(pct) <= tol_pct and g["nos"] == r["nos"]
        summ["within" if ok else "outside"] += 1
        if not ok:
            summ["worst"].append((k, round(pct, 1)))
        flag = "" if ok else ("  count differs" if g["nos"] != r["nos"] else f"  outside {tol_pct:g} %")
        lines.append(f"{k:12}{r['nos']:8g}{g['nos']:8g}{r['kg']:10.1f}{g['kg']:10.1f}{pct:8.1f}{flag}")
    summ["worst"].sort(key=lambda t: -abs(t[1]))
    lines.append(f"marks within {tol_pct:g} %: {summ['within']}, outside: {summ['outside']}, "
                 f"missing from run: {len(summ['missing'])}, not in reference: {len(summ['extra'])}"
                 + (f", waived: {len(summ['waived'])}" if summ["waived"] else ""))
    return "\n".join(lines), summ


def element_scores(run: dict[str, dict[int, float]], site: dict) -> dict[str, dict]:
    """{element: {"site", "run", "pct", "per_dia": {dia: pct}}} after the sheet map, for gates and records."""
    elements = {k: {int(d): float(v) for d, v in dd.items()} for k, dd in site["elements"].items()}
    grouped: dict[str, dict[int, float]] = defaultdict(lambda: defaultdict(float))
    for sheet, dd in run.items():
        for d, v in dd.items():
            grouped[site.get("map", {}).get(sheet, sheet)][d] += v
    out = {}
    for name, s in elements.items():
        r = grouped.get(name, {})
        ss, rr = sum(s.values()), sum(r.values())
        out[name] = dict(site=round(ss, 3), run=round(rr, 3), pct=round((rr / ss - 1) * 100, 1) if ss else None,
                         per_dia={d: round((r.get(d, 0) / v - 1) * 100, 1) for d, v in s.items() if v})
    return out


def score(run: dict[str, dict[int, float]], site: dict) -> str:
    elements = {k: {int(d): float(v) for d, v in dd.items()} for k, dd in site["elements"].items()}
    mapping = site.get("map", {})
    grouped: dict[str, dict[int, float]] = defaultdict(lambda: defaultdict(float))
    for sheet, dd in run.items():
        for d, v in dd.items():
            grouped[mapping.get(sheet, sheet)][d] += v
    lines = [f"{'tonnes':24}" + "".join(f"{str(d) + 'mm':>9}" for d in DIAS) + f"{'TOTAL':>10}{'% site':>8}"]
    tot_s, tot_r = defaultdict(float), defaultdict(float)
    for name in list(elements) + [k for k in grouped if k not in elements]:
        s, r = elements.get(name, {}), grouped.get(name, {})
        for d in DIAS:
            tot_s[d] += s.get(d, 0)
            tot_r[d] += r.get(d, 0)
        ss, rr = sum(s.values()), sum(r.values())
        pct = f"{rr / ss * 100:7.0f}%" if ss else "      -"
        lines.append(f"{name[:14] + ' site':24}" + "".join(f"{s.get(d, 0):9.2f}" for d in DIAS) + f"{ss:10.2f}")
        lines.append(f"{name[:14] + ' run':24}" + "".join(f"{r.get(d, 0):9.2f}" for d in DIAS) + f"{rr:10.2f}{pct}")
    ss, rr = sum(tot_s.values()), sum(tot_r.values())
    lines.append(f"{'TOTAL site':24}" + "".join(f"{tot_s[d]:9.2f}" for d in DIAS) + f"{ss:10.2f}")
    lines.append(f"{'TOTAL run':24}" + "".join(f"{tot_r[d]:9.2f}" for d in DIAS) + f"{rr:10.2f}{(rr / ss * 100 if ss else 0):7.0f}%")
    lines.append("% of site per dia: " + "  ".join(f"{d}:{tot_r[d] / tot_s[d] * 100:.0f}%" for d in DIAS if tot_s[d]))
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="bbs-benchmark")
    ap.add_argument("workbook")
    ap.add_argument("site_json")
    ap.add_argument("--marks", help="per-mark reference JSON")
    ap.add_argument("--set", help="which set of a {'beams': {set: ...}} reference")
    ap.add_argument("--sheet", action="append", help="limit marks to these sheets (repeatable)")
    ap.add_argument("--tol", type=float, default=2.0, help="per-mark tolerance, %%")
    a = ap.parse_args(argv)
    with open(a.site_json, encoding="utf-8") as f:
        site = json.load(f)
    print(site.get("project", ""))
    print(score(workbook_tonnes(a.workbook), site))
    if a.marks:
        with open(a.marks, encoding="utf-8") as f:
            ref = load_mark_ref(json.load(f), a.set, a.sheet)
        print()
        print(score_marks(workbook_marks(a.workbook, a.sheet), ref, a.tol)[0])


if __name__ == "__main__":
    main()
