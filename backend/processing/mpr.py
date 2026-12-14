"""Monthly Progress Report (MPR).

One workbook for one project and month, built from four ERP exports:

    slot 1  Resource Reconciliation  ─┐
    slot 2  Resource Requirement     ─┼─ Labour, Material Reconciliation and
    slot 3  Stock Report             ─┘  Theoretical Consumption sheets (quantities only)
    slot 4  SRN Report               ─── Bill Master sheet (keeps rates and amounts)

Every input is checked before anything is built. All problems are collected and
raised together as MPRValidationError, so the user can fix them in one go.
Reconciliation rows with no match in the Requirement don't block the report: they
are listed on an extra "Unmatched Rows" sheet and returned as a warning.
"""
import os
import re
from datetime import datetime
from io import BytesIO

import pandas as pd
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from processing import mpr_sheets as extra
from processing.main import (
    _parse_srn_export,
    prepare_labour_data,
    prepare_material_data,
    prepare_theoretical_data,
    write_bill_master_sheet,
    write_theoretical_summary,
)

MPR_REPORT = "Monthly Progress Report"

# Requirement Activity Codes that must also appear in the Reconciliation (check 5).
REQUIREMENT_MATCH_THRESHOLD = 0.9
# Rows above the table that are searched for the header row of each export.
HEADER_SEARCH_ROWS = 15
# How many examples an error message lists before saying "and N more".
MAX_EXAMPLES = 10

GENERAL = 0  # error not tied to one slot

FILE_TYPES = {
    "recon": {
        "label": "Resource Reconciliation",
        # Columns only this export has: used to recognise it (check 2).
        "signature": ["Parent WBS Name", "Theoritical Qty", "Actual Qty", "Difference Amt"],
        # Everything the MPR reads from it.
        "required": ["Project Name", "Parent WBS Name", "Activity Code", "Activity Name",
                     "Activity Unit", "Total Qty", "Item Group", "Item Desc", "Resource Unit",
                     "Est Qty", "Theoritical Qty", "Actual Qty", "Difference Qty"],
        "numeric": ["Total Qty", "Est Qty", "Theoritical Qty", "Actual Qty", "Difference Qty"],
    },
    "req": {
        "label": "Resource Requirement",
        "signature": ["Resource Type", "Resource Name", "Percent"],
        "required": ["Activity Code", "Activity Name", "Resource Type", "Resource Name"],
        "numeric": [],
    },
    "stock": {
        "label": "Stock Report",
        "signature": ["Opening Stock Qty (A)", "Closing Stock Qty (CG)"],
        "required": ["Project Name", "Item Desc", "Stock Received Qty (B)",
                     "Project Transfer Qty (E)", "Stock Issue Qty (D)", "Closing Stock Qty (CG)"],
        "numeric": ["Stock Received Qty (B)", "Project Transfer Qty (E)",
                    "Stock Issue Qty (D)", "Closing Stock Qty (CG)"],
    },
    "srn": {
        "label": "SRN Report",
        "signature": ["SRN No.", "SRN Date", "Contractor Name", "Particulars"],
        "required": ["Sr", "SRN Date", "Project Name", "Contractor Name", "Group",
                     "Particulars", "Unit", "SRN Qty", "SRN Amount"],
        "numeric": ["SRN Qty", "SRN Amount"],
    },
}
SLOT_TYPES = ["recon", "req", "stock", "srn"]  # slot n → SLOT_TYPES[n - 1]

LABOUR_COLUMNS = [
    "Parent WBS Name", "Activity Name", "Total Qty", "Item Group", "Item Desc",
    "Resource Unit", "Est Qty", "DPR Work Qty", "SRN Billed Qty", "Difference Qty",
]
UNMATCHED_COLUMNS = [
    "Excel Row", "Parent WBS Name", "Activity Name", "Item Group", "Item Desc",
    "Resource Unit", "Est Qty", "Theoritical Qty", "Actual Qty",
]
UNMATCHED_SHEET = "Unmatched Rows"
MATERIAL_COLUMNS = [
    "Item Group", "Item Desc", "Resource Unit", "Est Qty", "Theoritical Qty", "Actual Qty",
    "Wastage", "Wastage %", "Stock Received Qty (B)", "Project Transfer Qty (E)",
    "Stock Issue Qty (D)", "Closing Stock Qty (CG)", "Actual - Tag Issue Qty Difference",
]


