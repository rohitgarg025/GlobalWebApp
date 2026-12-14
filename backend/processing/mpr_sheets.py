"""The sheets the Monthly Progress Report adds around the four ERP report sheets:

    Summary            one page for the monthly review
    Monthly Progress   up to last month | this month | cumulative, from the previous MPR
    Schedule Progress  planned vs actual from the app's Project Schedule
    Hindrances         the month's entries from the app's Hindrance Register

Quantities, counts, dates and percentages only: no rates or amounts. The ERP report sheets
themselves are left exactly as they are. Everything here takes plain Python data, so it can be
built and tested without a database (see app/services/mpr_service.py for where it comes from).
"""
from datetime import date, datetime

import pandas as pd
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

SUMMARY_SHEET = "Summary"
MONTHLY_SHEET = "Monthly Progress"
SCHEDULE_SHEET = "Schedule Progress"
HINDRANCE_SHEET = "Hindrances"

EXCESS_LIMIT = 5.0  # Wastage % above this is counted as excess usage on the Summary
TOP_EXCESS = 10     # rows in the Summary's excess usage table

_HEADER_FILL = PatternFill(start_color="0066CC", end_color="0066CC", fill_type="solid")
_BAND_FILL = PatternFill(start_color="DCE6F2", end_color="DCE6F2", fill_type="solid")
_HEADER_FONT = Font(name="Arial", size=10, bold=True, color="FFFFFF")
_BAND_FONT = Font(name="Arial", size=10, bold=True, color="1F3864")
_SECTION_FONT = Font(name="Arial", size=12, bold=True, color="0066CC")
_LABEL_FONT = Font(name="Arial", size=10, bold=True)
_NOTE_FONT = Font(name="Arial", size=9, italic=True, color="555555")
_CENTER = Alignment(horizontal="center", vertical="center", wrap_text=True)
_WRAP = Alignment(vertical="top", wrap_text=True)
QTY_FORMAT = "#,##0.00"
PCT_FORMAT = "0.0"
DATE_FORMAT = "DD-MMM-YYYY"

# Quantities kept for each row so next month can subtract them (stored with the MPR).
LABOUR_KEY = ["Parent WBS Name", "Activity Name", "Item Desc", "Resource Unit"]
LABOUR_VALUES = {"est": "Est Qty", "dpr": "DPR Work Qty", "srn": "SRN Billed Qty"}
MATERIAL_KEY = ["Item Group", "Item Desc", "Resource Unit"]
MATERIAL_VALUES = {"est": "Est Qty", "actual": "Actual Qty", "received": "Stock Received Qty (B)",
                   "issued": "Stock Issue Qty (D)", "closing": "Closing Stock Qty (CG)"}


# ── Figures and month-on-month changes ───────────────────────────────────────

def _text(value):
    return "" if value is None or (isinstance(value, float) and pd.isna(value)) else str(value).strip()


def _num(value):
    v = pd.to_numeric(value, errors="coerce")
    return 0.0 if pd.isna(v) else float(v)


def _collect(df, key_cols, values):
    rows = {}
    for record in df.to_dict("records"):
        key = tuple(_text(record.get(c)) for c in key_cols)
        totals = rows.setdefault(key, {name: 0.0 for name in values})
        for name, col in values.items():
            totals[name] += _num(record.get(col))
    return [{"key": list(key), **totals} for key, totals in rows.items()]


def compute_figures(labour, material):
    """The cumulative quantities of this MPR, one entry per labour line and material item
    (duplicate rows are added together). Stored with the MPR for next month."""
    return {"labour": _collect(labour, LABOUR_KEY, LABOUR_VALUES),
            "material": _collect(material, MATERIAL_KEY, MATERIAL_VALUES)}


def month_changes(figures, previous_figures, kind):
    """Rows of `kind` ("labour" | "material") with, for each value, (up to last month, this
    month, cumulative). With no previous MPR the first two are None."""
    before = None
    if previous_figures is not None:
        before = {tuple(r["key"]): r for r in previous_figures.get(kind, [])}
    out = []
    for row in figures[kind]:
        prev = None if before is None else before.get(tuple(row["key"]), {})
        values = {}
        for name, cum in row.items():
            if name == "key":
                continue
            if prev is None:
                values[name] = (None, None, cum)
            else:
                last = float(prev.get(name, 0.0))
                values[name] = (last, round(cum - last, 3), cum)
        out.append({"key": row["key"], **values})
    return out


