"""Progress against the schedule: dated, cumulative entries per activity.

The user types either % complete or quantity done; the other is worked out from the
activity's planned quantity. The latest entry is cached on the activity, and actual
start/finish move the activity's bars (see schedule_service._recalculate).
"""
from __future__ import annotations

from datetime import date

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.db.models import PmActivity, PmProgressEntry
from app.services.project_service import require_active_project
from app.services.schedule_service import _d, _iso, _recalculate, get_schedule


def _num(value, field: str, ref: str, errors: list) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        errors.append({"ref": ref, "field": field, "message": f"{field} must be a number"})
        return None


def _refresh_cache(db: Session, act: PmActivity) -> None:
    latest = (
        db.query(PmProgressEntry)
        .filter_by(activity_id=act.id)
        .order_by(PmProgressEntry.as_of_date.desc())
        .first()
    )
    act.percent_complete = latest.percent_complete if latest else None
    act.qty_done = latest.qty_done if latest else None


def save_progress(
    db: Session,
    project_id: int,
    as_of_date: date | str,
    entries: list[dict],
    created_by: str | None,
) -> dict:
    """Record progress for many activities as of one date (re-saving a date overwrites it)."""
    require_active_project(db, project_id)
    as_of = _d(as_of_date)
    acts = {a.id: a for a in db.query(PmActivity).filter_by(project_id=project_id).all()}
    errors: list[dict] = []

    for e in entries:
        ref = str(e.get("activity_id"))
        act = acts.get(e.get("activity_id"))
        if act is None:
            errors.append({"ref": ref, "field": None, "message": "Activity not found"})
            continue
        if act.row_type == "group":
            errors.append({"ref": ref, "field": None,
                           "message": "Progress of a group is rolled up from its activities"})
            continue
        pct = _num(e.get("percent_complete"), "% complete", ref, errors)
        qty = _num(e.get("qty_done"), "Qty done", ref, errors)
        planned = act.quantity or 0
        if qty is not None and pct is None:
            if planned <= 0:
                errors.append({"ref": ref, "field": "qty_done",
                               "message": "Planned quantity is not set; enter % complete instead"})
                continue
            pct = qty / planned * 100
        elif pct is not None and qty is None and planned > 0:
            qty = planned * pct / 100
        if qty is not None and qty < 0:
            errors.append({"ref": ref, "field": "qty_done", "message": "Qty done cannot be negative"})
            continue
        if pct is not None and pct < 0:
            errors.append({"ref": ref, "field": "percent_complete",
                           "message": "% complete cannot be negative"})
            continue
        if pct is not None:
            pct = round(min(pct, 100.0), 2)

        entry = (
            db.query(PmProgressEntry)
            .filter_by(activity_id=act.id, as_of_date=as_of)
            .first()
        )
        if pct is None and entry is None:
            pct = act.percent_complete or 0
            qty = act.qty_done
        if entry is None:
            entry = PmProgressEntry(
                project_id=project_id, activity_id=act.id, as_of_date=as_of,
                created_by=created_by,
            )
            db.add(entry)
        if pct is not None:
            entry.percent_complete = pct
            entry.qty_done = round(qty, 4) if qty is not None else None
        if "remarks" in e:
            entry.remarks = (e.get("remarks") or "").strip() or None
        db.flush()

        # Actual dates: typed values win; otherwise inferred from the % reached.
        latest_pct = pct if pct is not None else (act.percent_complete or 0)
        if "actual_start" in e:
            act.actual_start = _d(e["actual_start"]) if e.get("actual_start") else None
        elif latest_pct > 0 and act.actual_start is None:
            # Assume it started as planned, unless the plan says it hasn't started yet.
            act.actual_start = min(act.start_date, as_of)
        if "actual_finish" in e:
            act.actual_finish = _d(e["actual_finish"]) if e.get("actual_finish") else None
        elif latest_pct >= 100 and act.actual_finish is None:
            act.actual_finish = as_of
        elif latest_pct < 100 and pct is not None:
            act.actual_finish = None
        if latest_pct == 0 and pct is not None and "actual_start" not in e:
            act.actual_start = None
        if act.actual_start and act.actual_finish and act.actual_finish < act.actual_start:
            errors.append({"ref": ref, "field": "actual_finish",
                           "message": "Actual finish is before actual start"})
            continue
        _refresh_cache(db, act)

    if errors:
        db.rollback()
        raise HTTPException(422, {"errors": errors})
    db.flush()
    _recalculate(db, project_id)
    db.commit()
    return get_schedule(db, project_id)


def progress_history(db: Session, activity_id: int) -> list[dict]:
    act = db.query(PmActivity).filter_by(id=activity_id).first()
    if not act:
        raise HTTPException(404, "Activity not found")
    rows = (
        db.query(PmProgressEntry)
        .filter_by(activity_id=activity_id)
        .order_by(PmProgressEntry.as_of_date)
        .all()
    )
    return [
        {
            "as_of_date": _iso(r.as_of_date),
            "percent_complete": r.percent_complete,
            "qty_done": r.qty_done,
            "remarks": r.remarks,
            "created_by": r.created_by,
        }
        for r in rows
    ]
