from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.db.models import AuthUser, ProjectMember, QsFloor
from app.services import project_access as access
from app.services import project_service as svc
from app.services import quantity_sheet_service as floor_svc
from app.services.auth_deps import get_current_user, require_admin
from app.services.project_access import ADMIN, OWNER, VIEWER, require_project_role

router = APIRouter(prefix="/api", tags=["projects"])


class ProjectCreate(BaseModel):
    name: str
    code: str | None = None
    location: str | None = None
    client_name: str | None = None


class ProjectUpdate(BaseModel):
    name: str | None = None
    code: str | None = None
    location: str | None = None
    client_name: str | None = None
    status: str | None = None


@router.get("/projects")
def list_projects(
    include_archived: bool = Query(False),
    db: Session = Depends(get_db),
    user: AuthUser = Depends(get_current_user),
):
    """The projects the user may open, each with `my_role` (global admins: every project)."""
    rows = svc.list_projects(db, include_archived=include_archived)
    if access.is_global_admin(db, user):
        return [{**r, "my_role": OWNER} for r in rows]
    roles = dict(db.query(ProjectMember.project_id, ProjectMember.role)
                 .filter(ProjectMember.user_id == user.id).all())
    if access.has_all_projects(db, user):
        return [{**r, "my_role": access._at_least_viewer(roles.get(r["id"]))} for r in rows]
    return [{**r, "my_role": roles[r["id"]]} for r in rows if r["id"] in roles]


@router.post("/projects", status_code=201)
def create_project(
    body: ProjectCreate,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(require_admin),
):
    project = svc.create_project(
        db,
        body.name,
        body.code,
        body.location,
        body.client_name,
        created_by=user.display_name or user.email,
    )
    # the creator owns it, so it stays theirs even if they stop being a global admin
    db.add(ProjectMember(project_id=project["id"], user_id=user.id, role=OWNER, created_by_id=user.id))
    db.commit()
    return project


@router.patch("/projects/{project_id}")
def update_project(
    project_id: int,
    body: ProjectUpdate,
    db: Session = Depends(get_db),
    _: AuthUser = Depends(require_admin),
):
    return svc.update_project(
        db,
        project_id,
        body.name,
        body.code,
        body.location,
        body.client_name,
        body.status,
    )


@router.post("/projects/{project_id}/archive")
def archive_project(
    project_id: int,
    db: Session = Depends(get_db),
    _: AuthUser = Depends(require_admin),
):
    return svc.archive_project(db, project_id)


@router.delete("/projects/{project_id}", status_code=204)
def delete_project(
    project_id: int,
    db: Session = Depends(get_db),
    _: AuthUser = Depends(require_admin),
):
    svc.delete_project(db, project_id)


# ─── Floor management (project admins write, project members read) ──────────

class FloorCreate(BaseModel):
    name: str
    display_order: int | None = None
    floor_height_m: float | None = Field(None, gt=0)
    built_up_area_sqm: float | None = Field(None, gt=0)


class FloorUpdate(BaseModel):
    """Only the fields sent are changed; send null to clear height or area."""
    name: str | None = None
    floor_height_m: float | None = Field(None, gt=0)
    built_up_area_sqm: float | None = Field(None, gt=0)


class FloorReorder(BaseModel):
    floor_ids: list[int]


@router.get("/projects/{project_id}/floors")
def list_floors(
    project_id: int,
    db: Session = Depends(get_db),
    _: AuthUser = Depends(require_project_role(VIEWER)),
):
    return floor_svc.list_floors(db, project_id)


@router.post("/projects/{project_id}/floors", status_code=201)
def create_floor(
    project_id: int,
    body: FloorCreate,
    db: Session = Depends(get_db),
    _: AuthUser = Depends(require_project_role(ADMIN)),
):
    existing = floor_svc.list_floors(db, project_id)
    order = body.display_order if body.display_order is not None else len(existing)
    return floor_svc.create_floor(
        db, project_id, body.name.strip(), order, body.floor_height_m, body.built_up_area_sqm
    )


@router.patch("/projects/floors/{floor_id}")
def update_floor(
    floor_id: int,
    body: FloorUpdate,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(get_current_user),
):
    floor = db.get(QsFloor, floor_id)
    if floor is None:
        raise HTTPException(404, "Floor not found")
    access.check(db, user, floor.project_id, ADMIN)
    return floor_svc.update_floor(db, floor_id, body.model_dump(exclude_unset=True))


@router.delete("/projects/floors/{floor_id}", status_code=204)
def delete_floor(
    floor_id: int,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(get_current_user),
):
    floor = db.get(QsFloor, floor_id)
    if floor is not None:
        access.check(db, user, floor.project_id, ADMIN)
    floor_svc.delete_floor(db, floor_id)


@router.put("/projects/{project_id}/floors/reorder")
def reorder_floors(
    project_id: int,
    body: FloorReorder,
    db: Session = Depends(get_db),
    _: AuthUser = Depends(require_project_role(ADMIN)),
):
    return floor_svc.reorder_floors(db, project_id, body.floor_ids)