# ── Schedule helpers ─────────────────────────────────────────────────────────

def planned_percent(planned_start, planned_finish, as_of):
    """Straight-line planned % complete on `as_of`: 0 before the planned start, 100 from the
    planned finish, in proportion to the days in between."""
    if planned_start is None or planned_finish is None:
        return None
    if as_of < planned_start:
        return 0.0
    if as_of >= planned_finish:
        return 100.0
    total = (planned_finish - planned_start).days + 1
    return round(100.0 * ((as_of - planned_start).days + 1) / total, 1)


def schedule_rows(activities, month_end):
    """Adds planned %, progress this month, variance and status to each activity dict
    (keys: code, name, group, floor, planned_start, planned_finish, actual_start,
    actual_finish, pct_start, pct_end)."""
    rows = []
    for a in activities:
        planned = planned_percent(a.get("planned_start"), a.get("planned_finish"), month_end)
        start, end = a.get("pct_start") or 0.0, a.get("pct_end") or 0.0
        variance = None if planned is None else round(end - planned, 1)
        if end >= 100:
            status = "Completed"
        elif variance is not None and variance < 0:
            status = "Behind plan"
        elif end > 0:
            status = "On track"
        else:
            status = "Not started"
        rows.append({**a, "planned_pct": planned, "this_month": round(end - start, 1),
                     "variance": variance, "status": status})
    return rows


# ── Writing helpers ──────────────────────────────────────────────────────────

def _cell(ws, row, col, value, fmt=None, font=None, align=None):
    c = ws.cell(row=row, column=col, value=value)
    if fmt:
        c.number_format = fmt
    elif isinstance(value, (date, datetime)):
        c.number_format = DATE_FORMAT
    elif isinstance(value, float):
        c.number_format = QTY_FORMAT
    if font:
        c.font = font
    if align:
        c.alignment = align
    return c


def _header(ws, row, columns, bands=None):
    """Blue header row. `bands`: [(label, first_col, last_col)] drawn on a row above, with the
    columns outside any band merged down over both rows. Returns the first data row."""
    if not bands:
        for i, name in enumerate(columns, start=1):
            _cell(ws, row, i, name, font=_HEADER_FONT, align=_CENTER).fill = _HEADER_FILL
        return row + 1
    in_band = set()
    for label, first, last in bands:
        ws.merge_cells(start_row=row, start_column=first, end_row=row, end_column=last)
        _cell(ws, row, first, label, font=_BAND_FONT, align=_CENTER).fill = _BAND_FILL
        in_band.update(range(first, last + 1))
    for i, name in enumerate(columns, start=1):
        if i in in_band:
            _cell(ws, row + 1, i, name, font=_HEADER_FONT, align=_CENTER).fill = _HEADER_FILL
        else:
            ws.merge_cells(start_row=row, start_column=i, end_row=row + 1, end_column=i)
            _cell(ws, row, i, name, font=_HEADER_FONT, align=_CENTER).fill = _HEADER_FILL
    return row + 2


def _rows(ws, row, rows, formats=None):
    formats = formats or {}
    for values in rows:
        for i, v in enumerate(values, start=1):
            _cell(ws, row, i, v, fmt=formats.get(i) if v is not None else None)
        row += 1
    return row


def _widths(ws, widths):
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w


def _section(ws, row, text):
    _cell(ws, row, 1, text, font=_SECTION_FONT)
    return row + 1


def _note(ws, row, text):
    _cell(ws, row, 1, text, font=_NOTE_FONT)
    return row + 1


def _pairs(ws, row, pairs):
    for label, value in pairs:
        _cell(ws, row, 1, label, font=_LABEL_FONT)
        _cell(ws, row, 2, value, fmt="#,##0" if isinstance(value, int) else None)
        row += 1
    return row


# ── Monthly Progress ─────────────────────────────────────────────────────────

