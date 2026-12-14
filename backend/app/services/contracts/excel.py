"""The Excel file of a contract extraction: "Extracted fields" (Field / Value / Status / Page / Quote / Notes)
and "About". .xlsx opens well in Files / Numbers / Excel on an iPhone."""
from __future__ import annotations

import time
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .fields import FIELDS

HEADER_FILL = PatternFill("solid", fgColor="1F4E78")
STATUS_FILL = {"Verified": "E8F5E9", "Please check": "FFF4E0", "Not found": "F2F2F2"}


def status_of(r: dict) -> str:
    if r.get("status") == "Not found":
        return "Not found"
    return "Verified" if r.get("quote_verified") and not r.get("needs_review") else "Please check"


def _header(ws, widths):
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = HEADER_FILL
        c.alignment = Alignment(wrap_text=True, vertical="center")
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "B2"


def _wrap_row(ws):
    for c in ws[ws.max_row]:
        c.alignment = Alignment(wrap_text=True, vertical="top")


def _value(r: dict) -> str:
    v = r.get("value")
    v = "\n".join(v) if isinstance(v, list) else str(v if v is not None else "")
    return v.replace("; ", "\n")      # multi-part answers on separate lines, easier to read on a phone


def fields_xlsx(out_path: Path, file_name: str, engine_note: str, fields: list[dict],
                timings: dict | None = None, pages: int | None = None) -> Path:
    wb = Workbook()
    ws = wb.active
    ws.title = "Extracted fields"
    ws.append(["Field", "Value", "Status", "Page", "Quote from the document", "Notes"])
    order = {f["name"]: i for i, f in enumerate(FIELDS)}
    for r in sorted(fields, key=lambda x: order.get(x.get("field_name"), 999)):
        st = status_of(r)
        ws.append([r.get("label") or r.get("field_name"),
                   _value(r) if st != "Not found" else "Not found", st, r.get("source_page") or "",
                   (r.get("exact_quote") or "") if st != "Not found" else "",
                   "; ".join(r.get("review_reasons") or []) if st == "Please check" else ""])
        _wrap_row(ws)
        ws.cell(ws.max_row, 3).fill = PatternFill("solid", fgColor=STATUS_FILL[st])
    _header(ws, [26, 45, 13, 6, 60, 35])
    ws.auto_filter.ref = f"A1:F{ws.max_row}"

    about = wb.create_sheet("About")
    n_ok = sum(status_of(r) == "Verified" for r in fields)
    n_chk = sum(status_of(r) == "Please check" for r in fields)
    for row in [["Document", file_name], ["Pages", pages or ""], ["Read by", engine_note],
                ["Processed", time.strftime("%d %b %Y, %H:%M")],
                ["Processing time (s)", (timings or {}).get("total_s") or ""],
                ["Fields", len(fields)], ["Verified", n_ok], ["Please check", n_chk],
                ["Not found", len(fields) - n_ok - n_chk], [],
                ["Verified", "The quote was found word for word in the document."],
                ["Please check", "An answer was found but needs a human check (see Notes)."],
                ["Not found", "The document does not state this, or it could not be located."]]:
        about.append(row)
    about.column_dimensions["A"].width = 22
    about.column_dimensions["B"].width = 70
    for r_ in about.iter_rows():
        for c in r_:
            c.alignment = Alignment(wrap_text=True, vertical="top")
    for c in about["A"]:
        c.font = Font(bold=True)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out_path)
    return out_path
