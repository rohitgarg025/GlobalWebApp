"""Score a BBS workbook made by this app against a site (manual) BBS.

    python -m app.services.bbs.benchmark BBS.xlsx site.json

site.json holds the site's tonnes per element and dia (before any wastage), e.g.
    {"project": "SKY PORT",
     "elements": {"Raft": {"16": 118.68, "20": 7.59, "25": 6.57, "32": 14.17},
                  "Column": {"8": 10.60, "16": 3.85, "20": 15.67, "25": 9.70, "32": 19.63}},
     "map": {"Raft Steel": "Raft", "Column Steel": "Column"}}
"map" says which workbook sheet counts toward which site element; sheets not mapped are shown
on their own. Drawings and site BBS files stay out of the repository: keep them with the project.
"""
from __future__ import annotations

import argparse
import json
from collections import defaultdict

import openpyxl

from .conventions import SITE_UNIT_WEIGHTS

DIAS = [8, 10, 12, 16, 20, 25, 32, 40]


def _num(v):
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str) and v.startswith("=ROUND("):
        expr = v[7:v.rindex(",")]
        if all(ch in "0123456789.+-*/() " for ch in expr):
            return float(eval(expr, {"__builtins__": {}}))       # only digits and operators
    return None


def workbook_tonnes(path: str) -> dict[str, dict[int, float]]:
    """Tonnes per steel sheet and dia, recomputed from the rows (the weight cells are formulas)."""
    wb = openpyxl.load_workbook(path)
    out: dict[str, dict[int, float]] = {}
    for ws in wb.worksheets:
        if not (ws.title.endswith("Steel") or ws.title == "Other Members"):
            continue
        t = defaultdict(float)
        for r in ws.iter_rows(min_row=5, values_only=True):
            vals = [_num(r[i]) for i in (4, 5, 6, 8)]
            d = r[7]
            if None in vals or not isinstance(d, int):
                continue
            e, f, g, cut = vals
            t[d] += max(e * f * g * cut * SITE_UNIT_WEIGHTS.get(d, d * d / 162), 0) / 1000
        out[ws.title] = dict(t)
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
    a = ap.parse_args(argv)
    with open(a.site_json, encoding="utf-8") as f:
        site = json.load(f)
    print(site.get("project", ""))
    print(score(workbook_tonnes(a.workbook), site))


if __name__ == "__main__":
    main()