def compared_with(previous):
    if not previous:
        return ("No earlier MPR for this project in the app, so “Up to last month” and “This month” "
                "are blank. They fill in from the next MPR.")
    return (f"Compared with the MPR for {previous['month_label']} "
            f"(generated {previous['generated']}). This month = cumulative now − cumulative then.")


def write_monthly_progress(ws, start_row, figures, previous):
    prev_figures = previous["figures"] if previous else None
    row = _note(ws, start_row, compared_with(previous))
    row += 1

    row = _section(ws, row, "Labour (from the Labour Report)")
    cols = ["Parent WBS Name", "Activity Name", "Item Desc", "Unit", "Est Qty",
            "Up to last month", "This month", "Cumulative",
            "Up to last month", "This month", "Cumulative"]
    header_row = row
    row = _header(ws, row, cols, bands=[("DPR Work Qty", 6, 8), ("SRN Billed Qty", 9, 11)])
    data = []
    for r in month_changes(figures, prev_figures, "labour"):
        data.append(r["key"] + [r["est"][2], *r["dpr"], *r["srn"]])
    row = _rows(ws, row, data)
    ws.auto_filter.ref = f"A{header_row + 1}:K{max(row - 1, header_row + 1)}"
    ws.freeze_panes = ws.cell(row=header_row + 2, column=3)
    row += 2

    row = _section(ws, row, "Material (from the Material Reconciliation Report)")
    cols = ["Item Group", "Item Desc", "Unit", "Est Qty",
            "Up to last month", "This month", "Cumulative",
            "Up to last month", "This month", "Cumulative",
            "Up to last month", "This month", "Cumulative", "Closing Stock Qty (CG)"]
    row = _header(ws, row, cols, bands=[("Actual Qty (consumed)", 5, 7),
                                        ("Stock Received Qty (B)", 8, 10),
                                        ("Stock Issue Qty (D)", 11, 13)])
    data = []
    for r in month_changes(figures, prev_figures, "material"):
        data.append(r["key"] + [r["est"][2], *r["actual"], *r["received"], *r["issued"], r["closing"][2]])
    _rows(ws, row, data)
    _widths(ws, [24, 34, 34, 10, 14] + [14] * 9)


# ── Schedule Progress ────────────────────────────────────────────────────────

def write_schedule(ws, start_row, rows, linked, month_label):
    if not linked:
        _note(ws, start_row, "This MPR isn't linked to a project in the app, so there's no schedule.")
        return
    if not rows:
        _note(ws, start_row, f"No schedule activities are planned up to {month_label} or still open "
                             "in the app's Project Schedule for this project.")
        return
    row = _note(ws, start_row, "From the app's Project Schedule. Planned % is straight-line between "
                               "the planned start and finish. Actual % is the latest progress entry "
                               "up to the date. Variance = Actual % − Planned %, in percentage points.")
    row += 1
    cols = ["Code", "Activity", "Group", "Floor", "Planned Start", "Planned Finish",
            "Planned % by month end", "Actual Start", "Actual Finish", "% at start of month",
            "% at month end", "Progress this month (pts)", "Variance (pts)", "Status"]
    header_row = row
    row = _header(ws, row, cols)
    data = [[r["code"], r["name"], r.get("group"), r.get("floor"), r.get("planned_start"),
             r.get("planned_finish"), r["planned_pct"], r.get("actual_start"), r.get("actual_finish"),
             r.get("pct_start") or 0.0, r.get("pct_end") or 0.0, r["this_month"], r["variance"],
             r["status"]] for r in rows]
    pct = {i: PCT_FORMAT for i in (7, 10, 11, 12, 13)}
    row = _rows(ws, row, data, pct)
    ws.auto_filter.ref = f"A{header_row}:N{row - 1}"
    ws.freeze_panes = ws.cell(row=header_row + 1, column=3)
    _widths(ws, [10, 36, 22, 14, 13, 13, 12, 13, 13, 12, 12, 13, 11, 13])


# ── Hindrances ───────────────────────────────────────────────────────────────

