"""Drawing Register report: every live drawing of a project and all its live revisions, as Excel or CSV.

One row per revision, drawings in number order and each drawing's newest revision first. Deleted
drawings and revisions are left out. Times are stored in UTC and printed in IST.

Excel: a heading block (project, when and by whom it was generated), the table with filters and
frozen headings, current revisions in bold, GFC / Advance Copy shaded, landscape A4 print setup
with the headings repeated on every page; a second "Summary" sheet with the counts.
CSV: the same columns plus the project name and code on every row, UTF-8 so Excel opens it cleanly.
"""
from __future__ import annotations

import csv
import io
import re
from collections import Counter
from datetime import datetime, timedelta

from fastapi import HTTPException
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from sqlalchemy.orm import Session

from app.db.models import Drawing, DrawingRevision, Project

IST = timedelta(hours=5, minutes=30)  # India has no daylight saving
ISSUE_LABELS = {"GFC": "GFC", "ADVANCE": "Advance Copy"}

BRAND = "0066CC"
HEADER_BG = "F1F3F6"
GRID = "E2E5EA"
GFC_FILL = "E3F1E6"
ADVANCE_FILL = "FDF0D5"

# (heading, width in Excel characters)
COLUMNS = [
    ("Drawing No.", 18),
    ("Drawing Name", 36),
    ("Discipline", 14),
    ("Drawing Created On", 22),
    ("Drawing Created By", 20),
    ("Revision", 9),
    ("Status", 12),
    ("Issue Type", 14),
    ("File Name", 32),
    ("Format", 8),
    ("File Size", 10),
    ("Uploaded By", 20),
    ("Upload Date", 13),
    ("Upload Time", 11),
    ("Remarks", 40),
]

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
CSV_MIME = "text/csv; charset=utf-8"


def _ist(dt: datetime | None) -> datetime | None:
    return dt + IST if dt else None


def _date(dt: datetime | None) -> str:
    return dt.strftime("%d %b %Y") if dt else ""


def _time(dt: datetime | None) -> str:
    return dt.strftime("%H:%M IST") if dt else ""


def _datetime(dt: datetime | None) -> str:
    return dt.strftime("%d %b %Y, %H:%M IST") if dt else ""


def _size(b: int | None) -> str:
    b = b or 0
    if b >= 1024 * 1024:
        return f"{b / (1024 * 1024):.1f} MB"
    if b >= 1024:
        return f"{round(b / 1024)} KB"
    return f"{b} B"


def build_report(db: Session, project_id: int, generated_by: str | None) -> dict:
    """Everything the report shows, ready to write as Excel or CSV."""
    project = db.get(Project, project_id)
    if not project:
        raise HTTPException(404, "Project not found")
    drawings = (db.query(Drawing)
                .filter(Drawing.project_id == project_id, Drawing.deleted_at.is_(None))
                .order_by(Drawing.number).all())
    revs: dict[int, list[DrawingRevision]] = {}
    if drawings:
        for r in (db.query(DrawingRevision)
                  .filter(DrawingRevision.drawing_id.in_([d.id for d in drawings]),
                          DrawingRevision.deleted_at.is_(None))):
            revs.setdefault(r.drawing_id, []).append(r)

    rows, current = [], []
    for d in drawings:
        d_revs = sorted(revs.get(d.id, []), key=lambda r: r.rev_no, reverse=True)
        for i, r in enumerate(d_revs):
            uploaded = _ist(r.uploaded_at)
            row = {
                "Drawing No.": d.number,
                "Drawing Name": d.title,
                "Discipline": d.discipline,
                "Drawing Created On": _datetime(_ist(d.created_at)),
                "Drawing Created By": d.created_by or "",
                "Revision": f"R{r.rev_no}",
                "Status": "Current" if i == 0 else "Superseded",
                "Issue Type": ISSUE_LABELS.get(r.issue_type, r.issue_type),
                "File Name": r.filename,
                "Format": r.fmt,
                "File Size": _size(r.size_bytes),
                "Uploaded By": r.uploaded_by or "",
                "Upload Date": _date(uploaded),
                "Upload Time": _time(uploaded),
                "Remarks": r.remarks or "",
                "_issue": r.issue_type,
                "_current": i == 0,
            }
            rows.append(row)
            if i == 0:
                current.append(row)

    summary = {
        "drawings": len(current),
        "revisions": len(rows),
        "current_gfc": sum(1 for r in current if r["_issue"] == "GFC"),
        "current_advance": sum(1 for r in current if r["_issue"] == "ADVANCE"),
        "by_discipline": sorted(Counter(r["Discipline"] for r in current).items()),
        "by_format": sorted(Counter(r["Format"] for r in current).items()),
    }
    return {
        "project": project,
        "generated_at": _ist(datetime.utcnow()),
        "generated_by": generated_by or "",
        "rows": rows,
        "summary": summary,
    }


def _filename(report: dict, ext: str) -> str:
    p = report["project"]
    label = re.sub(r"[^A-Za-z0-9-]+", "_", (p.code or p.name or "project")).strip("_") or "project"
    return f"Drawing_Register_{label}_{report['generated_at']:%Y%m%d_%H%M}.{ext}"