# ─── Project members (who may open the project, and with which role) ────────
#
# Members are listed to every member. Project admins add, change and remove editors and
# viewers; giving, changing or removing the admin or owner role needs an owner (global admins
# count as owners). Nobody changes their own membership, and a project keeps at least one owner
# once it has one.

class MemberAdd(BaseModel):
    email: str
    role: str = VIEWER


class MemberUpdate(BaseModel):
    role: str


def _member_out(m: ProjectMember, u: AuthUser) -> dict:
    return {
        "user_id": u.id,
        "email": u.email,
        "name": u.display_name,
        "picture": u.picture_url,
        "role": m.role,
        "added_at": m.created_at.isoformat() if m.created_at else None,
    }


def _valid_role(role: str) -> str:
    role = (role or "").strip().lower()
    if role not in access.PROJECT_ROLES:
        raise HTTPException(422, f"Unknown project role '{role}'. Valid: {access.PROJECT_ROLES}")
    return role


def _may_manage(db: Session, actor: AuthUser, project_id: int, *roles: str) -> None:
    """Admins manage editors/viewers; touching an admin or owner needs an owner."""
    need = OWNER if any(access.rank(r) >= access.rank(ADMIN) for r in roles) else ADMIN
    access.check(db, actor, project_id, need)


def _last_owner(db: Session, project_id: int, m: ProjectMember) -> bool:
    if m.role != OWNER:
        return False
    owners = db.query(ProjectMember).filter(
        ProjectMember.project_id == project_id, ProjectMember.role == OWNER).count()
    return owners <= 1


def _member(db: Session, project_id: int, user_id: int) -> tuple[ProjectMember, AuthUser]:
    m = access.membership(db, user_id, project_id)
    if m is None:
        raise HTTPException(404, "That user isn't a member of this project.")
    return m, db.get(AuthUser, user_id)


@router.get("/projects/{project_id}/members")
def list_members(
    project_id: int,
    db: Session = Depends(get_db),
    _: AuthUser = Depends(require_project_role(VIEWER)),
):
    svc.get_project(db, project_id)
    rows = (db.query(ProjectMember, AuthUser)
            .join(AuthUser, AuthUser.id == ProjectMember.user_id)
            .filter(ProjectMember.project_id == project_id)
            .order_by(AuthUser.email).all())
    order = {r: i for i, r in enumerate(reversed(access.PROJECT_ROLES))}  # owners first
    return sorted((_member_out(m, u) for m, u in rows), key=lambda x: order[x["role"]])


@router.post("/projects/{project_id}/members", status_code=201)
def add_member(
    project_id: int,
    body: MemberAdd,
    db: Session = Depends(get_db),
    actor: AuthUser = Depends(require_project_role(ADMIN)),
):
    """Add a user who has signed in at least once, by email."""
    svc.get_project(db, project_id)
    role = _valid_role(body.role)
    _may_manage(db, actor, project_id, role)
    email = (body.email or "").strip().lower()
    user = db.query(AuthUser).filter(AuthUser.email == email).first()
    if user is None:
        raise HTTPException(404, f"No account for {email}. They need to sign in to the app once first.")
    if access.membership(db, user.id, project_id):
        raise HTTPException(409, f"{email} is already a member of this project.")
    m = ProjectMember(project_id=project_id, user_id=user.id, role=role, created_by_id=actor.id)
    db.add(m)
    db.commit()
    db.refresh(m)
    return _member_out(m, user)


@router.put("/projects/{project_id}/members/{user_id}")
def update_member(
    project_id: int,
    user_id: int,
    body: MemberUpdate,
    db: Session = Depends(get_db),
    actor: AuthUser = Depends(require_project_role(ADMIN)),
):
    role = _valid_role(body.role)
    if user_id == actor.id:
        raise HTTPException(422, "You cannot change your own project role.")
    m, user = _member(db, project_id, user_id)
    _may_manage(db, actor, project_id, m.role, role)
    if role != OWNER and _last_owner(db, project_id, m):
        raise HTTPException(422, "A project needs at least one owner. Make someone else owner first.")
    m.role = role
    db.commit()
    db.refresh(m)
    return _member_out(m, user)


@router.delete("/projects/{project_id}/members/{user_id}", status_code=204)
def remove_member(
    project_id: int,
    user_id: int,
    db: Session = Depends(get_db),
    actor: AuthUser = Depends(require_project_role(ADMIN)),
):
    if user_id == actor.id:
        raise HTTPException(422, "You cannot remove yourself from a project.")
    m, _ = _member(db, project_id, user_id)
    _may_manage(db, actor, project_id, m.role)
    if _last_owner(db, project_id, m):
        raise HTTPException(422, "A project needs at least one owner. Make someone else owner first.")
    db.delete(m)
    db.commit()
