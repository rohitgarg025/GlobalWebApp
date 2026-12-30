"""Sub-project master. Project members read, project admins write, global admins import."""
import json

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.db.models import AuthUser
from app.services import project_access as access
from app.services import project_service, sub_project_import
from app.services import sub_project_service as svc
from app.services.auth_deps import get_current_user, require_admin
from app.services.project_access import ADMIN, VIEWER, require_project_role

router = APIRouter(prefix="/api", tags=["sub-projects"])


class SubProjectCreate(BaseModel):
    name: str
    code: str | None = None


class SubProjectUpdate(BaseModel):
    """Only the fields sent are changed; send null to clear the code."""
    name: str | None = None
    code: str | None = None
    status: str | None = None


@router.get("/sub-projects")
def list_all(
    include_archived: bool = Query(False),
    db: Session = Depends(get_db),
    user: AuthUser = Depends(get_current_user),
):
    """Sub-projects of every project the user may open."""
    return svc.list_sub_projects(db, access.accessible_project_ids(db, user), include_archived)


@router.get("/projects/{project_id}/sub-projects")
def list_of_project(
    project_id: int,
    include_archived: bool = Query(False),
    db: Session = Depends(get_db),
    _: AuthUser = Depends(require_project_role(VIEWER)),
):
    return svc.list_sub_projects(db, {project_id}, include_archived)


@router.post("/projects/{project_id}/sub-projects", status_code=201)
def create(
    project_id: int,
    body: SubProjectCreate,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(require_project_role(ADMIN)),
):
    project = project_service.get_project(db, project_id)
    return svc.create(db, project, body.name, body.code, user.display_name or user.email)


@router.patch("/sub-projects/{sub_project_id}")
def update(
    sub_project_id: int,
    body: SubProjectUpdate,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(get_current_user),
):
    s = svc.get(db, sub_project_id)
    access.check(db, user, s.project_id, ADMIN)
    return svc.update(db, s, body.model_dump(exclude_unset=True))


@router.delete("/sub-projects/{sub_project_id}", status_code=204)
def delete(
    sub_project_id: int,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(get_current_user),
):
    s = svc.get(db, sub_project_id)
    access.check(db, user, s.project_id, ADMIN)
    svc.delete(db, s)


# ─── Import of the ERP's Sub Project Master ─────────────────────────────────

def _mapping(raw: str | None) -> dict:
    """{"<project in the sheet>": <app project id> | "new" | "skip"}"""
    try:
        value = json.loads(raw) if raw else {}
    except ValueError:
        value = None
    if not isinstance(value, dict):
        raise HTTPException(422, "mapping must be a JSON object")
    return value


@router.post("/sub-projects/import/preview")
def import_preview(
    file: UploadFile = File(...),
    mapping: str | None = Form(None),
    db: Session = Depends(get_db),
    _: AuthUser = Depends(require_admin),
):
    return sub_project_import.preview(db, file.file.read(), _mapping(mapping))


@router.post("/sub-projects/import/commit")
def import_commit(
    file: UploadFile = File(...),
    mapping: str | None = Form(None),
    db: Session = Depends(get_db),
    user: AuthUser = Depends(require_admin),
):
    return sub_project_import.commit(db, file.file.read(), _mapping(mapping), user)
