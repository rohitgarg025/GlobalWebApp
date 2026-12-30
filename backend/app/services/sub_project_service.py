"""Sub-project master: the blocks / buildings / phases of each project.

Every project has at least one active sub-project. A project with a single building, or with
no block distinction, has one that carries the project's own name; it is made with the
project and renamed with it.
"""
from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.db.models import Project, SubProject

ACTIVE, ARCHIVED = "active", "archived"


def clean(text) -> str:
    """Trimmed, with runs of spaces made one."""
    return " ".join(str(text or "").split())


def norm(text) -> str:
    """For comparing names and codes: case and extra spaces don't matter."""
    return clean(text).casefold()


def to_dict(s: SubProject, project: Project) -> dict:
    return {
        "id": s.id,
        "project_id": project.id,
        "project_name": project.name,
        "name": s.name,
        "code": s.code,
        "status": s.status,
        "is_whole_project": norm(s.name) == norm(project.name),
        "created_at": s.created_at.isoformat() if s.created_at else None,
        "created_by": s.created_by,
    }


def add_default(db: Session, project: Project, created_by: str | None = None) -> SubProject:
    """The sub-project that stands for the whole project. The caller commits."""
    s = SubProject(project_id=project.id, name=project.name, status=ACTIVE, created_by=created_by)
    db.add(s)
    return s


def follow_project_rename(db: Session, project: Project, old_name: str) -> None:
    """Rename the sub-project that carries the project's name along with the project, unless a
    block already has the new name. The caller commits."""
    subs = db.query(SubProject).filter_by(project_id=project.id).all()
    same = next((s for s in subs if norm(s.name) == norm(old_name)), None)
    if same and not any(s is not same and norm(s.name) == norm(project.name) for s in subs):
        same.name = project.name


def list_sub_projects(db: Session, project_ids: set[int] | None = None,
                      include_archived: bool = False) -> list[dict]:
    """By project, then name, with the one named after the project first. `project_ids` None
    means every project. Without archived: neither archived sub-projects nor archived projects."""
    q = db.query(SubProject, Project).join(Project, Project.id == SubProject.project_id)
    if project_ids is not None:
        q = q.filter(SubProject.project_id.in_(project_ids))
    if not include_archived:
        q = q.filter(SubProject.status == ACTIVE, Project.status == "active")
    rows = [to_dict(s, p) for s, p in q.all()]
    return sorted(rows, key=lambda r: (norm(r["project_name"]), r["project_id"],
                                       not r["is_whole_project"], norm(r["name"])))


def get(db: Session, sub_project_id: int) -> SubProject:
    s = db.get(SubProject, sub_project_id)
    if s is None:
        raise HTTPException(404, "Sub-project not found")
    return s


def _check_name(db: Session, project_id: int, name: str | None, ignore_id: int | None = None) -> str:
    name = clean(name)
    if not name:
        raise HTTPException(422, "Sub-project name is required")
    for s in db.query(SubProject).filter_by(project_id=project_id):
        if s.id != ignore_id and norm(s.name) == norm(name):
            raise HTTPException(400, f"This project already has a sub-project '{s.name}'")
    return name


def _check_code(db: Session, code: str | None, ignore_id: int | None = None) -> str | None:
    code = clean(code) or None
    if code:
        clash = (db.query(SubProject)
                 .filter(func.lower(SubProject.code) == code.lower(), SubProject.id != (ignore_id or 0))
                 .first())
        if clash:
            raise HTTPException(400, f"Sub-project code '{code}' is already used")
    return code


def _keep_one_active(db: Session, s: SubProject) -> None:
    others = (db.query(SubProject)
              .filter(SubProject.project_id == s.project_id, SubProject.id != s.id,
                      SubProject.status == ACTIVE).count())
    if s.status == ACTIVE and not others:
        raise HTTPException(422, "A project needs at least one active sub-project. "
                                 "Rename this one, or add another first.")


def create(db: Session, project: Project, name: str, code: str | None, created_by: str | None) -> dict:
    s = SubProject(project_id=project.id, name=_check_name(db, project.id, name),
                   code=_check_code(db, code), status=ACTIVE, created_by=created_by)
    db.add(s)
    db.commit()
    db.refresh(s)
    return to_dict(s, project)


def update(db: Session, s: SubProject, changes: dict) -> dict:
    """Only the fields in `changes` (name, code, status) are touched; a null code clears it."""
    if "name" in changes:
        s.name = _check_name(db, s.project_id, changes["name"], s.id)
    if "code" in changes:
        s.code = _check_code(db, changes["code"], s.id)
    if "status" in changes:
        if changes["status"] not in (ACTIVE, ARCHIVED):
            raise HTTPException(422, "Status must be active or archived")
        if changes["status"] == ARCHIVED:
            _keep_one_active(db, s)
        s.status = changes["status"]
    db.commit()
    db.refresh(s)
    return to_dict(s, db.get(Project, s.project_id))


def delete(db: Session, s: SubProject) -> None:
    _keep_one_active(db, s)
    db.delete(s)
    db.commit()
