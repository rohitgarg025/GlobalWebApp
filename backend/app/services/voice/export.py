"""A turn's task table as an Excel workbook or a CSV file."""
from __future__ import annotations

import csv
import io
import textwrap
from datetime import date

COLUMNS = ["task", "details", "assignee", "deadline", "deadline_said", "status", "progress_pct", "priority",
           "tradeoffs", "blockers", "dependencies", "said_at", "needs_review", "source_quote"]
HEADERS = {
    "task": "Task", "details": "Details", "assignee": "Assigned to", "deadline": "Deadline", "deadline_said": "Deadline (as said)",
    "status": "Status", "progress_pct": "Progress %", "priority": "Priority", "tradeoffs": "Tradeoffs",
    "blockers": "Blockers", "dependencies": "Depends on", "said_at": "Said at", "needs_review": "Needs review",
    "source_quote": "Source quote",
}
WIDTHS = {"task": 40, "details": 40, "assignee": 18, "deadline": 13, "deadline_said": 16, "status": 13, "progress_pct": 11,
          "priority": 10, "tradeoffs": 36, "blockers": 30, "dependencies": 22, "said_at": 9,
          "needs_review": 26, "source_quote": 50}
STATUS_FILL = {"done": "C6EFCE", "in progress": "FFEB9C", "blocked": "FFC7CE", "not started": "DDEBF7"}
BRAND = "0066CC"


def _cell(task: dict, col: str):
    v = task.get(col)
    if col == "needs_review":
        return "; ".join(v or []) or None
    if col == "status" and v:
        return v[:1].upper() + v[1:]
    if col == "priority" and v:
        return v.capitalize()
    return v


def to_csv(result: dict) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([HEADERS[c] for c in COLUMNS])
    for t in result.get("tasks", []):
        w.writerow([_cell(t, c) for c in COLUMNS])
    return buf.getvalue().encode("utf-8-sig")  # BOM so Excel shows Hindi names correctly


def to_xlsx(result: dict, transcript: str) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = "Tasks"
    head_fill, head_font = PatternFill("solid", fgColor=BRAND), Font(bold=True, color="FFFFFF")
    ws.append([HEADERS[c] for c in COLUMNS])
    for i, c in enumerate(COLUMNS, 1):
        cell = ws.cell(row=1, column=i)
        cell.fill, cell.font = head_fill, head_font
        cell.alignment = Alignment(vertical="center", wrap_text=True)
        ws.column_dimensions[get_column_letter(i)].width = WIDTHS[c]
    ws.row_dimensions[1].height = 30

    review_fill = PatternFill("solid", fgColor="FCE4D6")
    for t in result.get("tasks", []):
        ws.append([date.fromisoformat(t["deadline"]) if c == "deadline" and t.get("deadline") else _cell(t, c)
                   for c in COLUMNS])
        row = ws.max_row
        for i, c in enumerate(COLUMNS, 1):
            cell = ws.cell(row=row, column=i)
            cell.alignment = Alignment(vertical="top", wrap_text=True)
            if c == "deadline" and t.get("deadline"):
                cell.number_format = "DD-MMM-YYYY"
            elif c == "status" and t.get("status") in STATUS_FILL:
                cell.fill = PatternFill("solid", fgColor=STATUS_FILL[t["status"]])
            elif c == "needs_review" and t.get("needs_review"):
                cell.fill = review_fill
            elif c == "source_quote":
                cell.font = Font(italic=True, color="595959")
    ws.freeze_panes = "B2"
    ws.auto_filter.ref = ws.dimensions
    ws.page_setup.orientation = "landscape"
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.print_title_rows = "1:1"

    notes = wb.create_sheet("Decisions & questions")
    notes.append(["Type", "Item"])
    for cell in notes[1]:
        cell.fill, cell.font = head_fill, head_font
    for d in result.get("decisions", []):
        notes.append(["Decision", d])
    for q in result.get("open_questions", []):
        notes.append(["Open question", q])
    notes.column_dimensions["A"].width, notes.column_dimensions["B"].width = 16, 100

    tr = wb.create_sheet("Transcript")
    tr.column_dimensions["A"].width = 120
    for para in textwrap.wrap(transcript or "", 600) or [""]:
        tr.append([para])
        tr.cell(row=tr.max_row, column=1).alignment = Alignment(wrap_text=True, vertical="top")

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