class MPRValidationError(Exception):
    """The inputs failed one or more checks. `errors` is a list of
    {"slot": int (0 = general), "code": str, "message": str}."""

    def __init__(self, errors):
        super().__init__(f"{len(errors)} problem(s) with the MPR input files")
        self.errors = errors


# ── Small helpers ────────────────────────────────────────────────────────────

def _norm_col(name):
    """Header as the MPR uses it: trimmed, without the '3' some ERP exports prefix."""
    return re.sub(r"^3(?=[A-Za-z])", "", str(name).strip())


def _norm_text(value):
    """For comparing names: spaces collapsed, case ignored."""
    return " ".join(str(value).split()).casefold()


def _examples(items):
    items = list(items)
    shown = "; ".join(str(i) for i in items[:MAX_EXAMPLES])
    more = len(items) - MAX_EXAMPLES
    return f"{shown}; and {more} more" if more > 0 else shown


def parse_month(report_month):
    """'2026-05' → (first day, last day 23:59:59.999999, 'May 2026'). None if invalid."""
    try:
        start = datetime.strptime(str(report_month).strip(), "%Y-%m")
    except (TypeError, ValueError):
        return None
    end = (pd.Timestamp(start) + pd.offsets.MonthEnd(0)).replace(
        hour=23, minute=59, second=59, microsecond=999999)
    return pd.Timestamp(start), end, start.strftime("%B %Y")


def _detect(raw):
    """Find which export `raw` is. Returns {type: header_row_index} for every
    file type whose signature columns appear together in one of the first rows."""
    found = {}
    for idx in range(min(HEADER_SEARCH_ROWS, len(raw))):
        cells = {_norm_col(v) for v in raw.iloc[idx].tolist() if pd.notna(v)}
        for ftype, spec in FILE_TYPES.items():
            if ftype not in found and set(spec["signature"]) <= cells:
                found[ftype] = idx
    return found


def _frame(raw, header_idx):
    """Data rows under the header row, with normalised column names. The index is
    kept as the 0-based row in the sheet, so index + 1 is the Excel row number."""
    df = raw.iloc[header_idx + 1:].copy()
    df.columns = [_norm_col(c) if pd.notna(c) else f"_blank_{i}"
                  for i, c in enumerate(raw.iloc[header_idx])]
    return df.dropna(how="all")


def _typed_frame(content, header_idx):
    """The same table read with pandas' own type inference, as the existing reports read it."""
    df = pd.read_excel(BytesIO(content), skiprows=header_idx)
    df.columns = [_norm_col(c) for c in df.columns]
    return df.dropna(how="all").reset_index(drop=True)


def read_project_names(content):
    """Which export a file is and the Project Names in it, read before the full checks so the
    user can confirm the project. Returns (file type label or None, [names, spaces tidied])."""
    try:
        raw = pd.read_excel(BytesIO(content), header=None)
    except Exception:
        return None, []
    found = _detect(raw)
    if not found:
        return None, []
    ftype, header_idx = next(iter(found.items()))
    df = _frame(raw, header_idx)
    names = {}
    if "Project Name" in df.columns:
        for v in df["Project Name"].dropna():
            if str(v).strip():
                names.setdefault(_norm_text(v), " ".join(str(v).split()))
    return FILE_TYPES[ftype]["label"], sorted(names.values())


# ── Validation ───────────────────────────────────────────────────────────────

