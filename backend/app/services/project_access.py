"""Per-project roles: who may see and change which project.

A request on project data needs BOTH:
  1. the module in the user's global role (require_module, unchanged), and
  2. a membership on that project with a high enough project role.
Global admins (the "admin" role) pass every project check.
A role with the "all_projects" permission sees every project: at least as a viewer, or with the
user's own membership role on a project where that is higher.

Project roles, lowest to highest:
  viewer  read only
  editor  create, edit and delete the project's data
  admin   also manage the project's floors and its editors / viewers
  owner   also manage the project's admins and owners
"""

from typing import Callable, Iterable

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.db.models import AuthRole, AuthUser, Project, ProjectMember
from app.services.auth_deps import get_current_user

VIEWER, EDITOR, ADMIN, OWNER = "viewer", "editor", "admin", "owner"
PROJECT_ROLES = [VIEWER, EDITOR, ADMIN, OWNER]
_RANK = {r: i for i, r in enumerate(PROJECT_ROLES)}

ACCESS_DENIED_CODE = "PROJECT_ACCESS_DENIED"

# HTTP method -> least project role, unless a route overrides it.
_METHOD_ROLE = {"GET": VIEWER, "HEAD": VIEWER, "OPTIONS": VIEWER,
                "POST": EDITOR, "PUT": EDITOR, "PATCH": EDITOR, "DELETE": EDITOR}


def rank(role: str | None) -> int:
    return _RANK.get(role or "", -1)


def is_global_admin(db: Session, user: AuthUser) -> bool:
    role = db.query(AuthRole).filter(AuthRole.id == user.role_id).first()
    return role is not None and role.name == "admin"


def has_all_projects(db: Session, user: AuthUser) -> bool:
    """Global admin, or a role with the all_projects permission."""
    import json

    from app.services.modules import MODULE_ALL_PROJECTS

    role = db.query(AuthRole).filter(AuthRole.id == user.role_id).first()
    if role is None:
        return False
    if role.name == "admin":
        return True
    try:
        return MODULE_ALL_PROJECTS in json.loads(role.modules or "[]")
    except (ValueError, TypeError):
        return False


def _at_least_viewer(role: str | None) -> str:
    return role if rank(role) > rank(VIEWER) else VIEWER


def membership(db: Session, user_id: int, project_id: int) -> ProjectMember | None:
    return (db.query(ProjectMember)
            .filter(ProjectMember.user_id == user_id, ProjectMember.project_id == project_id)
            .first())


def project_role(db: Session, user: AuthUser, project_id: int) -> str | None:
    """The user's effective role on a project: owner for global admins, None if no access."""
    if is_global_admin(db, user):
        return OWNER
    m = membership(db, user.id, project_id)
    if has_all_projects(db, user):
        return _at_least_viewer(m.role if m else None)
    return m.role if m else None


def accessible_project_ids(db: Session, user: AuthUser) -> set[int] | None:
    """Ids of the projects the user may see; None means every project (all-project access)."""
    if has_all_projects(db, user):
        return None
    rows = db.query(ProjectMember.project_id).filter(ProjectMember.user_id == user.id).all()
    return {r[0] for r in rows}


def user_projects(db: Session, user: AuthUser) -> list[dict]:
    """The user's projects with their role on each, for /me and the login response."""
    if is_global_admin(db, user):
        rows = db.query(Project).filter(Project.status == "active").order_by(Project.name).all()
        return [{"id": p.id, "name": p.name, "role": OWNER} for p in rows]
    if has_all_projects(db, user):
        mine = dict(db.query(ProjectMember.project_id, ProjectMember.role)
                    .filter(ProjectMember.user_id == user.id).all())
        rows = db.query(Project).filter(Project.status == "active").order_by(Project.name).all()
        return [{"id": p.id, "name": p.name, "role": _at_least_viewer(mine.get(p.id))} for p in rows]
    rows = (db.query(Project, ProjectMember.role)
            .join(ProjectMember, ProjectMember.project_id == Project.id)
            .filter(ProjectMember.user_id == user.id, Project.status == "active")
            .order_by(Project.name).all())
    return [{"id": p.id, "name": p.name, "role": role} for p, role in rows]


