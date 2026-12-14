import json
from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.db.models import AuthUser, PmActivity
from app.services import schedule_service as svc
from app.services import schedule_import, schedule_progress, schedule_revisions
from app.services.schedule_export import export_schedule
from app.services.auth_deps import require_module
from app.services.modules import MODULE_PROJECT_SCHEDULE
from app.services.project_access import project_guard, via

router = APIRouter(
    prefix="/api/project-schedule",
    tags=["project-schedule"],
    dependencies=[
        Depends(require_module(MODULE_PROJECT_SCHEDULE)),
        Depends(project_guard(resolvers={"activity_id": via(PmActivity)})),
    ],
)


class ActivityCreate(BaseModel):
    name: str
    # COD is system-generated; any value sent by an older client is ignored.
    code: str | None = None
    row_type: str = "activity"  # activity | group
    duration_days: int | None = None  # groups roll up from children
    start_date: date | None = None
    parent_id: int | None = None
    floor_id: int | None = None
    predecessor_id: int | None = None
    lag_days: int = 0
    quantity: float | None = None
    unit: str | None = None


class ActivityUpdate(BaseModel):
    name: str | None = None
    duration_days: int | None = None
    start_date: date | None = None
    start_mode: str | None = None
    predecessor_id: int | None = None
    lag_days: int | None = None
    quantity: float | None = None
    unit: str | None = None
    clear_predecessor: bool = False
    clear_quantity: bool = False
    parent_id: int | None = None
    clear_parent: bool = False
    floor_id: int | None = None


class ReorderBody(BaseModel):
    activity_ids: list[int]


class PredRef(BaseModel):
    ref: str | None = None  # row id, or the client temp id of a new row
    code: str | None = None  # or the activity code
    type: str = "FS"
    lag: int = 0


class BulkRow(BaseModel):
    ref: str
    row_type: str = "activity"
    name: str = ""
    parent_ref: str | None = None
    floor_id: int | None = None
    duration_days: int | None = None
    start_date: date | None = None
    predecessors: list[PredRef] = Field(default_factory=list)
    quantity: float | None = None
    unit: str | None = None


class BulkBody(BaseModel):
    upserts: list[BulkRow] = Field(default_factory=list)
    deletes: list[int] = Field(default_factory=list)
    order: list[str] | None = None


class ProgressRow(BaseModel):
    activity_id: int
    percent_complete: float | None = None
    qty_done: float | None = None
    actual_start: date | None = None
    actual_finish: date | None = None
    remarks: str | None = None


class ProgressBody(BaseModel):
    as_of_date: date
    entries: list[ProgressRow]


class RevisionBody(BaseModel):
    action: str  # freeze_baseline | start_revision | publish | discard
    reason: str | None = None


def _user_name(user: AuthUser) -> str | None:
    return user.display_name or user.email


@router.get("/projects/{project_id}/schedule")
def get_schedule(project_id: int, compare_rev_id: int | None = None, db: Session = Depends(get_db)):
    return svc.get_schedule(db, project_id, compare_rev_id)


@router.post("/projects/{project_id}/schedule/bulk")
def bulk_save(
    project_id: int,
    body: BulkBody,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(require_module(MODULE_PROJECT_SCHEDULE)),
):
    upserts = []
    for row in body.upserts:
        d = row.model_dump()
        d["start_date"] = row.start_date.isoformat() if row.start_date else None
        # Only rows that list predecessors explicitly replace their links.
        if "predecessors" not in row.model_fields_set:
            d.pop("predecessors")
        upserts.append(d)
    return svc.bulk_save(db, project_id, upserts, body.deletes, body.order, _user_name(user))


@router.post("/projects/{project_id}/progress")
def save_progress(
    project_id: int,
    body: ProgressBody,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(require_module(MODULE_PROJECT_SCHEDULE)),
):
    entries = [e.model_dump(exclude_unset=True) for e in body.entries]
    return schedule_progress.save_progress(
        db, project_id, body.as_of_date, entries, _user_name(user)
    )


@router.get("/activities/{activity_id}/progress")
def progress_history(activity_id: int, db: Session = Depends(get_db)):
    return schedule_progress.progress_history(db, activity_id)


@router.post("/projects/{project_id}/schedule/revisions")
def revision_action(
    project_id: int,
    body: RevisionBody,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(require_module(MODULE_PROJECT_SCHEDULE)),
):
    return schedule_revisions.revision_action(
        db, project_id, body.action, body.reason, _user_name(user)
    )


@router.get("/projects/{project_id}/schedule/revisions/{revision_id}")
def get_revision(project_id: int, revision_id: int, db: Session = Depends(get_db)):
    return schedule_revisions.get_revision(db, project_id, revision_id)


def _mapping(raw: str | None) -> dict[str, Any] | None:
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        raise HTTPException(422, "mapping must be JSON")
    return {k: (int(v) if v is not None else None) for k, v in data.items()}


@router.post("/projects/{project_id}/schedule/import/preview")
async def import_preview(
    project_id: int,
    file: UploadFile = File(...),
    mapping: str | None = Form(None),
    db: Session = Depends(get_db),
):
    return schedule_import.preview(db, project_id, await file.read(), _mapping(mapping))


@router.post("/projects/{project_id}/schedule/import/commit")
async def import_commit(
    project_id: int,
    file: UploadFile = File(...),
    mode: str = Form("append"),
    mapping: str | None = Form(None),
    db: Session = Depends(get_db),
    user: AuthUser = Depends(require_module(MODULE_PROJECT_SCHEDULE)),
):
    return schedule_import.commit(
        db, project_id, await file.read(), _mapping(mapping), mode, _user_name(user)
    )


@router.get("/schedule/import/template")
def import_template():
    return Response(
        content=schedule_import.template(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="schedule_template.xlsx"'},
    )


@router.get("/projects/{project_id}/schedule/export")
def export_schedule_excel(project_id: int, db: Session = Depends(get_db)):
    data, filename = export_schedule(db, project_id)
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/projects/{project_id}/activities", status_code=201)
def create_activity(
    project_id: int,
    body: ActivityCreate,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(require_module(MODULE_PROJECT_SCHEDULE)),
):
    return svc.create_activity(
        db,
        project_id,
        body.name,
        body.duration_days,
        body.start_date,
        body.predecessor_id,
        body.lag_days,
        body.quantity,
        body.unit,
        created_by=user.display_name or user.email,
        row_type=body.row_type,
        parent_id=body.parent_id,
        floor_id=body.floor_id,
    )


@router.patch("/activities/{activity_id}")
def update_activity(activity_id: int, body: ActivityUpdate, db: Session = Depends(get_db)):
    return svc.update_activity(
        db,
        activity_id,
        name=body.name,
        duration_days=body.duration_days,
        start_date=body.start_date,
        start_mode=body.start_mode,
        predecessor_id=body.predecessor_id,
        lag_days=body.lag_days,
        quantity=body.quantity,
        unit=body.unit,
        clear_predecessor=body.clear_predecessor,
        clear_quantity=body.clear_quantity,
        parent_id=body.parent_id,
        clear_parent=body.clear_parent,
        floor_id=body.floor_id,
    )


@router.delete("/activities/{activity_id}", status_code=204)
def delete_activity(activity_id: int, db: Session = Depends(get_db)):
    svc.delete_activity(db, activity_id)


@router.put("/projects/{project_id}/activities/reorder")
def reorder(project_id: int, body: ReorderBody, db: Session = Depends(get_db)):
    return svc.reorder_activities(db, project_id, body.activity_ids)