def validate_mpr_inputs(files, report_month, month_confirmed):
    """Run every check. Returns (inputs, errors, warnings): `inputs` holds what
    build_mpr needs and is only complete when `errors` is empty. Warnings don't
    stop the report; they're shown to the user alongside it."""
    errors, warnings = [], []

    def err(slot, code, message):
        errors.append({"slot": slot, "code": code, "message": message})

    def warn(slot, code, message):
        warnings.append({"slot": slot, "code": code, "message": message})

    month = parse_month(report_month)
    if month is None:
        err(GENERAL, "invalid_month", "Select the month for the MPR.")
    if not month_confirmed:
        label = month[2] if month else "the selected month"
        err(GENERAL, "month_not_confirmed",
            f"Confirm that the Resource Reconciliation and Stock Report are exported "
            f"as of the end of {label}.")

    if len(files) != len(SLOT_TYPES):
        err(GENERAL, "file_count", f"The MPR needs exactly {len(SLOT_TYPES)} files, "
                                   f"but {len(files)} were uploaded.")
        return {}, errors, warnings

    # Checks 1–2 and 9, file by file
    frames, contents = {}, {}
    for slot, ((filename, content), ftype) in enumerate(zip(files, SLOT_TYPES), start=1):
        spec = FILE_TYPES[ftype]
        try:
            raw = pd.read_excel(BytesIO(content), header=None)
        except Exception:
            err(slot, "unreadable", f"“{filename}” can't be opened as an Excel file.")
            continue
        if raw.dropna(how="all").empty:
            err(slot, "empty", f"“{filename}” is empty.")
            continue

        found = _detect(raw)
        if ftype not in found:
            others = [FILE_TYPES[t]["label"] for t in found]
            if others:
                err(slot, "wrong_file",
                    f"Expected the {spec['label']}, but this looks like the {others[0]}. "
                    f"Did you put the files in the wrong slots?")
            else:
                err(slot, "unrecognised_file",
                    f"Expected the {spec['label']}, but its columns don't match "
                    f"(looked for: {', '.join(spec['signature'])}).")
            continue

        header_idx = found[ftype]
        df = _frame(raw, header_idx)
        missing = [c for c in spec["required"] if c not in df.columns]
        if missing:
            err(slot, "missing_columns",
                f"The {spec['label']} is missing these columns: {', '.join(missing)}.")
            continue
        if ftype == "srn":
            df = df[df["Particulars"].notna()]
        if df.empty:
            err(slot, "no_data", f"The {spec['label']} has no data rows.")
            continue

        bad = []
        for col in spec["numeric"]:
            values = df[col].dropna()
            values = values[values.astype(str).str.strip() != ""]
            not_number = pd.to_numeric(values, errors="coerce").isna()
            bad += [f"“{col}” row {i + 1}" for i in values[not_number].index]
        if bad:
            err(slot, "not_a_number", f"These cells should be numbers: {_examples(bad)}.")
            continue

        frames[ftype] = (raw, header_idx, df)
        contents[ftype] = content

    # Check 3: one project per file
    projects = {}
    for ftype in ("recon", "stock", "srn"):
        if ftype not in frames:
            continue
        slot = SLOT_TYPES.index(ftype) + 1
        names = {}
        for v in frames[ftype][2]["Project Name"].dropna():
            if str(v).strip():
                names.setdefault(_norm_text(v), str(v).strip())
        if not names:
            err(slot, "no_project", f"The {FILE_TYPES[ftype]['label']} has no Project Name.")
        elif len(names) > 1:
            err(slot, "many_projects",
                f"The {FILE_TYPES[ftype]['label']} has {len(names)} projects "
                f"({_examples(sorted(names.values()))}). The MPR needs files for one project.")
        else:
            projects[ftype] = next(iter(names.items()))

    # Check 4: the same project in every file
    if len({key for key, _ in projects.values()}) > 1:
        listing = ", ".join(f"{FILE_TYPES[t]['label']} = {name}" for t, (_, name) in projects.items())
        err(GENERAL, "different_projects", f"The files are from different projects: {listing}.")

    # Check 5: the Requirement belongs to the same project
    if "recon" in frames and "req" in frames:
        req_codes = {_norm_text(c) for c in frames["req"][2]["Activity Code"].dropna()}
        recon_codes = {_norm_text(c) for c in frames["recon"][2]["Activity Code"].dropna()}
        share = len(req_codes & recon_codes) / len(req_codes) if req_codes else 0
        if share < REQUIREMENT_MATCH_THRESHOLD:
            err(SLOT_TYPES.index("req") + 1, "requirement_other_project",
                f"Only {share:.0%} of this Resource Requirement's activity codes are in the "
                f"Resource Reconciliation. Is it from another project?")

    # Check 6: the SRN is for the selected month
    if "srn" in frames and month:
        start, end, label = month
        srn = frames["srn"][2]
        dates = pd.to_datetime(srn["SRN Date"], errors="coerce", dayfirst=True)
        bad_dates = dates[dates.isna()].index
        if len(bad_dates):
            err(4, "bad_srn_date",
                f"These SRN Dates can't be read: {_examples(f'row {i + 1}' for i in bad_dates)}.")
        else:
            later = dates[dates > end]
            if len(later):
                err(4, "srn_after_month",
                    f"The SRN Report has bills up to {later.max():%d-%b-%Y}, after {label}. "
                    f"Export it again up to {end:%d-%b-%Y}.")
            elif not ((dates >= start) & (dates <= end)).any():
                latest = dates.max()
                err(4, "srn_no_bills_in_month",
                    f"The SRN Report has no bills dated in {label} (latest: {latest:%d-%b-%Y}). "
                    f"Is it an older export?")

    # Check 8 (warning): Reconciliation rows with no Resource Type in the Requirement
    # can't go on the Labour, Material or Theoretical sheets. They're listed on their own sheet.
    unmatched = pd.DataFrame(columns=UNMATCHED_COLUMNS)
    if "recon" in frames and "req" in frames:
        req = frames["req"][2]
        req_keys = set(req["Activity Name"].astype(str).str.strip() + "\x1f"
                       + req["Resource Name"].astype(str).str.strip())
        recon = frames["recon"][2]
        recon_keys = (recon["Activity Name"].astype(str).str.strip() + "\x1f"
                      + recon["Item Desc"].astype(str).str.strip())
        missing = recon[~recon_keys.isin(req_keys)]
        if len(missing):
            rows = [f"row {i + 1}: {a} / {d}"
                    for i, a, d in zip(missing.index, missing["Activity Name"], missing["Item Desc"])]
            warn(SLOT_TYPES.index("recon") + 1, "unmatched_rows",
                 f"{len(missing)} Resource Reconciliation row(s) have no matching Activity Name + "
                 f"Resource Name in the Resource Requirement, so they're not on the Labour, Material "
                 f"or Theoretical Consumption sheets. They're listed on the {UNMATCHED_SHEET} sheet: "
                 f"{_examples(rows)}.")
            unmatched = missing.assign(**{"Excel Row": missing.index + 1}).reindex(columns=UNMATCHED_COLUMNS)
            for col in ["Est Qty", "Theoritical Qty", "Actual Qty"]:
                unmatched[col] = pd.to_numeric(unmatched[col], errors="coerce")
            unmatched = unmatched.reset_index(drop=True)

    inputs = {}
    if not errors:
        inputs = {
            "recon": _typed_frame(contents["recon"], frames["recon"][1]),
            "req": _typed_frame(contents["req"], frames["req"][1]),
            "stock": _typed_frame(contents["stock"], frames["stock"][1]),
            "srn": _parse_srn_export(frames["srn"][0]),
            "project": projects["recon"][1],
            "month": month,
            "unmatched": unmatched,
        }
    return inputs, errors, warnings


