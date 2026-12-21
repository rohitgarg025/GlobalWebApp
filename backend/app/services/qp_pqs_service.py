"""Create PQS (Planned Quantity Sheet): one sheet per project per FY quarter.

The sheet is a list of blocks. Each block is
  * a high-level row: a work item from quarterly_plan_service.ITEMS, picked by a user with
    all-project access (head office), who also adds and removes blocks;
  * low-level rows under it, typed by the project team (project role editor or above), with
    planned / achieved quantities, schedule dates and remarks;
  * a Total row, never stored: the sum of the low-level rows.

Saving a sheet also writes each block's monthly totals into qp_plan_values, so the
Summary Sheet shows what the PQS says.

Planning locks on the quarter's first day, or earlier on the submission date head office
sets, whichever comes first. From then on only an admin changes the plan: the work items,
the rows and their planned quantities. The project team still fills achieved quantities,
schedule dates and remarks.
"""
from __future__ import annotations

from datetime import date, datetime

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.db.models import AuthUser, Project, QpPlan, QpPlanMonth, QpPlanValue, QpPqsRow, QpPqsSheet
from app.services import quarterly_plan_service as qp
from app.services.project_access import EDITOR, has_all_projects, is_global_admin, project_role, rank

_MONTHS_LONG = ["January", "February", "March", "April", "May", "June", "July", "August",
                "September", "October", "November", "December"]
_PLAN = ("plan_m1", "plan_m2", "plan_m3")
_ACH = ("ach_m1", "ach_m2", "ach_m3")


def item_options() -> list[dict]:
    """High-level choices: the Summary Sheet work items, without derived totals."""
    return [{"key": k, "label": label, "unit": unit} for k, label, unit in qp.ITEMS if k not in qp.DERIVED]


_ITEM = {o["key"]: o for o in item_options()}


def default_period(today: date | None = None) -> tuple[int, int]:
    """The current quarter, or the next one once its last month has started (plans are made ahead)."""
    today = today or _today()
    fy, q = qp.fy_quarter_of(today)
    last_month = int(qp.quarter_months(fy, q)[2].split("-")[1])
    if today.month == last_month:
        return (fy, q + 1) if q < 4 else (fy + 1, 1)
    return fy, q


def period_info(fy_year: int, quarter: int) -> dict:
    months = qp.quarter_months(fy_year, quarter)
    names = [_MONTHS_LONG[int(m.split("-")[1]) - 1] for m in months]
    years = sorted({m.split("-")[0] for m in months})
    return {
        "fy_year": fy_year,
        "quarter": quarter,
        "label": qp.quarter_label(fy_year, quarter),
        "title": f"Planned Quantity Sheet for {'. '.join(n[:3] for n in names[:2])}. & {names[2][:3]}.- {years[-1]}",
        "months": [{"month": m, "name": n, "year": int(m.split("-")[0])} for m, n in zip(months, names)],
    }


def options(db: Session, user: AuthUser, today: date | None = None) -> dict:
    """Projects the user can open, period choices and the default period."""
    cur_fy, _ = qp.current_period(today)
    fy, q = default_period(today)
    return {
        "projects": [{"id": p.id, "name": p.name, "code": p.code}
                     for p in qp._visible_projects(db, user)],
        "fy_options": [{"fy_year": y, "label": qp.fy_label(y)} for y in range(cur_fy + 1, cur_fy - 4, -1)],
        "default": {"fy_year": fy, "quarter": q},
        "items": item_options(),
        "all_projects": has_all_projects(db, user),
    }


# ─── read ────────────────────────────────────────────────────────────────────────────────

def _access(db: Session, user: AuthUser, project_id: int) -> tuple[Project, bool, bool]:
    """(project, may set work items, may fill rows).

    Admin does both. Head office (all-project access) only sets the work items. A project
    manager (editor or above on the project, given by an admin) only fills the rows."""
    project = db.query(Project).filter(Project.id == project_id).first()
    role = project_role(db, user, project_id) if project else None
    if project is None or role is None:
        raise HTTPException(404, "Project not found or not shared with you.")
    if is_global_admin(db, user):
        return project, True, True
    if has_all_projects(db, user):
        return project, True, False
    return project, False, rank(role) >= rank(EDITOR)


def _today() -> date:
    return date.today()


