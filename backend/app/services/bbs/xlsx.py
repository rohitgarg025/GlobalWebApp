"""Excel export of an approved BBS run (IS 2502 schedule layout).

Every sheet carries the project, revision, approver, approval date and engine version, and
prints with the header repeated on each page.
"""
from __future__ import annotations

from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

HEAD = PatternFill("solid", fgColor="F1F3F6")
SUB = PatternFill("solid", fgColor="DCE6F2")
thin = Side(style="thin", color="B7BEC8")
BORDER = Border(left=thin, right=thin, top=thin, bottom=thin)
BOLD = Font(bold=True)
CENTER = Alignment(horizontal="center", vertical="center", wrap_text=True)

COLUMNS = [
    ("S.No", 6), ("Member", 12), ("Bar mark", 12), ("Description", 26), ("Shape code", 8),
    ("Dimensions (mm)", 26), ("Dia (mm)", 7), ("No. per member", 9), ("Members", 8), ("Total nos", 8),
    ("Cut length (mm)", 10), ("Total length (m)", 11), ("Unit wt (kg/m)", 9), ("Weight (kg)", 11),
]


def _meta_block(ws, meta: list[tuple[str, str]], title: str) -> int:
    ws["A1"] = title
    ws["A1"].font = Font(bold=True, size=14)
    for i, (k, v) in enumerate(meta, start=2):
        ws.cell(row=i, column=1, value=k).font = Font(color="555555", size=9)
        ws.cell(row=i, column=3, value=v).font = BOLD
    return len(meta) + 3


def _header(ws, row: int, cols) -> None:
    for c, (label, width) in enumerate(cols, start=1):
        cell = ws.cell(row=row, column=c, value=label)
        cell.font, cell.fill, cell.border, cell.alignment = BOLD, HEAD, BORDER, CENTER
        ws.column_dimensions[get_column_letter(c)].width = width
    ws.row_dimensions[row].height = 32
    ws.print_title_rows = f"1:{row}"
    ws.freeze_panes = ws.cell(row=row + 1, column=1)
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True


def _dims(params: dict) -> str:
    return ", ".join(f"{k}={v:g}" if isinstance(v, (int, float)) else f"{k}={v}" for k, v in params.items())


def build(*, project: dict, run: dict) -> tuple[bytes, str]:
    approved = (run.get("approved_at") or "")[:10]
    meta = [
        ("Project", f"{project['name']}" + (f" ({project['code']})" if project.get("code") else "")),
        ("BBS", run.get("title") or f"Run {run['id']}"),
        ("Revision", f"R{run['revision']}"),
        ("Approved by", run.get("approved_by") or ""),
        ("Approved on", approved),
        ("Engine version", run["engine_version"]),
        ("Standards", "IS 456:2000, IS 2502:1963, SP 34:1987, IS 13920, IS 1786:2008"),
    ]
    footer = (f"{project['name']} · BBS R{run['revision']} · approved by {run.get('approved_by') or ''} "
              f"on {approved} · engine {run['engine_version']}")
    wb = Workbook()

    ws = wb.active
    ws.title = "BBS"
    row = _meta_block(ws, meta, "Bar Bending Schedule")
    _header(ws, row, COLUMNS)
    ws.oddFooter.center.text = footer + " · page &P of &N"
    sno = 0
    groups: dict[str, list[dict]] = {}
    for b in run["bars"]:
        key = f"{b['floor_level']} {b['member_code']}".strip()
        groups.setdefault(key, []).append(b)
    for member, bars in groups.items():
        for b in bars:
            row += 1
            sno += 1
            vals = [sno, member, b["bar_mark"], b["description"], b["shape_code"], _dims(b["params"]),
                    b["dia_mm"], b["nos_per_member"], b["members"], b["nos"], b["cut_length_mm"],
                    b["total_length_m"], round(b["dia_mm"] ** 2 / 162, 3), b["weight_kg"]]
            for c, v in enumerate(vals, start=1):
                cell = ws.cell(row=row, column=c, value=v)
                cell.border = BORDER
                if c in (6, 4):
                    cell.alignment = Alignment(wrap_text=True, vertical="top")
        row += 1
        ws.cell(row=row, column=2, value=f"{member} total").font = BOLD
        cell = ws.cell(row=row, column=14, value=round(sum(b["weight_kg"] for b in bars), 2))
        cell.font = BOLD
        for c in range(1, len(COLUMNS) + 1):
            ws.cell(row=row, column=c).fill = SUB
            ws.cell(row=row, column=c).border = BORDER
    row += 2
    ws.cell(row=row, column=12, value="Total steel (kg)").font = BOLD
    ws.cell(row=row, column=14, value=run["totals"].get("total_kg")).font = BOLD

    ws2 = wb.create_sheet("Summary")
    row = _meta_block(ws2, meta, "Steel summary")
    _header(ws2, row, [("Dia (mm)", 10), ("Total length (m)", 16), ("Weight (kg)", 14), ("Weight (MT)", 12)])
    ws2.oddFooter.center.text = footer
    for d in run["totals"].get("by_dia", []):
        row += 1
        for c, v in enumerate([d["dia_mm"], d["length_m"], d["weight_kg"], round(d["weight_kg"] / 1000, 3)], 1):
            ws2.cell(row=row, column=c, value=v).border = BORDER
    row += 1
    ws2.cell(row=row, column=1, value="Total").font = BOLD
    ws2.cell(row=row, column=3, value=run["totals"].get("total_kg")).font = BOLD
    ws2.cell(row=row, column=4, value=run["totals"].get("total_mt")).font = BOLD
    row += 2
    ws2.cell(row=row, column=1, value="By member type").font = BOLD
    for t, kg in sorted((run["totals"].get("by_member_type") or {}).items()):
        row += 1
        ws2.cell(row=row, column=1, value=t.title())
        ws2.cell(row=row, column=3, value=kg)

    buf = BytesIO()
    wb.save(buf)
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in project["name"])[:40]
    return buf.getvalue(), f"BBS_{safe}_run{run['id']}_R{run['revision']}.xlsx"
