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
    "dia": ("DIA", "DIA OF BAR", "DIA OF BARS", "DIAMETER", "BAR DIA", "BAR DIAMETER", "\u03a6", "\u00d8"),
    "desc": ("DESCRIPTION", "DESC", "BAR DESCRIPTION", "PARTICULARS", "BAR TYPE", "BAR MARK", "TYPE OF BAR"),
    "item": ("ITEM", "MEMBER", "MEMBER MARK", "MARK", "ELEMENT", "BEAM NO", "BEAM MARK", "LOCATION", "MEMBER NAME"),
    "nos": ("NOS", "NO", "NUMBER", "MULTIPLIER"),
    "serial": ("S NO", "SR NO", "SL NO", "S N", "SNO", "SR"),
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
    for join in (False, True):          # one-row headers first: a title row joined to the header hides it
        for i, r in enumerate(rows[:30]):
            heads = [_norm_head(c) for c in r]
            if join:
                if i + 1 >= len(rows):
                    break
                nxt = [_norm_head(c) for c in rows[i + 1]] + [""] * len(heads)
                heads = [(a + " " + b).strip() for a, b in zip(heads, nxt)]
            cols, unit = {}, {}
            for j, h in enumerate(heads):
                f = _field(h) if h else None
                if f and (f[0] not in cols or (f[0] == "cl" and f[1] and not unit["cl"])):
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
            if "item" not in cols and "desc" not in cols and cols.get("serial") == 0:
                cols["label"] = 0       # Radisson: member names on their own rows, bar descriptions under them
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
    total_row = None            # (sheet row, column) of the sheet's own total, to check what its formula sums
    # per-dia columns ("8mm", "10 MM") in the header or the row under it: the sheet's own totals and unit weights
    dia_cols = {}
    for r in rows[max(0, hdr - 1):hdr + 2]:
        for j, c in enumerate(r):
            m = re.fullmatch(r"\s*(\d{1,2})\s*MM\s*", str(c or ""), re.I)
            if m and int(m.group(1)) in DIAS and j > cols["cl"]:
                dia_cols[j] = int(m.group(1))
    if dia_cols:
        for r in rows[hdr + 1:]:
            lab = " ".join(str(c) for c in r[:3] if isinstance(c, str)).upper()
            if "UNIT WEIGHT" in lab:
                own = {d: _num(r[j]) for j, d in dia_cols.items() if j < len(r) and _num(r[j])}
                if own:
                    uw = {**uw, **own}
            elif re.search(r"TOTAL WEIGHT IN K", lab):
                declared = {d: _num(r[j]) for j, d in dia_cols.items() if j < len(r) and _num(r[j])}
                total_row = (rows.index(r) + 1, min(dia_cols))
    for r in rows[:hdr]:
        if not declared and any(isinstance(c, str) and ("WEGHT" in c.upper() or "WEIGHT" in c.upper()) for c in r):
            for k, d in enumerate(DIAS):
                j = cols["cl"] + 1 + k
                v = _num(r[j]) if j < len(r) else None
                if v:
                    declared[d] = v

    def get(r, f):
        j = cols.get(f)
        return r[j] if j is not None and j < len(r) else None

    parsed = []
    heads: list[tuple[int, str]] = []      # (row, member) for every member-name row
    member = None
    for i, r in enumerate(rows[hdr + 1:], start=hdr + 2):
        dia, cl, bars = _num(get(r, "dia")), _num(get(r, "cl")), _num(get(r, "bars"))
        lab = get(r, "label")
        it = get(r, "item") if "label" not in cols else (lab if not dia else None)
        if isinstance(it, str) and it.strip() and not _num(it):
            member = re.sub(r"\s+", " ", it.strip())
            heads.append((i, member))
        if not dia or int(dia) != dia or int(dia) not in uw or cl is None or bars is None:
            continue
        desc = get(r, "desc") if "label" not in cols else lab
        parsed.append(dict(row=i, member=member, desc=desc.strip() if isinstance(desc, str) else desc,
                           block=len(heads), tot=_num(get(r, "tot")) or 1, nos=_num(get(r, "nos")) or 1, bars=bars, dia=int(dia), cl=cl))
    if scale == 1.0 and parsed:
        cls = sorted(p["cl"] for p in parsed if p["cl"] > 0)
        if cls and cls[len(cls) // 2] < 30:          # a median cut length under 30 is in metres
            scale = 1000.0
    for p in parsed:
        p["cl"] *= scale
        p["kg"] = p["tot"] * p["nos"] * p["bars"] * p["cl"] / 1000 * uw[p["dia"]]
    return dict(declared=declared, rows=parsed, columns=cols, length_scale=scale, unit_weights=uw, heads=heads,
                total_row=total_row)


_SUM = re.compile(r"SUM\(\$?[A-Z]+\$?(\d+):\$?[A-Z]+\$?(\d+)\)", re.I)
MAIN_BAR = re.compile(r"\b(MS|M S|THRU|THROUGH|MAIN|CONT|CONTINUOUS)\b", re.I)
NOT_STRAIGHT = re.compile(r"RING|STIRRUP|LINK|TIE|CHAIR|PIN|SPACER", re.I)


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
    # what the sheet's own total formula sums (a SUM range that stops short leaves rows out of the total)
    need = {n: s["total_row"] for n, s in res.items() if s.get("total_row")}
    if need:
        wbf = openpyxl.load_workbook(path, read_only=True)
        for n, (r, c) in need.items():
            f = next(wbf[n].iter_rows(min_row=r, max_row=r, min_col=c + 1, max_col=c + 1, values_only=True))[0]
            # the weight row multiplies the length row above it; follow one reference back to the SUM
            for _ in range(3):
                m = _SUM.search(str(f or ""))
                if m:
                    res[n]["total_sums_rows"] = (int(m.group(1)), int(m.group(2)))
                    break
                ref = re.search(r"\b[A-Z]+(\d+)\b", str(f or "")[1:])
                if not ref:
                    break
                f = next(wbf[n].iter_rows(min_row=int(ref.group(1)), max_row=int(ref.group(1)), min_col=c + 1,
                                          max_col=c + 1, values_only=True))[0]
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
        span = s.get("total_sums_rows")
        if span:
            out_rows = [r for r in rows if not span[0] <= r["row"] <= span[1]]
            if out_rows:
                t = sum(r["kg"] for r in out_rows) / 1000
                out.append(dict(sheet=name, check="total range", tonnes=round(t, 2),
                                text=f"the sheet's total sums rows {span[0]}-{span[1]} only: {len(out_rows)} bar rows "
                                     f"({out_rows[0]['row']}-{out_rows[-1]['row']}, {t:.2f} t) are left out of it"))
        # a beam's through bars run past its extra bars: a through bar under half the longest extra is a slip
        short_main = []
        for blk in {r.get("block") for r in rows}:
            br = [r for r in rows if r.get("block") == blk]
            if not any(NOT_STRAIGHT.search(str(r["desc"] or "")) for r in br):
                continue
            extra = max((r["cl"] for r in br if re.search(r"EXTRA|EXT\b", str(r["desc"] or ""), re.I)), default=0)
            short_main += [(r["member"], r) for r in br if MAIN_BAR.search(str(r["desc"] or "")) and r["cl"] < 0.5 * extra]
        if short_main:
            out.append(dict(sheet=name, check="short main", tonnes=0,
                            text=f"{len(short_main)} through bar row(s) shorter than half the member's longest extra bar, e.g. "
                                 + ", ".join(f"{m} row {r['row']} ({r['cl']:.0f} mm)" for m, r in short_main[:3])))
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


_MARK = re.compile(r"(?<![A-Z0-9])([A-Z]{1,3})\s*-?\s*(\d+[A-Z]{0,2})(?![A-Z0-9])")


def mark_key(m: str | None) -> str:
    """Member mark for matching across workbooks, or '' for a heading: 'B-12 (230x600)' -> 'B12',
    'Slab No (S5)' -> 'S5', 'F-2 AT C-1' -> 'F2', 'S.B-3' -> 'SB3', 'HORIZONTAL BEAMS' -> ''."""
    t = re.sub(r"[\(\[\{].*?[\)\]\}]", " ", str(m or "").upper().replace(".", ""))
    hit = _MARK.search(t) or _MARK.search(str(m or "").upper().replace(".", ""))
    return hit.group(1) + hit.group(2) if hit else ""


def marks(sheet: dict) -> dict[str, dict]:
    """{mark: {nos, kg, kg_each}} for one sheet. nos adds up the blocks of a mark, each counted by its commonest
    member count: GBPL writes a mark once with TOTAL ITEM, Radisson writes one block per member."""
    agg: dict[str, dict] = {}
    for r in sheet["rows"]:
        k = mark_key(r["member"])
        if not k:
            continue
        a = agg.setdefault(k, dict(kg=0.0, blocks=collections.defaultdict(collections.Counter)))
        a["kg"] += r["kg"]
        a["blocks"][r.get("block", 0)][r["tot"]] += 1
    out = {}
    for k, a in agg.items():
        nos = sum(c.most_common(1)[0][0] for c in a["blocks"].values())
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