def quarter_start(fy_year: int, quarter: int) -> date:
    return date.fromisoformat(qp.quarter_months(fy_year, quarter)[0] + "-01")


def plan_lock(fy_year: int, quarter: int, submission: date | None, today: date | None = None) -> str | None:
    """Why the planned quantities can no longer be changed, or None while they still can."""
    today = today or _today()
    start = quarter_start(fy_year, quarter)
    reached = [(start, f"the quarter started on {start:%d/%m/%Y}")]
    if submission is not None:
        reached.append((submission, f"the submission date ({submission:%d/%m/%Y}) has been reached"))
    reached = [r for r in reached if today >= r[0]]
    return min(reached)[1] if reached else None  # the earlier of the two


def _locked_error(reason: str) -> HTTPException:
    return HTTPException(403, f"Planning is locked because {reason}. Only an admin can change the plan now.")


def _plan(db: Session, project_id: int, fy_year: int, quarter: int) -> QpPlan | None:
    return (db.query(QpPlan)
            .filter(QpPlan.project_id == project_id, QpPlan.fy_year == fy_year, QpPlan.quarter == quarter)
            .first())


def _version(sheet: QpPqsSheet | None) -> str | None:
    return sheet.updated_at.isoformat() if sheet and sheet.updated_at else None


def _row_json(r: QpPqsRow) -> dict:
    return {
        "id": r.id,
        "description": r.description or "",
        "plan": [getattr(r, c) for c in _PLAN],
        "achieved": [getattr(r, c) for c in _ACH],
        "start_date": r.start_date.isoformat() if r.start_date else None,
        "finish_date": r.finish_date.isoformat() if r.finish_date else None,
        "remarks": r.remarks or "",
    }


def _blocks(db: Session, plan_id: int) -> tuple[list[QpPqsRow], dict[int, list[QpPqsRow]]]:
    rows = (db.query(QpPqsRow).filter(QpPqsRow.plan_id == plan_id)
            .order_by(QpPqsRow.position, QpPqsRow.id).all())
    highs = [r for r in rows if r.parent_id is None]
    lows: dict[int, list[QpPqsRow]] = {h.id: [] for h in highs}
    for r in rows:
        if r.parent_id is not None and r.parent_id in lows:
            lows[r.parent_id].append(r)
    return highs, lows


IMPORTED_ROW = "Existing plan data"


def _import_existing(db: Session, plan: QpPlan | None) -> bool:
    """A quarter planned before the PQS (only monthly totals per work item) becomes a sheet:
    one work item per item with data, holding one row with those totals. Runs once."""
    if plan is None or db.query(QpPqsRow.id).filter(QpPqsRow.plan_id == plan.id).first():
        return False
    months = qp.quarter_months(plan.fy_year, plan.quarter)
    by_month = {m.month: m.id for m in db.query(QpPlanMonth).filter(QpPlanMonth.plan_id == plan.id).all()}
    values: dict[str, dict[int, QpPlanValue]] = {}
    if by_month:
        index = {mid: months.index(m) for m, mid in by_month.items() if m in months}
        for v in db.query(QpPlanValue).filter(QpPlanValue.plan_month_id.in_(list(index))).all():
            if v.item_key in _ITEM and (v.planned_qty is not None or v.achieved_qty is not None):
                values.setdefault(v.item_key, {})[index[v.plan_month_id]] = v
    if not values:
        return False
    for pos, key in enumerate(k for k in _ITEM if k in values):
        high = QpPqsRow(plan_id=plan.id, item_key=key, position=pos)
        db.add(high)
        db.flush()
        low = QpPqsRow(plan_id=plan.id, parent_id=high.id, position=0, description=IMPORTED_ROW)
        for i, v in values[key].items():
            setattr(low, _PLAN[i], v.planned_qty)
            setattr(low, _ACH[i], v.achieved_qty)
        db.add(low)
    db.flush()
    return True