def write_hindrances(ws, start_row, rows, linked, month_label):
    if not linked:
        _note(ws, start_row, "This MPR isn't linked to a project in the app, so there are no hindrances.")
        return
    if not rows:
        _note(ws, start_row, f"No hindrances in the app's Hindrance Register for this project "
                             f"during {month_label}.")
        return
    row = _note(ws, start_row, "From the app's Hindrance Register: raised in the month, or raised "
                               "earlier and still open or ending during the month.")
    row += 1
    cols = ["Raised On", "Type", "Activity", "Description", "Start Date", "End Date",
            "Delay (days)", "Status", "Remarks", "Raised By"]
    header_row = row
    row = _header(ws, row, cols)
    data = [[h.get("raised_on"), h.get("type"), h.get("activity"), h.get("description"),
             h.get("start_date"), h.get("end_date"), h.get("delay_days"), h.get("status"),
             h.get("remarks"), h.get("raised_by")] for h in rows]
    end = _rows(ws, row, data, {7: "0"})
    for r in range(row, end):
        for c in (3, 4, 9):
            ws.cell(row=r, column=c).alignment = _WRAP
    ws.auto_filter.ref = f"A{header_row}:J{end - 1}"
    ws.freeze_panes = ws.cell(row=header_row + 1, column=1)
    _widths(ws, [13, 18, 30, 50, 13, 13, 10, 10, 36, 18])


# ── Summary ──────────────────────────────────────────────────────────────────

def srn_counts(srn, month_start, month_end):
    """SRNs (distinct SRN No.) this month and to date, per contractor."""
    df = srn[srn["Particulars"].notna() & srn["Contractor Name"].notna()].copy()
    df["_date"] = pd.to_datetime(df["SRN Date"], errors="coerce", dayfirst=True)
    df["_srn"] = df["SRN No."].astype(str).str.strip()
    in_month = df[(df["_date"] >= month_start) & (df["_date"] <= month_end)]
    to_date = df.groupby("Contractor Name")["_srn"].nunique()
    this_month = in_month.groupby("Contractor Name")["_srn"].nunique()
    per_contractor = sorted(
        ((name, int(this_month.get(name, 0)), int(n)) for name, n in to_date.items()),
        key=lambda t: (-t[1], -t[2], str(t[0])))
    return {"this_month": int(in_month["_srn"].nunique()), "to_date": int(df["_srn"].nunique()),
            "contractors_this_month": int((this_month > 0).sum()), "per_contractor": per_contractor}