def check(db: Session, user: AuthUser, project_id: int, min_role: str) -> str:
    """Raise 403 unless the user has at least min_role on the project; return their role."""
    role = project_role(db, user, project_id)
    if role is None:
        if db.get(Project, project_id) is None:
            raise HTTPException(status_code=404, detail="Project not found")
        raise HTTPException(status_code=403, detail={
            "code": ACCESS_DENIED_CODE,
            "message": "You don't have access to this project. Ask a project admin to add you.",
        })
    if rank(role) < rank(min_role):
        raise HTTPException(status_code=403, detail={
            "code": ACCESS_DENIED_CODE,
            "message": f"Your role on this project is {role}; this needs {min_role} or higher.",
        })
    return role


def require_project_role(min_role: str):
    """Route dependency for a route with a {project_id} path parameter."""
    def checker(project_id: int, user: AuthUser = Depends(get_current_user),
                db: Session = Depends(get_db)) -> AuthUser:
        check(db, user, project_id, min_role)
        return user
    return checker


# ─── router-wide guard ───────────────────────────────────────────────────────

# A resolver maps a path parameter (e.g. drawing_id) to the project the record belongs to,
# or None when the record doesn't exist (the route then answers 404 itself).
Resolver = Callable[[Session, int], int | None]


def via(model, *, parent: tuple | None = None) -> Resolver:
    """Resolver for model.project_id, or for parent_model.project_id through a foreign key:
    via(DrawingRevision, parent=("drawing_id", Drawing))."""
    def resolve(db: Session, record_id: int) -> int | None:
        row = db.get(model, record_id)
        if row is None:
            return None
        if parent is None:
            return row.project_id
        fk, parent_model = parent
        up = db.get(parent_model, getattr(row, fk))
        return up.project_id if up else None
    return resolve


def project_guard(resolvers: dict[str, Resolver] | None = None,
                  overrides: dict[str, str] | None = None,
                  query_project_id: bool = False):
    """Router dependency: checks the project behind every project-scoped route of a router.

    The project comes from the {project_id} path parameter, else from the first path parameter
    in `resolvers`, else (with query_project_id) from a ?project_id= query parameter. A route
    with none of those is not project-scoped and passes. The least role is set by the HTTP
    method (GET viewer, writes editor); `overrides` maps a route function's name to a role.
    """
    resolvers = resolvers or {}
    overrides = overrides or {}

    def guard(request: Request, user: AuthUser = Depends(get_current_user),
              db: Session = Depends(get_db)) -> None:
        project_id = _project_id_of(request, db, resolvers, query_project_id)
        if project_id is None:
            return
        endpoint = request.scope.get("endpoint")
        min_role = overrides.get(getattr(endpoint, "__name__", ""),
                                 _METHOD_ROLE.get(request.method, EDITOR))
        check(db, user, project_id, min_role)

    return guard


def _int(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _project_id_of(request: Request, db: Session, resolvers: dict[str, Resolver],
                   query_project_id: bool) -> int | None:
    params = request.path_params
    if "project_id" in params:
        return _int(params["project_id"])
    for name, resolve in resolvers.items():
        if name in params:
            record_id = _int(params[name])
            return resolve(db, record_id) if record_id is not None else None
    if query_project_id:
        return _int(request.query_params.get("project_id"))
    return None


def filter_rows(rows: Iterable[dict], allowed: set[int] | None, key: str = "id") -> list[dict]:
    """Keep only rows whose project id is allowed (all of them when allowed is None)."""
    rows = list(rows)
    if allowed is None:
        return rows
    return [r for r in rows if r.get(key) in allowed]
