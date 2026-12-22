import json
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.db.models import AuthRole, AuthUser, Project, ProjectMember
from app.models.schemas import (
    AuthUserOut,
    RoleOut,
    RoleCreateRequest,
    RoleUpdateRequest,
    AssignRoleRequest,
)
from app.services import auth_service
from app.services.auth_deps import require_admin, require_module
from app.services.modules import ALL_MODULES, MODULE_USER_MANAGEMENT
from app.services.project_access import EDITOR, OWNER, has_all_projects, user_projects

router = APIRouter(
    prefix="/api",
    tags=["users"],
    dependencies=[Depends(require_module(MODULE_USER_MANAGEMENT))],
)


def _role_out(role: AuthRole) -> RoleOut:
    return RoleOut(
        id=role.id,
        name=role.name,
        modules=auth_service.get_role_modules(role),
        is_system=role.is_system,
    )


def _validate_modules(modules):
    unknown = [m for m in modules if m not in ALL_MODULES]
    if unknown:
        raise HTTPException(status_code=422, detail=f"Unknown module id(s): {unknown}. Valid: {ALL_MODULES}")


@router.get("/users", response_model=list[AuthUserOut])
async def list_users(db: Session = Depends(get_db)):
    users = db.query(AuthUser).order_by(AuthUser.email).all()
    roles = {r.id: r for r in db.query(AuthRole).all()}
    return [auth_service.user_out(u, roles[u.role_id], projects=user_projects(db, u)) for u in users]


# ─── a user's projects (admin) ──────────────────────────────────────────────

class UserProjectsUpdate(BaseModel):
    project_ids: list[int]


def _user_projects_out(db: Session, user: AuthUser) -> dict:
    mine = {m.project_id: m.role for m in db.query(ProjectMember).filter(ProjectMember.user_id == user.id).all()}
    projects = db.query(Project).filter(Project.status == "active").order_by(Project.name).all()
    return {
        "user_id": user.id,
        # admin / all-project roles already see every project; membership only sets their project role
        "all_projects": has_all_projects(db, user),
        "projects": [{"id": p.id, "name": p.name, "code": p.code,
                      "assigned": p.id in mine, "role": mine.get(p.id)} for p in projects],
    }


def _get_user(db: Session, user_id: int) -> AuthUser:
    user = db.query(AuthUser).filter(AuthUser.id == user_id).first()
    if user is None:
        raise HTTPException(status_code=404, detail="User not found.")
    return user


@router.get("/users/{user_id}/projects")
async def get_user_projects(user_id: int, db: Session = Depends(get_db), _: AuthUser = Depends(require_admin)):
    """Every active project, and whether the user is a member of it."""
    return _user_projects_out(db, _get_user(db, user_id))


@router.put("/users/{user_id}/projects")
async def set_user_projects(
    user_id: int,
    body: UserProjectsUpdate,
    db: Session = Depends(get_db),
    actor: AuthUser = Depends(require_admin),
):
    """Make the user a member of exactly the checked active projects.

    A newly checked project makes them an editor (a project manager fills the planning rows);
    projects they were already on keep their project role. Unchecking removes them, except
    where they are the project's only owner."""
    user = _get_user(db, user_id)
    active = {p.id: p for p in db.query(Project).filter(Project.status == "active").all()}
    wanted = {i for i in body.project_ids if i in active}
    unknown = set(body.project_ids) - set(active)
    if unknown:
        raise HTTPException(status_code=422, detail=f"Unknown or archived project id(s): {sorted(unknown)}")
    current = {m.project_id: m for m in db.query(ProjectMember).filter(ProjectMember.user_id == user.id).all()}
    for pid, m in current.items():
        if pid not in active or pid in wanted:
            continue
        if m.role == OWNER:
            owners = db.query(ProjectMember).filter(
                ProjectMember.project_id == pid, ProjectMember.role == OWNER).count()
            if owners <= 1:
                raise HTTPException(
                    status_code=422,
                    detail=f"{user.email} is the only owner of {active[pid].name}. "
                           "Make someone else owner of that project first.")
        db.delete(m)
    for pid in sorted(wanted - set(current)):
        db.add(ProjectMember(project_id=pid, user_id=user.id, role=EDITOR,
                             created_by_id=actor.id, created_at=datetime.utcnow()))
    db.commit()
    return _user_projects_out(db, user)


