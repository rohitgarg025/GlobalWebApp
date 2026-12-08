"""Monthly Progress Report: everything that needs the database.

Generating an MPR (see processing/mpr.py for the workbook itself):
  1. check the four files, the month and the project, and report every problem at once. The
     project is either one the user chose in the app, or the Project Name in the files that the
     user confirmed; then it's linked to the app project of that name, if there is one
  2. find the last earlier MPR with the same ERP project name, for the Monthly Progress sheet
  3. read the month's activities from the Project Schedule and entries from the Hindrance Register
  4. build the workbook, keep it on disk and record it (with its quantities) in mpr_reports
"""
from __future__ import annotations

import asyncio
import os
import shutil
from datetime import date
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.db.models import (
    AuthUser, MprReport, PmActivity, PmHindrance, PmProgressEntry, Project, QsFloor,
)
from app.services import excel_service
from processing.mpr import GENERAL, MPRValidationError, build_mpr, validate_mpr_inputs
from processing.mpr import _norm_text as norm_name


def _root() -> Path:
    """Where generated MPRs are kept: MPR_DIR, else next to the database (like drawings)."""
    base = os.getenv("MPR_DIR")
    if not base and os.getenv("DB_PATH"):
        base = str(Path(os.environ["DB_PATH"]).parent / "mpr")
    p = Path(base or Path(__file__).resolve().parents[2] / "temp" / "mpr")
    p.mkdir(parents=True, exist_ok=True)
    return p


def _file_path(report: MprReport) -> Path:
    return _root() / str(report.id) / report.file_name


def _month_label(report_month: str) -> str:
    return date(int(report_month[:4]), int(report_month[5:7]), 1).strftime("%B %Y")


def find_project(db: Session, name: str | None) -> Project | None:
    """The active app project with this name (spaces and case ignored), if any."""
    if not name:
        return None
    for p in db.query(Project).filter_by(status="active"):
        if norm_name(p.name) == norm_name(name):
            return p
    return None


def report_to_dict(r: MprReport, project_name: str | None = None) -> dict:
    return {
        "id": r.id,
        "project_id": r.project_id,
        "project_name": project_name,
        "report_month": r.report_month,
        "month_label": _month_label(r.report_month),
        "erp_project_name": r.erp_project_name,
        "file_name": r.file_name,
        "warnings": r.warnings or [],
        "created_by": r.created_by,
        "created_at": r.created_at.isoformat() if r.created_at else None,
        "download_url": f"/api/reports/mpr/{r.id}/download",
    }


# ── Reading the app's data for one month ─────────────────────────────────────

def previous_report(db: Session, report_month: str, erp_project: str) -> MprReport | None:
    """The newest MPR of the latest earlier month for the same ERP project, whether or not it
    was linked to an app project (so history carries over once the project is added)."""
    candidates = (
        db.query(MprReport)
        .filter(MprReport.report_month < report_month)
        .order_by(MprReport.report_month.desc(), MprReport.created_at.desc(), MprReport.id.desc())
        .all()
    )
    for r in candidates:
        if norm_name(r.erp_project_name) == norm_name(erp_project):
            return r
    return None


def _percent_on(entries: list[PmProgressEntry], day: date) -> float:
    """Cumulative % from the latest progress entry on or before `day` (0 if none)."""
    latest = None
    for e in entries:  # sorted by as_of_date
        if e.as_of_date <= day:
            latest = e
    return float(latest.percent_complete) if latest else 0.0


def schedule_for_month(db: Session, project_id: int, start: date, end: date) -> list[dict]:
    """Activities planned to have started by the month end that were still planned during the
    month or not finished at its start, with their progress at the start and end of the month."""
    acts = (
        db.query(PmActivity)
        .filter(PmActivity.project_id == project_id, PmActivity.row_type == "activity")
        .order_by(PmActivity.sort_order, PmActivity.id)
        .all()
    )
    groups = {a.id: a.name for a in db.query(PmActivity).filter_by(project_id=project_id, row_type="group")}
    floors = {f.id: f.name for f in db.query(QsFloor).filter_by(project_id=project_id)}
    entries: dict[int, list[PmProgressEntry]] = {}
    for e in (db.query(PmProgressEntry).filter_by(project_id=project_id)
              .order_by(PmProgressEntry.as_of_date)):
        entries.setdefault(e.activity_id, []).append(e)

    day_before = date.fromordinal(start.toordinal() - 1)
    rows = []
    for a in acts:
        history = entries.get(a.id, [])
        pct_start = _percent_on(history, day_before)
        pct_end = _percent_on(history, end)
        if a.start_date > end:
            continue  # not planned to start yet
        if a.finish_date < start and pct_start >= 100:
            continue  # finished before this month
        rows.append({
            "code": a.code,
            "name": a.name,
            "group": groups.get(a.parent_id),
            "floor": floors.get(a.floor_id),
            "planned_start": a.start_date,
            "planned_finish": a.finish_date,
            "actual_start": a.actual_start if a.actual_start and a.actual_start <= end else None,
            "actual_finish": a.actual_finish if a.actual_finish and a.actual_finish <= end else None,
            "pct_start": pct_start,
            "pct_end": pct_end,
        })
    return rows