def get_sheet(db: Session, user: AuthUser, project_id: int, fy_year: int, quarter: int,
              today: date | None = None) -> dict:
    if quarter not in (1, 2, 3, 4):
        raise HTTPException(400, "Quarter must be 1 to 4.")
    today = today or _today()
    project, can_high, can_low = _access(db, user, project_id)
    plan = _plan(db, project_id, fy_year, quarter)
    if _import_existing(db, plan):
        db.commit()
    sheet = db.query(QpPqsSheet).filter(QpPqsSheet.plan_id == plan.id).first() if plan else None
    blocks = []
    if plan:
        highs, lows = _blocks(db, plan.id)
        for h in highs:
            item = _ITEM.get(h.item_key) or {"key": h.item_key, "label": h.item_key, "unit": ""}
            blocks.append({"id": h.id, "item_key": h.item_key, "label": item["label"], "unit": item["unit"],
                           "rows": [_row_json(r) for r in lows[h.id]]})
    submission = sheet.submission_date if sheet else None
    lock = plan_lock(fy_year, quarter, submission, today)
    open_plan = lock is None or is_global_admin(db, user)
    return {
        "project": {"id": project.id, "name": project.name, "code": project.code},
        "period": period_info(fy_year, quarter),
        "total_area": sheet.total_area if sheet else None,
        "blocks": blocks,
        "items": item_options(),
        "permissions": {
            "edit_high": can_high and open_plan,  # work items
            "edit_low": can_low,  # achieved, schedule dates, remarks
            "edit_plan": can_low and open_plan,  # rows, descriptions, planned quantities
            "set_submission": can_high,
            "delete": can_high and open_plan,
        },
        "quarter_start": quarter_start(fy_year, quarter).isoformat(),
        "submission_date": submission.isoformat() if submission else None,
        "plan_locked": lock is not None,
        "lock_reason": lock,
        "exists": bool(blocks) or sheet is not None,
        "version": _version(sheet),
        "updated_by": sheet.updated_by if sheet else None,
        # the issue date: when the sheet was first saved (today for a sheet not saved yet)
        "sheet_date": (sheet.created_on if sheet and sheet.created_on else today).isoformat(),
        "updated_at": _version(sheet),
    }


# ─── save ────────────────────────────────────────────────────────────────────────────────

def _parse_date(v, where: str) -> date | None:
    if v in (None, ""):
        return None
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        raise HTTPException(400, f"{where}: '{v}' is not a date.")


def _qty(v, where: str) -> float | None:
    if v in (None, ""):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        raise HTTPException(400, f"{where}: '{v}' is not a number.")
    if f < 0:
        raise HTTPException(400, f"{where}: quantities cannot be negative.")
    return f


def _three(values, where: str) -> list[float | None]:
    values = list(values or [])[:3]
    values += [None] * (3 - len(values))
    return [_qty(v, where) for v in values]


def _apply_low(db: Session, plan_id: int, high: QpPqsRow, rows: list[dict], label: str) -> None:
    for old in db.query(QpPqsRow).filter(QpPqsRow.parent_id == high.id).all():
        db.delete(old)
    for i, r in enumerate(rows):
        where = f"{label}, row {chr(ord('a') + i) if i < 26 else i + 1}"
        desc = (r.get("description") or "").strip()
        if not desc:
            raise HTTPException(400, f"{where}: type a work description or remove the row.")
        start = _parse_date(r.get("start_date"), where)
        finish = _parse_date(r.get("finish_date"), where)
        if start and finish and finish < start:
            raise HTTPException(400, f"{where}: finish date is before the start date.")
        plan_v = _three(r.get("plan"), where)
        ach_v = _three(r.get("achieved"), where)
        row = QpPqsRow(plan_id=plan_id, parent_id=high.id, position=i, description=desc,
                       start_date=start, finish_date=finish,
                       remarks=(r.get("remarks") or "").strip() or None)
        for c, v in zip(_PLAN, plan_v):
            setattr(row, c, v)
        for c, v in zip(_ACH, ach_v):
            setattr(row, c, v)
        db.add(row)