# ── Building the workbook ────────────────────────────────────────────────────

TITLE_ROWS = 4          # Report Type, Project Name, Month, Generated on
TABLE_START = TITLE_ROWS  # 0-based startrow for to_excel → header on Excel row 5

_HEADER_FILL = PatternFill(start_color="0066CC", end_color="0066CC", fill_type="solid")
_HEADER_FONT = Font(name="Arial", size=10, bold=True, color="FFFFFF")
_HEADER_ALIGN = Alignment(horizontal="center", vertical="center", wrap_text=True)


def _write_titles(ws, title, project, month_label, generated):
    ws["A1"] = f"Report Type : {title}"
    ws["A1"].font = Font(name="Arial", size=14, bold=True)
    ws["A2"] = f"Project Name : {project}"
    ws["A2"].font = Font(name="Arial", size=11, bold=True)
    ws["A3"] = f"Month : {month_label}"
    ws["A3"].font = Font(name="Arial", size=11, bold=True)
    ws["A4"] = f"Generated on: {generated}"
    ws["A4"].font = Font(name="Arial", size=9, italic=True)


def _style_table(ws, df):
    """Blue header row, frozen panes under it and column widths that fit."""
    header_row = TABLE_START + 1
    for col in range(1, len(df.columns) + 1):
        cell = ws.cell(row=header_row, column=col)
        cell.fill, cell.font, cell.alignment = _HEADER_FILL, _HEADER_FONT, _HEADER_ALIGN
    ws.freeze_panes = ws.cell(row=header_row + 1, column=1)
    for i, col in enumerate(df.columns, start=1):
        longest = max([len(str(col))] + [len(str(v)) for v in df[col].head(500)])
        ws.column_dimensions[get_column_letter(i)].width = min(max(longest + 2, 10), 45)


