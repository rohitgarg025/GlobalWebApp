"""Write the BBS in the Global Buildestate site format (same columns, yellow member rows,
weights as live formulas)."""
from __future__ import annotations

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .conventions import Conventions
from .models import BBSResult

F = "Calibri"
_thin = Side(style="thin", color="000000")
BOX = Border(left=_thin, right=_thin, top=_thin, bottom=_thin)
YEL = PatternFill("solid", fgColor="FFFF00")
HDR = PatternFill("solid", fgColor="D9D9D9")
SEC = PatternFill("solid", fgColor="DDEBF7")
TOT = PatternFill("solid", fgColor="FCE4D6")
SRC_FILL = {"IS": PatternFill("solid", fgColor="FFE699"), "assumption": PatternFill("solid", fgColor="F8CBAD")}
SRC_NAME = {"drawing": "Drawing", "IS": "Indian Standard", "assumption": "Assumption"}
DIAS = [8, 10, 12, 16, 20, 25, 32, 40]
HEAD = ["S.No.", "Item", "Discription", "Dimensions", "Nos. of members", "Nos.", "Nos. of Bar", "Dia", "Cut Length",
        "8MM", "10MM", "12MM", "16MM", "20MM", "25MM", "32MM", "40MM", "TOTAL", "Remark"]
WID = [6, 16, 36, 14, 9, 6, 8, 6, 10, 9, 9, 9, 9, 9, 9, 9, 9, 10, 44, 16, 60]
SHEETS = [("beam", "Beam Steel", "BEAM - STEEL BAR BENDING SCHEDULE"),
          ("slab", "Slab Steel", "SLAB - STEEL BAR BENDING SCHEDULE"),
          ("column", "Column Steel", "COLUMN - STEEL BAR BENDING SCHEDULE"),
          ("raft", "Raft Steel", "RAFT - STEEL BAR BENDING SCHEDULE"),
          ("pedestal", "Pedestal Steel", "PEDESTAL - STEEL BAR BENDING SCHEDULE"),
          ("chair", "Chair Steel", "CHAIRS - STEEL BAR BENDING SCHEDULE"),
          ("footing", "Footing Steel", "FOOTING - STEEL BAR BENDING SCHEDULE"),
          ("wall", "Wall Steel", "PIT / STP WALL - STEEL BAR BENDING SCHEDULE"),
          ("other", "Other Members", "OTHER MEMBERS - STEEL BAR BENDING SCHEDULE")]


def _c(ws, r, c, v, bold=False, fill=None, al="center", fmt=None, wrap=False, size=10):
    x = ws.cell(r, c, v)
    x.font = Font(name=F, size=size, bold=bold)
    x.border = BOX
    x.alignment = Alignment(horizontal=al, vertical="center", wrap_text=wrap)
    if fill:
        x.fill = fill
    if fmt:
        x.number_format = fmt
    return x


def _title(ws, project: str, company: str, sub: str, ncol: int):
    for r, t, sz in ((1, f"  {company}", 12), (2, f"PROJECT NAME - {project}", 11), (3, sub, 11)):
        ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=ncol)
        c = ws.cell(r, 1, t)
        c.font = Font(name=F, size=sz, bold=True)
        c.alignment = Alignment(horizontal="center")


