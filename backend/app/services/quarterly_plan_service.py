"""Quarterly plan: planned vs achieved work quantities per project, per Indian FY quarter.

Quarters follow the Indian financial year (April–March). A financial year is named by the
year it starts in: fy_year 2026 is FY 2026-27, and
  Q1 = Apr–Jun 2026, Q2 = Jul–Sep 2026, Q3 = Oct–Dec 2026, Q4 = Jan–Mar 2027.

Phase 1 reads plans for the Summary Sheet (and its Excel export); plans are entered by the
Create PQS tab (phase 2).
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from io import BytesIO

from sqlalchemy.orm import Session

from app.db.models import AuthUser, Project, QpPlan, QpPlanMonth, QpPlanValue
from app.services.project_access import accessible_project_ids

# Work items in sheet order: (key, label, unit). Units are those of the PQS sheet.
ITEMS: list[tuple[str, str, str]] = [
    ("shuttering", "Shuttering Work", "SFT"),
    ("steel", "Steel Binding", "MT"),
    ("pcc", "PCC", "CUM"),
    ("rcc", "RCC", "CUM"),
    ("plaster_internal", "Plaster (Internal)", "SFT"),
    ("plaster_external", "Plaster (External)", "SFT"),
    ("brick_4_5", 'Brick Masonry 4.5"', "SFT"),
    ("brick_9", 'Brick Masonry 9"', "SFT"),
    ("brick_total", "Total Brick Masonry", "SFT"),
    ("tile_flooring", "Tile Flooring", "SFT"),
    ("tile_wall", "Tile-Wall", "SFT"),
    ("aac_block", "AAC Block Work", "SFT"),
    ("granite", "Granite Work", "SFT"),
    ("kitchen_granite", "Kitchen-Granite", "SFT"),
    ("kitchen_marble", "Kitchen-Marble", "SFT"),
    ("waterproofing", "Water proofing", "SFT"),
    ("brick_bat_coba", "Brick Bat Coba", "SFT"),
    ("rr_stone", "RR Stone Masonry Work", "Cuft"),
    ("paint_internal", "Paint Work Internal", "SFT"),
    ("paint_external", "Paint Work External", "SFT"),
    ("kota_stone", "Kota Stone Flooring", "SFT"),
    ("pop", "POP Work", "SFT"),
]
ITEM_KEYS = [k for k, _, _ in ITEMS]
# Derived items: never stored, always the sum of their parts.
DERIVED = {"brick_total": ("brick_4_5", "brick_9")}

_MONTH_ABBR = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


# ─── financial-year helpers ──────────────────────────────────────────────────────────────

def fy_label(fy_year: int) -> str:
    return f"FY {fy_year}-{(fy_year + 1) % 100:02d}"


def quarter_label(fy_year: int, quarter: int) -> str:
    return f"Q{quarter} {fy_label(fy_year)}"


def quarter_months(fy_year: int, quarter: int) -> list[str]:
    """The three months (YYYY-MM) of an FY quarter."""
    first = 4 + (quarter - 1) * 3  # 4, 7, 10, 13
    out = []
    for m in range(first, first + 3):
        year = fy_year + (m - 1) // 12
        out.append(f"{year}-{(m - 1) % 12 + 1:02d}")
    return out


def month_label(month: str) -> str:
    """'2026-10' -> 'Oct-26'."""
    year, mm = month.split("-")
    return f"{_MONTH_ABBR[int(mm) - 1]}-{year[2:]}"


def fy_quarter_of(d: date) -> tuple[int, int]:
    if d.month >= 4:
        return d.year, (d.month - 4) // 3 + 1
    return d.year - 1, 4


def current_period(today: date | None = None) -> tuple[int, int]:
    return fy_quarter_of(today or date.today())


# ─── reads ───────────────────────────────────────────────────────────────────────────────

def items() -> list[dict]:
    return [{"key": k, "label": label, "unit": unit, "derived": k in DERIVED} for k, label, unit in ITEMS]


def _visible_projects(db: Session, user: AuthUser) -> list[Project]:
    allowed = accessible_project_ids(db, user)
    q = db.query(Project).filter(Project.status == "active")
    if allowed is not None:
        if not allowed:
            return []
        q = q.filter(Project.id.in_(allowed))
    return q.order_by(Project.name).all()


def filters(db: Session, user: AuthUser, today: date | None = None) -> dict:
    """Options for the Summary Sheet filters, and the default (most recent) period."""
    projects = _visible_projects(db, user)
    ids = [p.id for p in projects]
    periods = []
    if ids:
        periods = (db.query(QpPlan.fy_year, QpPlan.quarter)
                   .filter(QpPlan.project_id.in_(ids))
                   .distinct().all())
    periods = sorted({(fy, q) for fy, q in periods}, reverse=True)
    cur_fy, cur_q = current_period(today)
    earliest = min([fy for fy, _ in periods] + [cur_fy - 4])
    fy_options = [{"fy_year": fy, "label": fy_label(fy), "disabled": fy > cur_fy}
                  for fy in range(cur_fy + 1, earliest - 1, -1)]
    latest = {"fy_year": periods[0][0], "quarter": periods[0][1]} if periods else None
    return {
        "projects": [{"id": p.id, "name": p.name, "code": p.code} for p in projects],
        "fy_options": fy_options,
        "current": {"fy_year": cur_fy, "quarter": cur_q, "label": quarter_label(cur_fy, cur_q)},
        "latest": latest,
        "default": latest or {"fy_year": cur_fy, "quarter": cur_q},
        "available_periods": [{"fy_year": fy, "quarter": q, "label": quarter_label(fy, q)}
                              for fy, q in periods],
    }


def _with_derived(values: dict[str, float]) -> dict[str, float]:
    out = dict(values)
    for key, parts in DERIVED.items():
        present = [values[p] for p in parts if values.get(p) is not None]
        out[key] = sum(present) if present else None
    return {k: v for k, v in out.items() if v is not None}


def _add(into: dict[str, float], values: dict[str, float]) -> None:
    for k, v in values.items():
        if v is not None:
            into[k] = into.get(k, 0.0) + v


def summary(db: Session, user: AuthUser, project_ids: list[int] | None,
            quarters: list[int] | None, fy_years: list[int] | None,
            today: date | None = None) -> dict:
    """Plan / achieve per month for the chosen projects and FY quarters.

    Empty project_ids means all the user's projects. With no quarters or years given, the
    most recent quarter that has a plan is used (else the current quarter)."""
    visible = _visible_projects(db, user)
    by_id = {p.id: p for p in visible}
    chosen = [by_id[i] for i in (project_ids or []) if i in by_id] if project_ids else visible
    chosen_ids = [p.id for p in chosen]

    if not quarters or not fy_years:
        default = filters(db, user, today)["default"]
        quarters = quarters or [default["quarter"]]
        fy_years = fy_years or [default["fy_year"]]
    quarters = sorted({q for q in quarters if 1 <= q <= 4})
    fy_years = sorted(set(fy_years))
    cur_fy, _ = current_period(today)
    fy_years = [fy for fy in fy_years if fy <= cur_fy]

    plans: list[QpPlan] = []
    if chosen_ids and quarters and fy_years:
        plans = (db.query(QpPlan)
                 .filter(QpPlan.project_id.in_(chosen_ids),
                         QpPlan.quarter.in_(quarters),
                         QpPlan.fy_year.in_(fy_years))
                 .all())
    plan_ids = [p.id for p in plans]
    months_by_plan: dict[int, dict[str, QpPlanMonth]] = defaultdict(dict)
    values_by_month: dict[int, list[QpPlanValue]] = defaultdict(list)
    if plan_ids:
        months = db.query(QpPlanMonth).filter(QpPlanMonth.plan_id.in_(plan_ids)).all()
        for m in months:
            months_by_plan[m.plan_id][m.month] = m
        month_ids = [m.id for m in months]
        if month_ids:
            for v in db.query(QpPlanValue).filter(QpPlanValue.plan_month_id.in_(month_ids)).all():
                values_by_month[v.plan_month_id].append(v)

    # Achievement compares closed months only: the current month counts once it has ended.
    this_month = (today or date.today()).strftime("%Y-%m")

    plans_by_project: dict[int, list[QpPlan]] = defaultdict(list)
    for p in plans:
        plans_by_project[p.project_id].append(p)

    grand_plan: dict[str, float] = {}
    grand_ach: dict[str, float] = {}
    grand_due_plan: dict[str, float] = {}
    grand_due_ach: dict[str, float] = {}
    out_projects = []
    for proj in chosen:
        proj_plans = sorted(plans_by_project.get(proj.id, []), key=lambda p: (p.fy_year, p.quarter))
        if not proj_plans:
            continue
        p_plan: dict[str, float] = {}
        p_ach: dict[str, float] = {}
        p_due_plan: dict[str, float] = {}
        p_due_ach: dict[str, float] = {}
        plan_rows = []
        for plan in proj_plans:
            q_plan: dict[str, float] = {}
            q_ach: dict[str, float] = {}
            q_due_plan: dict[str, float] = {}
            q_due_ach: dict[str, float] = {}
            month_rows = []
            for month in quarter_months(plan.fy_year, plan.quarter):
                row = months_by_plan[plan.id].get(month)
                planned, achieved = {}, {}
                if row:
                    for v in values_by_month[row.id]:
                        if v.item_key in DERIVED or v.item_key not in ITEM_KEYS:
                            continue
                        if v.planned_qty is not None:
                            planned[v.item_key] = v.planned_qty
                        if v.achieved_qty is not None:
                            achieved[v.item_key] = v.achieved_qty
                planned, achieved = _with_derived(planned), _with_derived(achieved)
                _add(q_plan, planned)
                _add(q_ach, achieved)
                closed = month < this_month
                if closed:
                    _add(q_due_plan, planned)
                    _add(q_due_ach, achieved)
                month_rows.append({
                    "month": month,
                    "label": month_label(month),
                    "plan": planned,
                    "achieved": achieved,
                    "plan_remarks": row.plan_remarks if row else None,
                    "achieve_remarks": row.achieve_remarks if row else None,
                    "closed": closed,
                })
            _add(p_plan, q_plan)
            _add(p_ach, q_ach)
            _add(p_due_plan, q_due_plan)
            _add(p_due_ach, q_due_ach)
            plan_rows.append({
                "plan_id": plan.id,
                "fy_year": plan.fy_year,
                "quarter": plan.quarter,
                "label": quarter_label(plan.fy_year, plan.quarter),
                "months": month_rows,
                "totals": {"plan": q_plan, "achieved": q_ach,
                           "due_plan": q_due_plan, "due_achieved": q_due_ach},
            })
        _add(grand_plan, p_plan)
        _add(grand_ach, p_ach)
        _add(grand_due_plan, p_due_plan)
        _add(grand_due_ach, p_due_ach)
        out_projects.append({
            "project_id": proj.id,
            "name": proj.name,
            "code": proj.code,
            "plans": plan_rows,
            "totals": {"plan": p_plan, "achieved": p_ach,
                       "due_plan": p_due_plan, "due_achieved": p_due_ach},
        })

    with_plans = {p["project_id"] for p in out_projects}
    return {
        "items": items(),
        "selection": {
            "project_ids": chosen_ids if project_ids else [],
            "all_projects": not project_ids,
            "quarters": quarters,
            "fy_years": fy_years,
            "periods": [{"fy_year": fy, "quarter": q, "label": quarter_label(fy, q)}
                        for fy in fy_years for q in quarters],
        },
        "projects": out_projects,
        "totals": {"plan": grand_plan, "achieved": grand_ach,
                   "due_plan": grand_due_plan, "due_achieved": grand_due_ach},
        "current_month": this_month,
        "missing_projects": [{"id": p.id, "name": p.name} for p in chosen if p.id not in with_plans],
    }


# ─── Excel export ────────────────────────────────────────────────────────────────────────

BAND_XLSX = {"blue": "DCEBFB", "green": "DCF1DE", "yellow": "FFF6C7", "orange": "FFE3CC", "red": "FBDADA"}
BAND_XLSX_TEXT = {"blue": "1565C0", "green": "2E7D32", "yellow": "8A6D00", "orange": "B85600", "red": "C62828"}


def band_range_text(level: dict) -> str:
    """'> 100%', '≥ 75% to ≤ 100%', '≥ 50% to < 75%', '< 50%' (no gaps, no overlaps)."""
    def lo():
        return f"{'≥' if level['min_incl'] else '>'} {level['min']}%"

    def hi():
        return f"{'≤' if level['max_incl'] else '<'} {level['max']}%"
    if level["max"] is None:
        return lo()
    if level["min"] is None:
        return hi()
    return f"{lo()} to {hi()}"


def summary_xlsx(data: dict) -> bytes:
    """The Summary Sheet as an Excel workbook laid out like the PQS sheet."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    from app.services import qp_bands

    bands = data.get("bands") or dict(qp_bands.DEFAULT)
    band_fill = {k: PatternFill("solid", fgColor=c) for k, c in BAND_XLSX.items()}
    band_font = {k: Font(bold=True, color=c) for k, c in BAND_XLSX_TEXT.items()}

    wb = Workbook()
    ws = wb.active
    ws.title = "Summary"
    its = data["items"]
    header_fill = PatternFill("solid", fgColor="8EA9DB")
    unit_fill = PatternFill("solid", fgColor="8EA9DB")
    plan_fill = PatternFill("solid", fgColor="FFF2CC")
    ach_fill = PatternFill("solid", fgColor="E2EFDA")
    total_fill = PatternFill("solid", fgColor="D9E1F2")
    thin = Side(style="thin", color="9E9E9E")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    bold = Font(bold=True)

    sel = data["selection"]
    ws.cell(row=1, column=1, value="Quarterly Plan — Summary Sheet").font = Font(bold=True, size=14)
    ws.cell(row=2, column=1, value=", ".join(p["label"] for p in sel["periods"]))
    # legend of the colour bands, right of the title
    col = 4
    for lv in qp_bands.expand(bands):
        cell = ws.cell(row=2, column=col, value=f"{lv['label']} {band_range_text(lv)}")
        cell.fill, cell.font = band_fill[lv["key"]], band_font[lv["key"]]
        col += 1

    fixed = ["Sr. No.", "Project Name", "Quarter", "Type", "Month"]
    head_row, unit_row = 4, 5
    for c, title in enumerate(fixed + [i["label"] for i in its] + ["REMARKS"], start=1):
        cell = ws.cell(row=head_row, column=c, value=title)
        cell.font, cell.fill, cell.border = bold, header_fill, border
        cell.alignment = Alignment(wrap_text=True, vertical="center", horizontal="center")
    ws.cell(row=unit_row, column=2, value="UNIT")
    for c in range(1, len(fixed) + len(its) + 2):
        cell = ws.cell(row=unit_row, column=c)
        cell.fill, cell.border = unit_fill, border
        cell.font = Font(bold=True, color="FFFF00")
    for j, it in enumerate(its):
        ws.cell(row=unit_row, column=len(fixed) + 1 + j, value=it["unit"])

    def write_values(r: int, values: dict, fill, remarks: str | None = None, font=None):
        for j, it in enumerate(its):
            cell = ws.cell(row=r, column=len(fixed) + 1 + j, value=values.get(it["key"]))
            cell.number_format = "#,##0.##"
            cell.fill, cell.border = fill, border
            if font:
                cell.font = font
        rc = ws.cell(row=r, column=len(fixed) + len(its) + 1, value=remarks)
        rc.fill, rc.border = fill, border
        for c in range(1, len(fixed) + 1):
            ws.cell(row=r, column=c).border = border

    def pct(totals: dict) -> dict:
        """Achieved / planned over closed months only."""
        ach = totals["due_achieved"]
        return {k: (ach.get(k, 0.0) / v) for k, v in totals["due_plan"].items() if v}

    r = unit_row + 1
    for sr, proj in enumerate(data["projects"], start=1):
        start = r
        for plan in proj["plans"]:
            for m in plan["months"]:
                for kind, values, fill, remarks in (
                    ("Plan", m["plan"], plan_fill, m["plan_remarks"]),
                    ("Achieve", m["achieved"], ach_fill, m["achieve_remarks"]),
                ):
                    ws.cell(row=r, column=3, value=plan["label"])
                    ws.cell(row=r, column=4, value=kind).font = bold
                    ws.cell(row=r, column=5, value=m["label"])
                    write_values(r, values, fill, remarks)
                    r += 1
            for kind, values in (("Plan", plan["totals"]["plan"]), ("Achieve", plan["totals"]["achieved"])):
                ws.cell(row=r, column=3, value=plan["label"])
                ws.cell(row=r, column=4, value=f"Quarter {kind}").font = bold
                ws.cell(row=r, column=5, value="Total")
                write_values(r, values, total_fill, font=bold)
                r += 1
            ws.cell(row=r, column=3, value=plan["label"])
            ws.cell(row=r, column=4, value="Achievement %").font = bold
            ws.cell(row=r, column=5, value="Closed months")
            ratios = pct(plan["totals"])
            write_values(r, ratios, total_fill, font=bold)
            for j, it in enumerate(its):
                cell = ws.cell(row=r, column=len(fixed) + 1 + j)
                cell.number_format = "0.00%"
                if it["key"] in ratios:
                    key = qp_bands.band_of(ratios[it["key"]], bands)
                    cell.fill, cell.font = band_fill[key], band_font[key]
            r += 1
        ws.cell(row=start, column=1, value=sr).font = bold
        ws.cell(row=start, column=2, value=proj["name"]).font = bold
        if r - 1 > start:
            ws.merge_cells(start_row=start, end_row=r - 1, start_column=1, end_column=1)
            ws.merge_cells(start_row=start, end_row=r - 1, start_column=2, end_column=2)
        for c in (1, 2):
            ws.cell(row=start, column=c).alignment = Alignment(vertical="top", horizontal="center", wrap_text=True)

    widths = [7, 26, 16, 15, 9] + [13] * len(its) + [30]
    for c, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(c)].width = w
    ws.row_dimensions[head_row].height = 45
    ws.freeze_panes = ws.cell(row=unit_row + 1, column=len(fixed) + 1)

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()