def _labour_sheet(recon, req):
    df, _summary, _project = prepare_labour_data([recon.copy(), req.copy()])
    return df.reindex(columns=LABOUR_COLUMNS).reset_index(drop=True)


def _material_sheet(recon, req, stock):
    pivot, _rows, _wbs, _project = prepare_material_data([recon.copy(), req.copy(), stock.copy()])
    # No Total row: it would add quantities in different units together.
    pivot = pivot[pivot["Item Group"] != "Total"]
    df = pivot.reindex(columns=MATERIAL_COLUMNS).reset_index(drop=True)
    for col in ["Wastage", "Wastage %", "Actual - Tag Issue Qty Difference"]:
        df[col] = pd.to_numeric(df[col], errors="coerce").round(2)
    return df


def build_mpr(inputs, output_dir="", extras=None):
    """Write the MPR workbook. Returns (path, figures): `figures` are this MPR's cumulative
    quantities, which the app keeps so next month's MPR can show the month's change.

    `extras` (optional, from the app's database; see app/services/mpr_service.py):
        app_project  name of the app project the MPR is for (None = not linked)
        previous     {"month_label", "generated", "figures"} of the last earlier MPR, or None
        schedule     [activity dicts] for mpr_sheets.schedule_rows
        hindrances   [hindrance dicts]
    """
    extras = extras or {}
    recon, req, stock, srn = inputs["recon"], inputs["req"], inputs["stock"], inputs["srn"]
    project = inputs["project"]
    start, end, month_label = inputs["month"]
    generated = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    labour = _labour_sheet(recon, req)
    material = _material_sheet(recon, req, stock)
    theoretical, _project = prepare_theoretical_data([recon.copy(), req.copy()])
    figures = extra.compute_figures(labour, material)

    linked = extras.get("app_project") is not None
    schedule = extra.schedule_rows(extras.get("schedule") or [], end.date()) if linked else None
    hindrances = (extras.get("hindrances") or []) if linked else None
    unmatched = inputs.get("unmatched")
    n_unmatched = 0 if unmatched is None else len(unmatched)

    safe_project = re.sub(r"[^\w-]+", "_", project).strip("_") or "project"
    filename = f"MPR_{safe_project}_{end:%b-%Y}_{datetime.now():%Y%m%d_%H%M%S}.xlsx"
    path = os.path.join(output_dir, filename) if output_dir else filename

    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        # Summary and Monthly Progress go first; they're filled in once everything is known.
        summary_ws = writer.book.create_sheet(extra.SUMMARY_SHEET)
        monthly_ws = writer.book.create_sheet(extra.MONTHLY_SHEET)

        # The four ERP report sheets, unchanged.
        for sheet, df in [("Labour Report", labour),
                          ("Material Reconciliation Report", material),
                          ("Theoretical Consumption Report", theoretical)]:
            df.to_excel(writer, index=False, sheet_name=sheet, startrow=TABLE_START)
            ws = writer.sheets[sheet]
            _write_titles(ws, sheet, project, month_label, generated)
            _style_table(ws, df)
        write_theoretical_summary(writer.sheets["Theoretical Consumption Report"],
                                  theoretical, TABLE_START)

        ws = writer.book.create_sheet("Bill Master")
        _write_titles(ws, "Bill Master Report", project, month_label, generated)
        write_bill_master_sheet(ws, srn, band_row=TITLE_ROWS + 2)

        # Sheets from the app's Project Schedule and Hindrance Register.
        ws = writer.book.create_sheet(extra.SCHEDULE_SHEET)
        _write_titles(ws, "Schedule Progress", project, month_label, generated)
        extra.write_schedule(ws, TITLE_ROWS + 2, schedule, linked, month_label)
        ws = writer.book.create_sheet(extra.HINDRANCE_SHEET)
        _write_titles(ws, "Hindrances", project, month_label, generated)
        extra.write_hindrances(ws, TITLE_ROWS + 2, hindrances, linked, month_label)

        if n_unmatched:
            unmatched.to_excel(writer, index=False, sheet_name=UNMATCHED_SHEET, startrow=TABLE_START)
            ws = writer.sheets[UNMATCHED_SHEET]
            _write_titles(ws, "Unmatched Rows (not on the Labour, Material or Theoretical sheets)",
                          project, month_label, generated)
            _style_table(ws, unmatched)

        _write_titles(monthly_ws, "Monthly Progress", project, month_label, generated)
        extra.write_monthly_progress(monthly_ws, TITLE_ROWS + 2, figures, extras.get("previous"))

        sheets = [
            (extra.SUMMARY_SHEET, "This page"),
            (extra.MONTHLY_SHEET, "Labour and material quantities: up to last month, this month, cumulative"),
            ("Labour Report", "Labour lines from the Resource Reconciliation"),
            ("Material Reconciliation Report", "Material used against theoretical, with stock"),
            ("Theoretical Consumption Report", "Theoretical material per activity, with totals per material"),
            ("Bill Master", "Contractor billing from the SRN Report (the only sheet with rates and amounts)"),
            (extra.SCHEDULE_SHEET, "Planned vs actual from the app's Project Schedule"),
            (extra.HINDRANCE_SHEET, "The month's hindrances from the app's Hindrance Register"),
        ]
        if n_unmatched:
            sheets.append((UNMATCHED_SHEET, "Reconciliation rows with no match in the Resource Requirement"))
        _write_titles(summary_ws, "Monthly Progress Report – Summary", project, month_label, generated)
        extra.write_summary(summary_ws, TITLE_ROWS + 2, {
            "erp_project": project,
            "app_project": extras.get("app_project"),
            "month_label": month_label,
            "month_start": start.date(),
            "month_end": end.date(),
            "previous": extras.get("previous"),
            "figures": figures,
            "material": material,
            "not_in_stock": int((~material["Item Desc"].isin(stock["Item Desc"])).sum()),
            "srn": extra.srn_counts(srn, start, end),
            "schedule": schedule,
            "hindrances": hindrances,
            "unmatched": n_unmatched,
            "sheets": sheets,
        })

    print(f"{MPR_REPORT} generated: {path}")
    return path, figures


def generate_mpr(files, report_month, month_confirmed, output_dir=""):
    """files: [(filename, bytes)] in slot order. Returns ([output path], warnings).
    Raises MPRValidationError listing every problem found."""
    inputs, errors, warnings = validate_mpr_inputs(files, report_month, month_confirmed)
    if errors:
        raise MPRValidationError(errors)
    path, _figures = build_mpr(inputs, output_dir)
    return [path], warnings