def _apply_low_locked(db: Session, high: QpPqsRow, rows: list[dict], label: str) -> None:
    """After the lock the rows stay as planned: only achieved quantities, schedule dates and
    remarks change, in place."""
    stored = {r.id: r for r in db.query(QpPqsRow).filter(QpPqsRow.parent_id == high.id).all()}
    ids = [r.get("id") for r in rows]
    if None in ids or sorted(ids) != sorted(stored):
        raise HTTPException(403, f"{label}: planning is locked, so rows can't be added or removed.")
    for i, r in enumerate(rows):
        row = stored[r["id"]]
        where = f"{label}, row {chr(ord('a') + row.position) if row.position < 26 else row.position + 1}"
        if (r.get("description") or "").strip() != (row.description or ""):
            raise HTTPException(403, f"{where}: planning is locked, so the work description can't change.")
        planned = _three(r.get("plan"), where)
        for c, v in zip(_PLAN, planned):
            old = getattr(row, c)
            if (old is None) != (v is None) or (old is not None and abs(old - v) > 1e-9):
                raise HTTPException(403, f"{where}: planning is locked, so planned quantities can't change.")
        start = _parse_date(r.get("start_date"), where)
        finish = _parse_date(r.get("finish_date"), where)
        if start and finish and finish < start:
            raise HTTPException(400, f"{where}: finish date is before the start date.")
        for c, v in zip(_ACH, _three(r.get("achieved"), where)):
            setattr(row, c, v)
        row.start_date, row.finish_date = start, finish
        row.remarks = (r.get("remarks") or "").strip() or None


def save_sheet(db: Session, user: AuthUser, project_id: int, fy_year: int, quarter: int, body: dict,
               today: date | None = None) -> dict:
    """Save what the user may change and keep the rest as stored.

    Head office (all-project access) sets the high-level blocks; the project team (editor or
    above) sets the area and the low-level rows. A user with both does both. body["version"]
    must be the version the user loaded, so two people never overwrite each other unseen."""
    if quarter not in (1, 2, 3, 4):
        raise HTTPException(400, "Quarter must be 1 to 4.")
    _, can_high, can_low = _access(db, user, project_id)
    if not (can_high or can_low):
        raise HTTPException(403, "You can view this sheet but not change it.")
    today = today or _today()
    who = user.display_name or user.email

    plan = _plan(db, project_id, fy_year, quarter)
    _import_existing(db, plan)
    if plan is None:
        plan = QpPlan(project_id=project_id, fy_year=fy_year, quarter=quarter, created_by=who)
        db.add(plan)
        db.flush()
    sheet = db.query(QpPqsSheet).filter(QpPqsSheet.plan_id == plan.id).first()
    if _version(sheet) != (body.get("version") or None):
        by = f" by {sheet.updated_by}" if sheet and sheet.updated_by else ""
        raise HTTPException(409, f"This sheet was changed{by} after you opened it. Reload to see the latest, then make your change again.")
    if sheet is None:
        sheet = QpPqsSheet(plan_id=plan.id, created_on=today)
        db.add(sheet)

    # the lock as it stood when the sheet was opened; only an admin works past it
    lock = plan_lock(fy_year, quarter, sheet.submission_date, today)
    frozen = lock is not None and not is_global_admin(db, user)
    if can_high and "submission_date" in body:
        sheet.submission_date = _parse_date(body.get("submission_date"), "Submission date")

    highs, _ = _blocks(db, plan.id)
    by_id = {h.id: h for h in highs}
    old_keys = {h.item_key for h in highs}
    sent = body.get("blocks") or []

    # 1. the high-level blocks
    if can_high and frozen and [b.get("item_key") for b in sent] != [h.item_key for h in highs]:
        raise _locked_error(lock)
    if can_high and not frozen:
        seen: set[str] = set()
        final: list[tuple[QpPqsRow, dict]] = []
        for pos, b in enumerate(sent):
            key = b.get("item_key")
            if key not in _ITEM:
                raise HTTPException(400, f"Work item {pos + 1}: choose a work description from the list.")
            if key in seen:
                raise HTTPException(400, f"{_ITEM[key]['label']} is in the sheet twice.")
            seen.add(key)
            high = by_id.pop(b.get("id"), None) if b.get("id") is not None else None
            if high is None:  # a block sent without id takes over a stored block of the same item
                high = next((h for h in by_id.values() if h.item_key == key), None)
                if high is not None:
                    by_id.pop(high.id)
            if high is None:
                high = QpPqsRow(plan_id=plan.id, item_key=key, position=pos)
                db.add(high)
                db.flush()
            high.item_key, high.position = key, pos
            final.append((high, b))
        for gone in by_id.values():
            for low in db.query(QpPqsRow).filter(QpPqsRow.parent_id == gone.id).all():
                db.delete(low)
            db.delete(gone)
    else:
        sent_by_id = {b.get("id"): b for b in sent if b.get("id") is not None}
        final = [(h, sent_by_id.get(h.id)) for h in highs]

    # 2. the project team's part
    if can_low:
        if not frozen:
            sheet.total_area = _qty(body.get("total_area"), "Total project area")
        for high, b in final:
            if b is None:
                continue
            label = _ITEM[high.item_key]["label"]
            if frozen:
                _apply_low_locked(db, high, b.get("rows") or [], label)
            else:
                _apply_low(db, plan.id, high, b.get("rows") or [], label)

    sheet.updated_by = who
    sheet.updated_at = datetime.utcnow()
    db.flush()
    _sync_summary(db, plan, old_keys)
    db.commit()
    return get_sheet(db, user, project_id, fy_year, quarter, today)


