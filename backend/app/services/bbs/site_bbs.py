"""Read a site (manual) BBS workbook in the GBPL format, check it, and turn it into benchmarks.

    python -m app.services.bbs.site_bbs SITE.xlsx [--json site.json] [--audit]

Columns are found by their header words (SYNONYMS), so other site layouts (Radisson, BITS) read too;
cut lengths in metres are scaled to mm. GBPL element sheet: a header row with DIA and C L; columns ITEM (member), DESCRIPTION, TOTAL ITEM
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


# Header words per column, most specific first. Headers are compared after dropping punctuation, so
# "C.L." = "C L", "NO. OF BARS" = "NO OF BARS", "DIA (mm)" = "DIA MM". A unit word may follow ("CUT LENGTH M").
SYNONYMS = {
    "bars": ("NO OF BARS", "NOS OF BARS", "NO OF BAR", "NOS OF BAR", "BARS", "BAR NOS", "TOTAL BARS", "NO OF BARS PER MEMBER"),
    "tot": ("TOTAL ITEM", "TOTAL ITEMS", "NO OF MEMBERS", "NOS OF MEMBERS", "NO OF MEMBER", "NOS OF MEMBER", "MEMBERS",
            "NO OF ITEMS", "NO OF ELEMENTS"),
    "cl": ("CUT LENGTH", "CUTTING LENGTH", "C L", "CL", "C/L", "LENGTH", "CUT LEN"),
    "dia": ("DIA", "DIAMETER", "BAR DIA", "BAR DIAMETER", "\u03a6", "\u00d8"),
    "desc": ("DESCRIPTION", "DESC", "BAR DESCRIPTION", "PARTICULARS", "BAR TYPE", "BAR MARK", "TYPE OF BAR"),
    "item": ("ITEM", "MEMBER", "MEMBER MARK", "MARK", "ELEMENT", "BEAM NO", "BEAM MARK", "LOCATION", "MEMBER NAME"),
    "nos": ("NOS", "NO", "NUMBER", "MULTIPLIER"),
}
UNITS = ("MM", "M", "MTR", "MTRS", "IN MM", "IN M", "IN MTR", "NOS", "NO")


def _norm_head(c) -> str:
    return re.sub(r"[^A-Z0-9\u03a6\u00d8/]+", " ", str(c).upper()).replace(" / ", "/").strip() if c is not None else ""


def _field(h: str) -> tuple[str, str] | None:
    """(field, unit) a header cell names, or None."""
    for f, words in SYNONYMS.items():
        for w in words:
            if h == w:
                return f, ""
            if h.startswith(w + " ") and h[len(w) + 1:] in UNITS:
                return f, h[len(w) + 1:]
    return None


def find_columns(rows) -> tuple[int, dict, float] | None:
    """(header row index, {field: column}, cut-length scale to mm) for the first row that names a dia and a
    cut length. A header split over two rows is joined. GBPL sheets leave the bar-count header blank: it is
    the column just left of DIA, as are the member columns when not named."""
    for i, r in enumerate(rows[:30]):
        heads = [_norm_head(c) for c in r]
        for join in (False, True):
            if join:
                if i + 1 >= len(rows):
                    break
                nxt = [_norm_head(c) for c in rows[i + 1]] + [""] * len(heads)
                heads = [(a + " " + b).strip() for a, b in zip(heads, nxt)]
            cols, unit = {}, {}
            for j, h in enumerate(heads):
                f = _field(h) if h else None
                if f and f[0] not in cols:
                    cols[f[0]], unit[f[0]] = j, f[1]
            if "dia" not in cols or "cl" not in cols:
                continue
            di = cols["dia"]
            if "bars" not in cols:
                if di >= 1 and not heads[di - 1] and (di - 1) not in cols.values():
                    cols["bars"] = di - 1
                elif "nos" in cols:
                    cols["bars"] = cols.pop("nos")
                else:
                    continue
            if "item" not in cols and di >= 5 and cols.get("bars") == di - 1:
                cols.update({k: di - o for k, o in (("item", 5), ("desc", 4), ("tot", 3), ("nos", 2)) if k not in cols})
            scale = 1000.0 if unit.get("cl") in ("M", "MTR", "MTRS", "IN M", "IN MTR") else 1.0
            return i + (1 if join else 0), cols, scale
    return None


def read_sheet(ws, unit_weights=None) -> dict | None:
    uw = unit_weights or SITE_UNIT_WEIGHTS
    rows = [list(r) for r in ws.iter_rows(values_only=True, max_col=30, max_row=5000)]
    found = find_columns(rows)
    if found is None:
        return None
    hdr, cols, scale = found
    declared = {}
    for r in rows[:hdr]:
        if any(isinstance(c, str) and ("WEGHT" in c.upper() or "WEIGHT" in c.upper()) for c in r):
            for k, d in enumerate(DIAS):
                j = cols["cl"] + 1 + k
                v = _num(r[j]) if j < len(r) else None
                if v:
                    declared[d] = v

    def get(r, f):
        j = cols.get(f)
        return r[j] if j is not None and j < len(r) else None

    parsed = []
    member = None
    for i, r in enumerate(rows[hdr + 1:], start=hdr + 2):
        it = get(r, "item")
        if isinstance(it, str) and it.strip() and not _num(it):
            member = re.sub(r"\s+", " ", it.strip())
        dia, cl, bars = _num(get(r, "dia")), _num(get(r, "cl")), _num(get(r, "bars"))
        if not dia or int(dia) != dia or int(dia) not in uw or cl is None or bars is None:
            continue
        desc = get(r, "desc")
        parsed.append(dict(row=i, member=member, desc=desc.strip() if isinstance(desc, str) else desc,
                           tot=_num(get(r, "tot")) or 1, nos=_num(get(r, "nos")) or 1, bars=bars, dia=int(dia), cl=cl))
    if scale == 1.0 and parsed:
        cls = sorted(p["cl"] for p in parsed if p["cl"] > 0)
        if cls and cls[len(cls) // 2] < 30:          # a median cut length under 30 is in metres
            scale = 1000.0
    for p in parsed:
        p["cl"] *= scale
        p["kg"] = p["tot"] * p["nos"] * p["bars"] * p["cl"] / 1000 * uw[p["dia"]]
    return dict(declared=declared, rows=parsed, columns=cols, length_scale=scale)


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
    return dict(project=project, notes=["from the site BBS workbook (row sums)"], elements=el, map={},
                marks={name: marks(s) for name, s in sheets.items()})


def mark_key(m: str | None) -> str:
    """Member mark for matching across workbooks: 'B-12 (230x600)' -> 'B12'."""
    m = re.sub(r"[\(\[\{].*", "", str(m or "")).upper()
    return re.sub(r"[^A-Z0-9]", "", m)


def marks(sheet: dict) -> dict[str, dict]:
    """{mark: {nos, kg, kg_each}} for one sheet: nos = the commonest member count of its rows."""
    agg: dict[str, dict] = {}
    for r in sheet["rows"]:
        k = mark_key(r["member"])
        if not k:
            continue
        a = agg.setdefault(k, dict(kg=0.0, tots=collections.Counter()))
        a["kg"] += r["kg"]
        a["tots"][r["tot"]] += 1
    out = {}
    for k, a in agg.items():
        nos = a["tots"].most_common(1)[0][0]
        out[k] = dict(nos=nos, kg=round(a["kg"], 1), kg_each=round(a["kg"] / nos, 1) if nos else None)
    return out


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
