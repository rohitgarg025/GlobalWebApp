"""Read a site (manual) BBS workbook in the GBPL format, check it, and turn it into benchmarks.

    python -m app.services.bbs.site_bbs SITE.xlsx [--json site.json] [--audit]

GBPL element sheet: a header row with DIA and C L; columns ITEM (member), DESCRIPTION, TOTAL ITEM
(members), NOS (multiplier), bars, DIA, C L (cut length, mm); a 'WEGHT' row above the header holds
the sheet's own total per dia. Row weight = total item x nos x bars x C L x unit weight.

The checks catch what cost tonnes on Radisson and Commercial-3: a sheet's rows not adding up to its
own total (C3 7th floor: 31 t of rows below the total), a copied sheet (Radisson Part-2 slab),
blank or tiny cut lengths, fractional bar counts, a member entered twice."""
from __future__ import annotations

import argparse
import collections
import json
import re
import warnings

import openpyxl

from .conventions import SITE_UNIT_WEIGHTS

DIAS = [8, 10, 12, 16, 20, 25, 32, 40]
NOT_ELEMENT = re.compile(r"^(detail|recon\.?|summary|receiving|issued steel|scrap)", re.I)


def _num(v):
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        try:
            return float(v.replace(",", ""))
        except ValueError:
            return None
    return None


def read_sheet(ws, unit_weights=None) -> dict | None:
    uw = unit_weights or SITE_UNIT_WEIGHTS
    rows = list(ws.iter_rows(values_only=True, max_col=20, max_row=5000))
    hdr = cols = None
    for i, r in enumerate(rows[:15]):
        cells = [str(c).strip().upper() if c is not None else "" for c in r]
        if "DIA" in cells and any(c in ("C L", "CL", "C.L", "C.L.", "CUT LENGTH", "LENGTH") for c in cells):
            hdr, di = i, cells.index("DIA")
            cols = dict(item=di - 5, desc=di - 4, tot=di - 3, nos=di - 2, bars=di - 1, dia=di, cl=di + 1)
            break
    if hdr is None or cols["item"] < 0:
        return None
    declared = {}
    for r in rows[:hdr]:
        if any(isinstance(c, str) and ("WEGHT" in c.upper() or "WEIGHT" in c.upper()) for c in r):
            for k, d in enumerate(DIAS):
                j = cols["cl"] + 1 + k
                v = _num(r[j]) if j < len(r) else None
                if v:
                    declared[d] = v
    out, member = [], None
    for i, r in enumerate(rows[hdr + 1:], start=hdr + 2):
        r = list(r) + [None] * 20
        it = r[cols["item"]]
        if isinstance(it, str) and it.strip():
            member = re.sub(r"\s+", " ", it.strip())
        dia, cl, bars = _num(r[cols["dia"]]), _num(r[cols["cl"]]), _num(r[cols["bars"]])
        if not dia or int(dia) not in uw or cl is None or bars is None:
            continue
        tot = _num(r[cols["tot"]]) or 1
        nos = _num(r[cols["nos"]]) or 1
        desc = r[cols["desc"]]
        out.append(dict(row=i, member=member, desc=desc.strip() if isinstance(desc, str) else desc, tot=tot, nos=nos,
                        bars=bars, dia=int(dia), cl=cl, kg=tot * nos * bars * cl / 1000 * uw[int(dia)]))
    return dict(declared=declared, rows=out)


def read_workbook(path: str) -> dict[str, dict]:
    warnings.filterwarnings("ignore")
    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    res = {}
    for ws in wb.worksheets:
        if NOT_ELEMENT.match(ws.title.strip()):
            continue
        s = read_sheet(ws)
        if s and s["rows"]:
            res[ws.title] = s
    return res


def audit(sheets: dict[str, dict]) -> list[dict]:
    """[{sheet, check, text, tonnes}] - what an engineer should look at before trusting the sheet."""
    out = []
    sig = {}
    for name, s in sheets.items():
        rows = s["rows"]
        parsed = sum(r["kg"] for r in rows) / 1000
        declared = sum(s["declared"].values()) / 1000
        if declared and abs(parsed - declared) > max(0.05, 0.005 * declared):
            out.append(dict(sheet=name, check="total", tonnes=round(parsed - declared, 2),
                            text=f"rows add up to {parsed:.2f} t, the sheet's own total says {declared:.2f} t"))
        key = tuple((r["dia"], round(r["bars"], 2), round(r["cl"])) for r in rows)
        if key in sig and len(rows) > 5:
            out.append(dict(sheet=name, check="copy", tonnes=round(parsed, 2), text=f"identical rows to sheet '{sig[key]}' (fine if the drawings are the same; check it is not a copy)"))
        sig.setdefault(key, name)
        frac = [r for r in rows if abs(r["bars"] - round(r["bars"])) > 1e-6]
        if frac:
            out.append(dict(sheet=name, check="fraction", tonnes=0, text=f"{len(frac)} row(s) with a fractional bar count, e.g. row {frac[0]['row']}"))
        short = [r for r in rows if r["cl"] < 5 * r["dia"] and r["cl"] > 0]
        zero = [r for r in rows if r["cl"] <= 0]
        if short or zero:
            out.append(dict(sheet=name, check="length", tonnes=0, text=f"{len(short) + len(zero)} row(s) with a blank or tiny cut length, e.g. row {(short + zero)[0]['row']}"))
        # the same member block entered twice (same name and identical rows)
        blocks, cur = collections.defaultdict(list), None
        for r in rows:
            if cur is None or r["member"] != cur[0]:
                cur = (r["member"], [])
                blocks[r["member"]].append(cur[1])
            cur[1].append((r["desc"], r["dia"], round(r["bars"], 2), round(r["cl"])))
        dup = [m for m, bl in blocks.items() if m and len(bl) > 1 and len({tuple(b) for b in bl}) < len(bl)]
        if dup:
            out.append(dict(sheet=name, check="duplicate", tonnes=0, text=f"member block entered twice with identical rows: {dup[:4]}"))
    return out


def benchmark_json(sheets: dict[str, dict], project: str = "") -> dict:
    """Tonnes per element sheet and dia, in the benchmark.py format."""
    el = {}
    for name, s in sheets.items():
        c = collections.Counter()
        for r in s["rows"]:
            c[r["dia"]] += r["kg"] / 1000
        el[name] = {str(d): round(v, 3) for d, v in sorted(c.items())}
    return dict(project=project, notes=["from the site BBS workbook (row sums)"], elements=el, map={})


def main(argv=None):
    ap = argparse.ArgumentParser(prog="bbs-site")
    ap.add_argument("workbook")
    ap.add_argument("--json")
    ap.add_argument("--project", default="")
    a = ap.parse_args(argv)
    sheets = read_workbook(a.workbook)
    for name, s in sheets.items():
        print(f"{name[:40]:42}{len(s['rows']):6} rows {sum(r['kg'] for r in s['rows']) / 1000:9.2f} t")
    for f in audit(sheets):
        print(f"CHECK {f['check']:9} {f['sheet'][:36]:38} {f['text']}")
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump(benchmark_json(sheets, a.project), f, indent=1)


if __name__ == "__main__":
    main()