def to_csv(report: dict) -> tuple[bytes, str]:
    p = report["project"]
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\r\n")
    w.writerow(["Project", "Project Code"] + [c for c, _ in COLUMNS])
    for r in report["rows"]:
        w.writerow([p.name, p.code or ""] + [r[c] for c, _ in COLUMNS])
    # the byte-order mark tells Excel the file is UTF-8 (names with accents, the ₹ sign and so on)
    return ("﻿" + out.getvalue()).encode("utf-8"), _filename(report, "csv")


def to_xlsx(report: dict) -> tuple[bytes, str]:
    p, s = report["project"], report["summary"]
    wb = Workbook()
    ws = wb.active
    ws.title = "Drawing Register"

    thin = Side(style="thin", color=GRID)
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    last_col = get_column_letter(len(COLUMNS))

    ws["A1"] = "Global Buildestate — Drawing Register Report"
    ws["A1"].font = Font(bold=True, size=14, color=BRAND)
    ws["A2"] = p.name
    ws["A2"].font = Font(bold=True, size=12)
    details = [("Project code", p.code), ("Location", p.location), ("Client", p.client_name)]
    ws["A3"] = "   ·   ".join(f"{k}: {v}" for k, v in details if v) or ""
    ws["A4"] = f"Generated {_datetime(report['generated_at'])}" + (
        f" by {report['generated_by']}" if report["generated_by"] else "")
    ws["A5"] = (f"{s['drawings']} drawings · {s['revisions']} revisions · current: "
                f"{s['current_gfc']} GFC, {s['current_advance']} Advance Copy · deleted items not included")
    for cell in ("A3", "A4", "A5"):
        ws[cell].font = Font(size=10, color="555555")

    head_row = 7
    for col, (name, width) in enumerate(COLUMNS, 1):
        c = ws.cell(row=head_row, column=col, value=name)
        c.font = Font(bold=True, size=10, color="333333")
        c.fill = PatternFill("solid", fgColor=HEADER_BG)
        c.border = border
        c.alignment = Alignment(vertical="center", wrap_text=True)
        ws.column_dimensions[get_column_letter(col)].width = width
    ws.row_dimensions[head_row].height = 30

    wrap_cols = {"Drawing Name", "File Name", "Remarks"}
    issue_col = [n for n, _ in COLUMNS].index("Issue Type") + 1
    row_no = head_row
    for r in report["rows"]:
        row_no += 1
        for col, (name, _) in enumerate(COLUMNS, 1):
            c = ws.cell(row=row_no, column=col, value=r[name])
            c.border = border
            c.alignment = Alignment(vertical="top", wrap_text=name in wrap_cols)
            c.font = Font(size=10, bold=r["_current"])
        fill = ADVANCE_FILL if r["_issue"] == "ADVANCE" else GFC_FILL
        ws.cell(row=row_no, column=issue_col).fill = PatternFill("solid", fgColor=fill)

    if not report["rows"]:
        ws.cell(row=head_row + 1, column=1, value="No drawings in this project yet.").font = Font(
            italic=True, color="555555")

    ws.freeze_panes = ws.cell(row=head_row + 1, column=3)  # headings and drawing no./name stay visible
    if report["rows"]:
        ws.auto_filter.ref = f"A{head_row}:{last_col}{row_no}"

    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.print_title_rows = f"{head_row}:{head_row}"
    ws.print_options.horizontalCentered = True
    ws.page_margins.left = ws.page_margins.right = 0.4
    ws.oddFooter.left.text = f"{p.name} · Drawing Register"
    ws.oddFooter.right.text = "Page &P of &N"

    sm = wb.create_sheet("Summary")
    sm.column_dimensions["A"].width = 30
    sm.column_dimensions["B"].width = 14
    sm["A1"] = f"{p.name} — Drawing Register summary"
    sm["A1"].font = Font(bold=True, size=13, color=BRAND)
    sm["A2"] = f"Generated {_datetime(report['generated_at'])} · deleted items not included"
    sm["A2"].font = Font(size=10, color="555555")
    lines = [
        ("Totals", None),
        ("Drawings", s["drawings"]),
        ("Revisions (all, incl. superseded)", s["revisions"]),
        ("Current revision is GFC", s["current_gfc"]),
        ("Current revision is Advance Copy", s["current_advance"]),
        ("", None),
        ("Drawings by discipline", None),
        *s["by_discipline"],
        ("", None),
        ("Drawings by current format", None),
        *s["by_format"],
    ]
    for i, (label, value) in enumerate(lines, 4):
        a = sm.cell(row=i, column=1, value=label)
        if value is None and label:
            a.font = Font(bold=True)
            a.fill = PatternFill("solid", fgColor=HEADER_BG)
            sm.cell(row=i, column=2).fill = PatternFill("solid", fgColor=HEADER_BG)
        elif value is not None:
            sm.cell(row=i, column=2, value=value)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue(), _filename(report, "xlsx")