@router.put("/users/{user_id}/role", response_model=AuthUserOut)
async def assign_role(
    user_id: int,
    body: AssignRoleRequest,
    db: Session = Depends(get_db),
    current: AuthUser = Depends(require_admin),
):
    user = db.query(AuthUser).filter(AuthUser.id == user_id).first()
    if user is None:
        raise HTTPException(status_code=404, detail="User not found.")
    role = db.query(AuthRole).filter(AuthRole.id == body.role_id).first()
    if role is None:
        raise HTTPException(status_code=404, detail="Role not found.")

    if user.id == current.id:
        raise HTTPException(status_code=422, detail="You cannot change your own role.")

    if auth_service.is_allowlisted(user.email) and role.name != "admin":
        raise HTTPException(
            status_code=422,
            detail=f"{user.email} is in ADMIN_EMAILS and must stay admin. "
            "Remove it from ADMIN_EMAILS (and restart the backend) to change its role.",
        )

    user.role_id = role.id
    db.commit()
    db.refresh(user)
    return auth_service.user_out(user, role)


@router.get("/roles", response_model=list[RoleOut])
async def list_roles(db: Session = Depends(get_db)):
    return [_role_out(r) for r in db.query(AuthRole).order_by(AuthRole.name).all()]


@router.post("/roles", response_model=RoleOut)
async def create_role(
    body: RoleCreateRequest,
    db: Session = Depends(get_db),
    _: AuthUser = Depends(require_admin),
):
    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=422, detail="Role name cannot be empty.")
    if db.query(AuthRole).filter(AuthRole.name == name).first():
        raise HTTPException(status_code=422, detail=f"Role '{name}' already exists.")
    _validate_modules(body.modules)
    role = AuthRole(name=name, modules=json.dumps(body.modules), is_system=False)
    db.add(role)
    db.commit()
    db.refresh(role)
    return _role_out(role)


@router.put("/roles/{role_id}", response_model=RoleOut)
async def update_role(
    role_id: int,
    body: RoleUpdateRequest,
    db: Session = Depends(get_db),
    _: AuthUser = Depends(require_admin),
):
    role = db.query(AuthRole).filter(AuthRole.id == role_id).first()
    if role is None:
        raise HTTPException(status_code=404, detail="Role not found.")

    if body.name is not None and body.name.strip() != role.name:
        if role.is_system:
            raise HTTPException(status_code=422, detail="System roles cannot be renamed.")
        name = body.name.strip()
        if not name:
            raise HTTPException(status_code=422, detail="Role name cannot be empty.")
        if db.query(AuthRole).filter(AuthRole.name == name).first():
            raise HTTPException(status_code=422, detail=f"Role '{name}' already exists.")
        role.name = name

    if body.modules is not None:
        _validate_modules(body.modules)
        if role.name == "admin" and MODULE_USER_MANAGEMENT not in body.modules:
            raise HTTPException(status_code=422, detail="The admin role must keep User Management access.")
        role.modules = json.dumps(body.modules)

    db.commit()
    db.refresh(role)
    return _role_out(role)


@router.delete("/roles/{role_id}")
async def delete_role(
    role_id: int,
    db: Session = Depends(get_db),
    _: AuthUser = Depends(require_admin),
):
    role = db.query(AuthRole).filter(AuthRole.id == role_id).first()
    if role is None:
        raise HTTPException(status_code=404, detail="Role not found.")
    if role.is_system:
        raise HTTPException(status_code=422, detail="System roles cannot be deleted.")
    in_use = db.query(AuthUser).filter(AuthUser.role_id == role.id).count()
    if in_use:
        raise HTTPException(status_code=422, detail=f"Role is assigned to {in_use} user(s). Reassign them first.")
    db.delete(role)
    db.commit()
    return {"deleted": True}