def write_summary(ws, start_row, ctx):
    """ctx keys: erp_project, app_project, month_label, previous, figures, material (DataFrame),
    not_in_stock, srn (from srn_counts), schedule (rows or None), hindrances (rows or None),
    month_start, month_end, unmatched, sheets [(name, description)]."""
    row = _section(ws, start_row, "About this report")
    row = _pairs(ws, row, [
        ("Project (ERP files)", ctx["erp_project"]),
        ("Project (app)", ctx["app_project"] or "Not linked"),
        ("Month", ctx["month_label"]),
    ])
    row = _note(ws, row, compared_with(ctx["previous"]))
    row += 1

    # Labour
    labour = month_changes(ctx["figures"], ctx["previous"]["figures"] if ctx["previous"] else None, "labour")
    est = [r["est"][2] for r in labour]
    dpr = [r["dpr"][2] for r in labour]
    pairs = [
        ("Labour lines (one labour item of one activity)", len(labour)),
        ("Not started (DPR Work Qty = 0)", sum(1 for d in dpr if d <= 0)),
        ("In progress", sum(1 for e, d in zip(est, dpr) if d > 0 and (e <= 0 or d < e))),
        ("Completed (DPR Work Qty ≥ Est Qty)", sum(1 for e, d in zip(est, dpr) if e > 0 and d >= e)),
    ]
    if ctx["previous"]:
        pairs.append(("Worked on this month (DPR Work Qty went up)",
                      sum(1 for r in labour if (r["dpr"][1] or 0) > 0)))
    row = _section(ws, row, "Labour (Labour Report)")
    row = _pairs(ws, row, pairs) + 1

    # Material
    mat = ctx["material"]
    theo = pd.to_numeric(mat["Theoritical Qty"], errors="coerce").fillna(0)
    actual = pd.to_numeric(mat["Actual Qty"], errors="coerce").fillna(0)
    wastage = pd.to_numeric(mat["Wastage %"], errors="coerce").fillna(0)
    excess = mat[(theo > 0) & (wastage > EXCESS_LIMIT)].assign(_w=wastage).sort_values("_w", ascending=False)
    row = _section(ws, row, "Material (Material Reconciliation Report)")
    row = _pairs(ws, row, [
        ("Material items", len(mat)),
        (f"Used more than theoretical by over {EXCESS_LIMIT:g}%", len(excess)),
        ("Used with no theoretical quantity", int(((theo <= 0) & (actual > 0)).sum())),
        ("Not in the Stock Report (stock columns show 0)", ctx["not_in_stock"]),
    ])
    if len(excess):
        row += 1
        row = _note(ws, row, f"Highest excess usage (top {TOP_EXCESS})")
        row = _header(ws, row, ["Item Group", "Item Desc", "Unit", "Theoritical Qty", "Actual Qty", "Wastage %"])
        data = [[r["Item Group"], r["Item Desc"], r["Resource Unit"], _num(r["Theoritical Qty"]),
                 _num(r["Actual Qty"]), _num(r["Wastage %"])] for _, r in excess.head(TOP_EXCESS).iterrows()]
        row = _rows(ws, row, data, {6: PCT_FORMAT})
    row += 1

    # Billing
    srn = ctx["srn"]
    row = _section(ws, row, "Billing (SRN Report)")
    row = _pairs(ws, row, [
        ("SRNs this month", srn["this_month"]),
        ("Contractors billed this month", srn["contractors_this_month"]),
        ("SRNs to date", srn["to_date"]),
    ])
    billed = [list(t) for t in srn["per_contractor"] if t[1] > 0]
    if billed:
        row += 1
        row = _header(ws, row, ["Contractor billed this month", "SRNs this month", "SRNs to date"])
        row = _rows(ws, row, billed, {2: "0", 3: "0"})
    row += 1

    # Schedule
    row = _section(ws, row, "Schedule (app Project Schedule)")
    sched = ctx["schedule"]
    if sched is None:
        row = _note(ws, row, "Not linked to a project in the app.")
    elif not sched:
        row = _note(ws, row, "No schedule activities for this month.")
    else:
        due = [r for r in sched if r.get("planned_finish") and r["planned_finish"] <= ctx["month_end"]]
        row = _pairs(ws, row, [
            ("Activities on the Schedule Progress sheet", len(sched)),
            ("Planned to finish by month end", len(due)),
            ("… of which completed", sum(1 for r in due if r["status"] == "Completed")),
            ("Behind plan", sum(1 for r in sched if r["status"] == "Behind plan")),
            ("Progressed this month", sum(1 for r in sched if r["this_month"] > 0)),
        ])
    row += 1

    # Hindrances
    row = _section(ws, row, "Hindrances (app Hindrance Register)")
    hind = ctx["hindrances"]
    if hind is None:
        row = _note(ws, row, "Not linked to a project in the app.")
    else:
        start, end = ctx["month_start"], ctx["month_end"]
        row = _pairs(ws, row, [
            ("Hindrances on the Hindrances sheet", len(hind)),
            ("Raised this month", sum(1 for h in hind if h.get("raised_on") and start <= h["raised_on"] <= end)),
            ("Open", sum(1 for h in hind if h.get("status") == "open")),
            ("Delay days (sum)", int(sum(h.get("delay_days") or 0 for h in hind))),
        ])
    row += 1

    if ctx["unmatched"]:
        row = _section(ws, row, "Needs attention")
        row = _pairs(ws, row, [("Reconciliation rows left out (see Unmatched Rows)", ctx["unmatched"])]) + 1

    row = _section(ws, row, "Sheets in this report")
    for name, description in ctx["sheets"]:
        _cell(ws, row, 1, name, font=_LABEL_FONT)
        _cell(ws, row, 2, description)
        row += 1
    _widths(ws, [48, 44, 12, 16, 14, 12])