def write_xlsx(res: BBSResult, conv: Conventions, path: str, subtitle: str = "") -> str:
    wb = Workbook()
    wb.remove(wb.active)
    summ = wb.create_sheet("Summary")
    totals = {}
    by_src: dict[str, float] = {}
    for element, name, head in SHEETS:
        mems = [m_ for m_ in res.members if m_.element == element]
        if not mems:
            continue
        ws = wb.create_sheet(name)
        for i, w in enumerate(WID, 1):
            ws.column_dimensions[get_column_letter(i)].width = w
        _title(ws, res.project, res.company, f"{head}{(' - ' + subtitle) if subtitle else ''}", 19)
        for i, h in enumerate(HEAD + ["Source", "Basis (drawing > IS > assumption)"], 1):
            _c(ws, 4, i, h, bold=True, fill=HDR, wrap=True)
        ws.row_dimensions[4].height = 27
        ws.freeze_panes = "A5"
        r = 5
        first, prev = r, None
        for mem in mems:
            _c(ws, r, 1, 1 if prev is None else f"=A{prev}+1", fill=YEL)
            _c(ws, r, 2, mem.item, bold=True, fill=YEL, al="left", wrap=True)
            _c(ws, r, 3, mem.description, fill=YEL, al="left", wrap=True)
            _c(ws, r, 4, mem.dims, fill=YEL)
            for c in range(5, 19):
                _c(ws, r, c, None, fill=YEL)
            _c(ws, r, 19, (mem.remark + (f" [{mem.sheet_id}]" if mem.sheet_id else "")).strip(), fill=YEL, al="left", wrap=True)
            prev = r
            r += 1
            for row in mem.rows:
                _c(ws, r, 1, None)
                _c(ws, r, 2, None)
                _c(ws, r, 3, row.desc, al="left")
                _c(ws, r, 4, row.dim)
                _c(ws, r, 5, row.nos_members)
                _c(ws, r, 6, row.nos)
                _c(ws, r, 7, row.nbar)
                _c(ws, r, 8, row.dia)
                _c(ws, r, 9, f"=ROUND({row.cut_formula},3)" if row.cut_formula else row.cut_m, fmt="0.000")
                for k, d in enumerate(DIAS):
                    _c(ws, r, 10 + k, f'=IF(H{r}={d},(E{r}*F{r}*G{r}*I{r}*{conv.unit_weight(d)}),"-")', fmt="0.00")
                _c(ws, r, 18, f"=SUM(J{r}:Q{r})", fmt="0.00")
                _c(ws, r, 19, row.remark, al="left")
                _c(ws, r, 20, SRC_NAME[row.source], fill=SRC_FILL.get(row.source))
                _c(ws, r, 21, row.basis, al="left", wrap=False)
                by_src[row.source] = by_src.get(row.source, 0.0) + row.kg(conv)
                r += 1
        ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=9)
        _c(ws, r, 1, f"Total {name} ( In KG)", bold=True, fill=TOT)
        for c in range(2, 10):
            _c(ws, r, c, None, fill=TOT)
        for k in range(8):
            L = get_column_letter(10 + k)
            _c(ws, r, 10 + k, f"=SUM({L}{first}:{L}{r - 1})", bold=True, fill=TOT, fmt="#,##0.00")
        _c(ws, r, 18, f"=SUM(J{r}:Q{r})", bold=True, fill=TOT, fmt="#,##0.00")
        _c(ws, r, 19, None, fill=TOT)
        ws.page_setup.orientation = "landscape"
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.page_setup.fitToHeight = 0
        totals[name] = r

    # ---------------- summary
    s = summ
    for i, w in enumerate([30] + [11] * 8 + [13, 12], 1):
        s.column_dimensions[get_column_letter(i)].width = w
    _title(s, res.project, res.company, f"STEEL SUMMARY{(' - ' + subtitle) if subtitle else ''}", 11)
    hd = ["Element"] + [f"{d}MM" for d in DIAS] + ["TOTAL (KG)", "TOTAL (MT)"]
    for i, h in enumerate(hd, 1):
        _c(s, 5, i, h, bold=True, fill=HDR)
    r = 6
    for name, tr in totals.items():
        _c(s, r, 1, name, al="left", bold=True)
        for j in range(8):
            _c(s, r, 2 + j, f"='{name}'!{get_column_letter(10 + j)}{tr}", fmt="#,##0")
        _c(s, r, 10, f"=SUM(B{r}:I{r})", fmt="#,##0", bold=True)
        _c(s, r, 11, f"=J{r}/1000", fmt="0.000", bold=True)
        r += 1
    if totals:
        _c(s, r, 1, "GRAND TOTAL", bold=True, fill=TOT, al="left")
        for j in range(2, 12):
            L = get_column_letter(j)
            _c(s, r, j, f"=SUM({L}6:{L}{r - 1})", bold=True, fill=TOT, fmt="0.000" if j == 11 else "#,##0")
        r += 1
        if conv.wastage_pct:
            gt = r - 1
            _c(s, r, 1, f"{conv.wastage_pct:g}% EXTRA", bold=True, al="left")
            for j in range(2, 12):
                L = get_column_letter(j)
                _c(s, r, j, f"={L}{gt}*{conv.wastage_pct / 100:g}", fmt="0.000" if j == 11 else "#,##0")
            r += 1
            _c(s, r, 1, f"TOTAL WITH {conv.wastage_pct:g}% EXTRA", bold=True, fill=TOT, al="left")
            for j in range(2, 12):
                L = get_column_letter(j)
                _c(s, r, j, f"={L}{gt}+{L}{r - 1}", bold=True, fill=TOT, fmt="0.000" if j == 11 else "#,##0")
            r += 1
    if by_src:
        r += 1
        _c(s, r, 1, "STEEL BY SOURCE OF VALUES", bold=True, fill=HDR, al="left")
        _c(s, r, 10, "KG", bold=True, fill=HDR)
        _c(s, r, 11, "%", bold=True, fill=HDR)
        tot_src = sum(by_src.values()) or 1.0
        for k_ in ("drawing", "IS", "assumption"):
            r += 1
            _c(s, r, 1, {"drawing": "Drawing", "IS": "Indian Standard (drawing silent)",
                         "assumption": "Assumption (drawing and IS silent)"}[k_], al="left", fill=SRC_FILL.get(k_))
            _c(s, r, 10, round(by_src.get(k_, 0.0), 1), fmt="#,##0")
            _c(s, r, 11, round(100 * by_src.get(k_, 0.0) / tot_src, 1), fmt="0.0")
        r += 1
    notes = ["Order of precedence for every value: the drawing, then Indian Standards (IS 456, SP 34), then an assumption. "
             "Rows taking any value from IS or an assumption are coloured and say which value on the right.",
             "Prepared automatically from the DXF (drawing read by Claude, quantities computed by code).",
             f"Conventions: {conv.name}. Unit weights: " + ", ".join(f"{d}={conv.unit_weight(d)}" for d in DIAS[:7]) + " kg/m.",
             "Check every item on 'Review Items' before cutting. Sheets used are listed on 'Sheets'."]
    if res.usage:
        notes.append(f"Claude usage: {res.usage.get('calls', 0)} calls, est. USD {res.usage.get('est_cost_usd', 0)}")
    for i, t in enumerate(notes):
        c = s.cell(r + 2 + i, 1, t)
        c.font = Font(name=F, size=10)

    # ---------------- review + sheets
    rv = wb.create_sheet("Review Items")
    for col, w in zip("ABCDE", (6, 10, 12, 110, 10)):
        rv.column_dimensions[col].width = w
    for i, h in enumerate(["No.", "Element", "Type", "Item to check / assumption", "Sheet"], 1):
        _c(rv, 1, i, h, bold=True, fill=HDR)
    for k, it in enumerate(res.review, 1):
        _c(rv, k + 1, 1, k)
        _c(rv, k + 1, 2, it.element, al="left")
        _c(rv, k + 1, 3, it.severity, al="left")
        _c(rv, k + 1, 4, it.text, al="left", wrap=True)
        _c(rv, k + 1, 5, it.ref)
    # ---------------- coverage: every bar callout taken off or listed
    cv = wb.create_sheet("Coverage")
    for col, w in zip("ABCDEFGH", (8, 18, 44, 26, 10, 10, 12, 60)):
        cv.column_dimensions[col].width = w
    for i, h in enumerate(["Sheet", "Kind", "Title", "Read by", "Callouts", "Taken off", "Not taken off", "Note"], 1):
        _c(cv, 1, i, h, bold=True, fill=HDR)
    r = 2
    for row in res.coverage:
        for i, v in enumerate([row["sheet"], row["kind"], row["title"], row["reader"], row["callouts"], row["matched"],
                               len(row["missed"]), row["note"]], 1):
            _c(cv, r, i, v, al="left", fill=(TOT if row["missed"] else None))
        r += 1
    r += 1
    _c(cv, r, 1, "Bar callouts not taken off", bold=True, fill=HDR, al="left")
    cv.merge_cells(start_row=r, start_column=1, end_row=r, end_column=4)
    r += 1
    for i, h in enumerate(["Sheet", "Callout", "Nearest detail title", "x", "y"], 1):
        _c(cv, r, i, h, bold=True, fill=HDR)
    r += 1
    for row in res.coverage:
        for text, title, x, y in row["missed"]:
            for i, v in enumerate([row["sheet"], text, title, round(x), round(y)], 1):
                _c(cv, r, i, v, al="left")
            r += 1

    sh = wb.create_sheet("Sheets")
    for col, w in zip("ABCDEFGH", (6, 16, 60, 30, 6, 12, 14, 14)):
        sh.column_dimensions[col].width = w
    for i, h in enumerate(["ID", "Kind", "Title", "Drawing no.", "Rev", "Date", "Used", "Superseded by"], 1):
        _c(sh, 1, i, h, bold=True, fill=HDR)
    used = {m_.sheet_id for m_ in res.members}
    for k, si in enumerate(res.sheets, 2):
        for i, v in enumerate([si.id, si.kind, si.title, si.drawing_no, si.revision, si.date,
                               "yes" if si.id in used else "", si.superseded_by or ""], 1):
            _c(sh, k, i, v, al="left")
    wb.save(path)
    return path