def hindrances_for_month(db: Session, project_id: int, start: date, end: date) -> list[dict]:
    """Raised by the month end and not over before it began (open, no end date, or ending
    during or after the month)."""
    acts = {a.id: a for a in db.query(PmActivity).filter_by(project_id=project_id)}
    rows = []
    for h in (db.query(PmHindrance).filter_by(project_id=project_id)
              .order_by(PmHindrance.raised_on, PmHindrance.id)):
        if h.raised_on > end:
            continue
        if h.status != "open" and h.end_date is not None and h.end_date < start:
            continue
        a = acts.get(h.activity_id)
        rows.append({
            "raised_on": h.raised_on,
            "type": h.type,
            "activity": f"{a.code} – {a.name}" if a else None,
            "description": h.description,
            "start_date": h.start_date,
            "end_date": h.end_date,
            "delay_days": h.delay_days,
            "status": h.status,
            "remarks": h.remarks,
            "raised_by": h.raised_by,
        })
    return rows


# ── Generating ───────────────────────────────────────────────────────────────

async def generate(
    db: Session,
    user: AuthUser,
    project_id: int | None,
    project_name: str | None,
    files: list[tuple[str, bytes]],
    report_month: str | None,
    month_confirmed: bool,
) -> tuple[str, list[dict], list[str], dict]:
    """`project_id`: a project the user chose in the app. Otherwise `project_name`: the Project
    Name in the files, as the user confirmed it. Returns (job_id, output file infos, warnings,
    saved report dict). Raises MPRValidationError with every problem found."""
    inputs, errors, warnings = await asyncio.to_thread(
        validate_mpr_inputs, files, report_month, month_confirmed)

    project = None
    confirmed = (project_name or "").strip()
    if project_id:
        project = db.get(Project, project_id)
        if project is None:
            errors.insert(0, {"slot": GENERAL, "code": "no_project",
                              "message": "The chosen project is no longer in the app."})
        elif project.status != "active":
            errors.insert(0, {"slot": GENERAL, "code": "project_archived",
                              "message": f"The project “{project.name}” is archived."})
    elif confirmed:
        if inputs and norm_name(confirmed) != norm_name(inputs["project"]):
            errors.insert(0, {"slot": GENERAL, "code": "project_not_confirmed",
                              "message": f"You confirmed “{confirmed}”, but the files are for "
                                         f"“{inputs['project']}”. Confirm the project again."})
    else:
        errors.insert(0, {"slot": GENERAL, "code": "no_project",
                          "message": "Confirm the project name from the files, or choose a "
                                     "project in the app."})
    if errors:
        raise MPRValidationError(errors)

    messages = [w["message"] for w in warnings]
    erp_project = inputs["project"]
    if project is None:
        project = find_project(db, erp_project)  # link to the app project of the same name
    elif norm_name(erp_project) != norm_name(project.name):
        messages.insert(0, f"The files are for “{erp_project}” but the MPR is saved under the app "
                           f"project “{project.name}”. If that's wrong, generate it again with the "
                           f"right project.")

    month_start, month_end, _label = inputs["month"]
    start, end = month_start.date(), month_end.date()
    month_key = f"{start:%Y-%m}"
    prev = previous_report(db, month_key, erp_project)
    extras = {
        "app_project": project.name if project else None,
        "previous": None if prev is None else {
            "month_label": _month_label(prev.report_month),
            "generated": prev.created_at.strftime("%d-%b-%Y %H:%M") if prev.created_at else "",
            "figures": prev.figures or {"labour": [], "material": []},
        },
        "schedule": schedule_for_month(db, project.id, start, end) if project else [],
        "hindrances": hindrances_for_month(db, project.id, start, end) if project else [],
    }

    job_id, out_dir = excel_service.new_job()
    try:
        path, figures = await asyncio.to_thread(build_mpr, inputs, str(out_dir), extras)
    except Exception:
        excel_service.discard_job(job_id)
        raise

    report = MprReport(
        project_id=project.id if project else None,
        report_month=month_key,
        erp_project_name=erp_project,
        file_name=os.path.basename(path),
        figures=figures,
        warnings=messages,
        created_by=user.display_name or user.email,
    )
    db.add(report)
    db.flush()  # gives report.id, for its folder
    try:
        target = _file_path(report)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
        db.commit()
    except Exception:
        db.rollback()
        shutil.rmtree(_root() / str(report.id), ignore_errors=True)
        excel_service.discard_job(job_id)
        raise

    infos = excel_service.register_outputs(job_id, [path])
    return job_id, infos, messages, report_to_dict(report, project.name if project else None)


# ── History ──────────────────────────────────────────────────────────────────

def list_reports(db: Session, project_id: int | None = None, project_name: str | None = None) -> list[dict]:
    """MPRs of an app project (including earlier ones saved under its name before it was added),
    or of a project name from the ERP files. Newest month first."""
    if project_id is not None:
        project = db.get(Project, project_id)
        if project is None:
            raise HTTPException(404, "Project not found")
        name = norm_name(project.name)
        keep = lambda r: r.project_id == project.id or (r.project_id is None and norm_name(r.erp_project_name) == name)  # noqa: E731
    elif project_name and project_name.strip():
        name = norm_name(project_name)
        keep = lambda r: norm_name(r.erp_project_name) == name  # noqa: E731
    else:
        raise HTTPException(422, "Give project_id or project_name")
    projects = {p.id: p.name for p in db.query(Project)}
    reports = (
        db.query(MprReport)
        .order_by(MprReport.report_month.desc(), MprReport.created_at.desc(), MprReport.id.desc())
        .all()
    )
    return [report_to_dict(r, projects.get(r.project_id)) for r in reports if keep(r)]


def report_file(db: Session, report_id: int) -> tuple[Path, str]:
    report = db.get(MprReport, report_id)
    if report is None:
        raise HTTPException(404, "MPR not found")
    path = _file_path(report)
    if not path.exists():
        raise HTTPException(404, "The MPR file is no longer on the server")
    return path, report.file_name