def delete_sheet(db: Session, user: AuthUser, project_id: int, fy_year: int, quarter: int,
                 version: str | None) -> dict:
    """Delete the quarter's planning data for the project: the sheet and its Summary Sheet
    numbers. Head office and admin only."""
    _, can_high, _ = _access(db, user, project_id)
    if not can_high:
        raise HTTPException(403, "Only head office or an admin can delete a quarter's planning data.")
    plan = _plan(db, project_id, fy_year, quarter)
    if plan is None:
        raise HTTPException(404, "There is no planning data for this quarter.")
    sheet = db.query(QpPqsSheet).filter(QpPqsSheet.plan_id == plan.id).first()
    if _version(sheet) != (version or None):
        by = f" by {sheet.updated_by}" if sheet and sheet.updated_by else ""
        raise HTTPException(409, f"This sheet was changed{by} after you opened it. Reload it before deleting.")
    lock = plan_lock(fy_year, quarter, sheet.submission_date if sheet else None, _today())
    if lock is not None and not is_global_admin(db, user):
        raise _locked_error(lock)
    month_ids = [m.id for m in db.query(QpPlanMonth).filter(QpPlanMonth.plan_id == plan.id).all()]
    if month_ids:
        db.query(QpPlanValue).filter(QpPlanValue.plan_month_id.in_(month_ids)).delete(synchronize_session=False)
    db.query(QpPlanMonth).filter(QpPlanMonth.plan_id == plan.id).delete(synchronize_session=False)
    db.query(QpPqsRow).filter(QpPqsRow.plan_id == plan.id, QpPqsRow.parent_id.isnot(None)).delete(synchronize_session=False)
    db.query(QpPqsRow).filter(QpPqsRow.plan_id == plan.id).delete(synchronize_session=False)
    db.query(QpPqsSheet).filter(QpPqsSheet.plan_id == plan.id).delete(synchronize_session=False)
    db.delete(plan)
    db.commit()
    return get_sheet(db, user, project_id, fy_year, quarter)


def _sync_summary(db: Session, plan: QpPlan, old_keys: set[str]) -> None:
    """Each block's monthly totals become that item's plan / achieved in the Summary Sheet.
    Items taken out of the sheet are cleared; items never in the sheet are left alone."""
    highs, lows = _blocks(db, plan.id)
    totals: dict[str, tuple[list, list]] = {}
    for h in highs:
        p, a = [None, None, None], [None, None, None]
        for r in lows[h.id]:
            for i in range(3):
                pv, av = getattr(r, _PLAN[i]), getattr(r, _ACH[i])
                if pv is not None:
                    p[i] = (p[i] or 0.0) + pv
                if av is not None:
                    a[i] = (a[i] or 0.0) + av
        totals[h.item_key] = (p, a)
    removed = old_keys - set(totals)
    for i, month in enumerate(qp.quarter_months(plan.fy_year, plan.quarter)):
        pm = db.query(QpPlanMonth).filter(QpPlanMonth.plan_id == plan.id, QpPlanMonth.month == month).first()
        if pm is None:
            pm = QpPlanMonth(plan_id=plan.id, month=month)
            db.add(pm)
            db.flush()
        values = {v.item_key: v for v in db.query(QpPlanValue).filter(QpPlanValue.plan_month_id == pm.id).all()}
        for key in removed:
            if key in values:
                db.delete(values[key])
        for key, (p, a) in totals.items():
            v = values.get(key)
            if p[i] is None and a[i] is None:
                if v is not None:
                    db.delete(v)
                continue
            if v is None:
                v = QpPlanValue(plan_month_id=pm.id, item_key=key)
                db.add(v)
            v.planned_qty, v.achieved_qty = p[i], a[i]
