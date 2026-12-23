"""Boards: one per team (Sales, Marketing, Site A) or per project, like a WhatsApp group for work.

Who sees what
  - Only managers and above create boards (can_create_boards). Whoever creates a board is its manager; managers add people (that is how a team member gets
    access to a project), change roles, and approve requests to join.
  - A hidden board is known only to its members. A listed board shows its name to everyone, who
    can ask to join, but its tickets stay with members.
  - A ticket is seen by its board's members, by whoever it is assigned to and by whoever made it,
    so a manager can also give a task to someone outside the board, or outside any board
    (a direct task: board_id is null).
  - Global OS admins see and manage every board.
"""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.db.models import AuthRole, AuthUser, Board, BoardAccessRequest, BoardMember, Project, TaskNotification, Ticket

from . import notify as nt
from .config import settings

KINDS = ("team", "project")
VISIBILITIES = ("hidden", "listed")
ROLES = ("manager", "member")


class NotFound(Exception):
    pass


class Conflict(Exception):
    pass


class Forbidden(Exception):
    pass


def _name(u: AuthUser | None) -> str | None:
    return (u.display_name or u.email) if u else None


def is_admin(db: Session, user: AuthUser) -> bool:
    role = db.get(AuthRole, user.role_id)
    return bool(role and role.name == "admin")


def can_create_boards(db: Session, user: AuthUser) -> bool:
    """Managers and above: admins, any role with "manager" in its name (Project Manager, Site
    Manager), and the roles or emails set in VOICE_BOARD_CREATOR_ROLES / _EMAILS."""
    role = db.get(AuthRole, user.role_id)
    name = (role.name if role else "").strip().lower()
    roles = {r.strip().lower() for r in settings.board_creator_roles.split(",") if r.strip()}
    emails = {e.strip().lower() for e in settings.board_creator_emails.split(",") if e.strip()}
    return name == "admin" or "manager" in name or name in roles or (user.email or "").lower() in emails


def my_board_ids(db: Session, user: AuthUser) -> list[int]:
    return [r.board_id for r in db.query(BoardMember.board_id).filter(BoardMember.user_id == user.id)]


def role_on(db: Session, board_id: int, user: AuthUser) -> str | None:
    m = db.query(BoardMember).filter(BoardMember.board_id == board_id, BoardMember.user_id == user.id).first()
    return m.role if m else None


def get_board(db: Session, board_id: int) -> Board:
    b = db.get(Board, board_id)
    if b is None:
        raise NotFound("That board doesn't exist.")
    return b


def board_for_viewer(db: Session, board_id: int, user: AuthUser) -> Board:
    """The board if this user may know it exists (member, listed, or admin)."""
    b = get_board(db, board_id)
    if b.visibility == "hidden" and role_on(db, b.id, user) is None and not is_admin(db, user):
        raise NotFound("That board doesn't exist.")
    return b


def require_member(db: Session, board_id: int, user: AuthUser) -> Board:
    b = board_for_viewer(db, board_id, user)
    if role_on(db, b.id, user) is None and not is_admin(db, user):
        raise Forbidden("You're not on this board. Ask its manager for access.")
    return b


def require_manager(db: Session, board_id: int, user: AuthUser) -> Board:
    b = board_for_viewer(db, board_id, user)
    if role_on(db, b.id, user) != "manager" and not is_admin(db, user):
        raise Forbidden("Only the board's managers can do that.")
    return b


# ─── Ticket visibility ─────────────────────────────────────────────────────────

def visible(db: Session, user: AuthUser, qry):
    """Narrows a Ticket query to what this user may see."""
    if is_admin(db, user):
        return qry
    return qry.filter(or_(Ticket.board_id.in_(my_board_ids(db, user)),
                          Ticket.assignee_user_id == user.id,
                          Ticket.reporter_user_id == user.id))


def can_see(db: Session, user: AuthUser, t: Ticket) -> bool:
    if user.id in (t.assignee_user_id, t.reporter_user_id) or is_admin(db, user):
        return True
    return t.board_id is not None and role_on(db, t.board_id, user) is not None


def can_delete(db: Session, user: AuthUser, t: Ticket) -> bool:
    if t.reporter_user_id == user.id or is_admin(db, user):
        return True
    return t.board_id is not None and role_on(db, t.board_id, user) == "manager"


def board_names(db: Session, ids) -> dict[int, str]:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    return {b.id: b.name for b in db.query(Board.id, Board.name).filter(Board.id.in_(ids))}


# ─── Boards ────────────────────────────────────────────────────────────────────

def _clean(body: dict, db: Session) -> dict:
    out = {}
    if "name" in body:
        name = (body["name"] or "").strip()
        if not name:
            raise Conflict("Give the board a name.")
        out["name"] = name[:80]
    if "kind" in body:
        if body["kind"] not in KINDS:
            raise Conflict("Board type must be team or project.")
        out["kind"] = body["kind"]
    if "visibility" in body:
        if body["visibility"] not in VISIBILITIES:
            raise Conflict("Visibility must be hidden or listed.")
        out["visibility"] = body["visibility"]
    if "description" in body:
        out["description"] = (body["description"] or "").strip() or None
    if "project_id" in body:
        pid = body["project_id"]
        if pid is not None and db.get(Project, int(pid)) is None:
            raise Conflict("That project doesn't exist.")
        out["project_id"] = pid
    return out


def create_board(db: Session, user: AuthUser, body: dict) -> Board:
    if not can_create_boards(db, user):
        raise Forbidden("Only managers can create boards. Ask your manager to add you to one.")
    fields = _clean({"kind": "team", "visibility": "hidden", **body, "name": body.get("name")}, db)
    b = Board(created_by_user_id=user.id, **fields)
    db.add(b)
    db.flush()
    db.add(BoardMember(board_id=b.id, user_id=user.id, role="manager", added_by_user_id=user.id))
    added = []
    for uid in body.get("member_ids") or []:
        if uid != user.id and db.get(AuthUser, uid) is not None:
            db.add(BoardMember(board_id=b.id, user_id=uid, role="member", added_by_user_id=user.id))
            added.append(uid)
    nt.notify(db, added, "board_added", f"{nt.name_of(user)} added you to the board {b.name}",
              "You can now see and work on its tasks.", actor=user, board_id=b.id)
    db.commit()
    return b


def update_board(db: Session, user: AuthUser, board_id: int, body: dict) -> Board:
    b = require_manager(db, board_id, user)
    for k, v in _clean(body, db).items():
        setattr(b, k, v)
    db.commit()
    return b


def delete_board(db: Session, user: AuthUser, board_id: int) -> None:
    """Its tickets stay, as direct tasks of whoever they're assigned to and whoever made them."""
    b = require_manager(db, board_id, user)
    db.query(Ticket).filter(Ticket.board_id == b.id).update({Ticket.board_id: None}, synchronize_session=False)
    db.query(BoardAccessRequest).filter(BoardAccessRequest.board_id == b.id).delete(synchronize_session=False)
    db.query(BoardMember).filter(BoardMember.board_id == b.id).delete(synchronize_session=False)
    db.query(TaskNotification).filter(TaskNotification.board_id == b.id) \
        .update({TaskNotification.board_id: None}, synchronize_session=False)
    db.delete(b)
    db.commit()


def _counts(db: Session, board_ids: list[int], today: date) -> dict[int, dict]:
    out = {i: {"open": 0, "overdue": 0, "done": 0} for i in board_ids}
    if not board_ids:
        return out
    q = db.query(Ticket.board_id, Ticket.status, Ticket.deadline).filter(
        Ticket.board_id.in_(board_ids), Ticket.parent_id.is_(None))
    for bid, status, deadline in q:
        c = out[bid]
        if status == "done":
            c["done"] += 1
        else:
            c["open"] += 1
            if deadline and deadline < today:
                c["overdue"] += 1
    return out


def _summary(db: Session, b: Board, user: AuthUser, my_role: str | None, admin: bool, today: date,
             counts: dict | None = None, pending: int = 0, requested: bool = False) -> dict:
    member = my_role is not None or admin
    members = (db.query(BoardMember, AuthUser).join(AuthUser, AuthUser.id == BoardMember.user_id)
               .filter(BoardMember.board_id == b.id).order_by(BoardMember.role.desc(), BoardMember.id).all())
    project = db.get(Project, b.project_id) if b.project_id else None
    d = {
        "id": b.id,
        "name": b.name,
        "kind": b.kind,
        "description": b.description,
        "visibility": b.visibility,
        "project_id": b.project_id,
        "project_name": project.name if project else None,
        "my_role": my_role or ("manager" if admin else None),
        "is_member": member,
        "requested": requested,
        "member_count": len(members),
        "managers": [_name(u) for m, u in members if m.role == "manager"],
        "member_names": [_name(u) for _, u in members][:8],
        "created_at": b.created_at.isoformat() if b.created_at else None,
    }
    if member:
        d["counts"] = counts or {"open": 0, "overdue": 0, "done": 0}
    if d["my_role"] == "manager":
        d["pending_requests"] = pending
    return d


def list_boards(db: Session, user: AuthUser, today: date) -> list[dict]:
    """Boards this user is on, then listed boards they could ask to join (admins: all boards)."""
    admin = is_admin(db, user)
    mine = {m.board_id: m.role for m in db.query(BoardMember).filter(BoardMember.user_id == user.id)}
    qry = db.query(Board)
    if not admin:
        qry = qry.filter(or_(Board.id.in_(list(mine)), Board.visibility == "listed"))
    boards = qry.order_by(Board.name).all()
    counts = _counts(db, [b.id for b in boards if b.id in mine or admin], today)
    managed = [b.id for b in boards if mine.get(b.id) == "manager" or admin]
    pending = dict(db.query(BoardAccessRequest.board_id, func.count(BoardAccessRequest.id))
                   .filter(BoardAccessRequest.board_id.in_(managed), BoardAccessRequest.status == "pending")
                   .group_by(BoardAccessRequest.board_id).all()) if managed else {}
    asked = {r.board_id for r in db.query(BoardAccessRequest.board_id).filter(
        BoardAccessRequest.user_id == user.id, BoardAccessRequest.status == "pending")}
    out = [_summary(db, b, user, mine.get(b.id), admin, today, counts.get(b.id), pending.get(b.id, 0),
                    b.id in asked) for b in boards]
    out.sort(key=lambda d: (not d["is_member"], d["name"].lower()))
    return out


def board_detail(db: Session, user: AuthUser, board_id: int, today: date) -> dict:
    """What a member sees about the board: members and, for managers, the requests to join.
    A non-member of a listed board gets the name and description only."""
    b = board_for_viewer(db, board_id, user)
    admin = is_admin(db, user)
    my_role = role_on(db, b.id, user)
    requested = db.query(BoardAccessRequest).filter(
        BoardAccessRequest.board_id == b.id, BoardAccessRequest.user_id == user.id,
        BoardAccessRequest.status == "pending").first() is not None
    d = _summary(db, b, user, my_role, admin, today, _counts(db, [b.id], today).get(b.id), 0, requested)
    if not d["is_member"]:
        return d
    d["members"] = [
        {"user_id": u.id, "name": _name(u), "email": u.email, "role": m.role}
        for m, u in db.query(BoardMember, AuthUser).join(AuthUser, AuthUser.id == BoardMember.user_id)
        .filter(BoardMember.board_id == b.id).order_by(BoardMember.role.desc(), AuthUser.display_name)
    ]
    if d["my_role"] == "manager":
        reqs = (db.query(BoardAccessRequest, AuthUser).join(AuthUser, AuthUser.id == BoardAccessRequest.user_id)
                .filter(BoardAccessRequest.board_id == b.id, BoardAccessRequest.status == "pending")
                .order_by(BoardAccessRequest.id).all())
        d["requests"] = [{"id": r.id, "user_id": u.id, "name": _name(u), "email": u.email, "note": r.note,
                          "created_at": r.created_at.isoformat() if r.created_at else None} for r, u in reqs]
        d["pending_requests"] = len(reqs)
    return d


# ─── Members ───────────────────────────────────────────────────────────────────

def add_member(db: Session, user: AuthUser, board_id: int, user_id: int, role: str = "member") -> None:
    b = require_manager(db, board_id, user)
    if role not in ROLES:
        raise Conflict("Role must be manager or member.")
    if db.get(AuthUser, user_id) is None:
        raise NotFound("That person doesn't have a Global OS login.")
    m = db.query(BoardMember).filter(BoardMember.board_id == b.id, BoardMember.user_id == user_id).first()
    if m:
        if m.role != role:
            nt.notify(db, [user_id], "board_role", f"You're now a {role} of the board {b.name}",
                      actor=user, board_id=b.id)
        m.role = role
    else:
        db.add(BoardMember(board_id=b.id, user_id=user_id, role=role, added_by_user_id=user.id))
        nt.notify(db, [user_id], "board_added",
                  f"{nt.name_of(user)} added you to the board {b.name}" + (" as a manager" if role == "manager" else ""),
                  "You can now see and work on its tasks.", actor=user, board_id=b.id)
    # adding someone answers their request to join
    for r in db.query(BoardAccessRequest).filter(BoardAccessRequest.board_id == b.id,
                                                 BoardAccessRequest.user_id == user_id,
                                                 BoardAccessRequest.status == "pending"):
        r.status, r.decided_by_user_id, r.decided_at = "approved", user.id, datetime.utcnow()
    db.commit()


def _managers_left(db: Session, board_id: int, without: int) -> int:
    return db.query(BoardMember).filter(BoardMember.board_id == board_id, BoardMember.role == "manager",
                                        BoardMember.user_id != without).count()


def set_role(db: Session, user: AuthUser, board_id: int, user_id: int, role: str) -> None:
    b = require_manager(db, board_id, user)
    if role not in ROLES:
        raise Conflict("Role must be manager or member.")
    m = db.query(BoardMember).filter(BoardMember.board_id == b.id, BoardMember.user_id == user_id).first()
    if m is None:
        raise NotFound("They aren't on this board.")
    if m.role == "manager" and role != "manager" and _managers_left(db, b.id, user_id) == 0:
        raise Conflict("A board needs at least one manager. Make someone else a manager first.")
    if m.role != role:
        nt.notify(db, [user_id], "board_role", f"You're now a {role} of the board {b.name}", actor=user, board_id=b.id)
    m.role = role
    db.commit()


def remove_member(db: Session, user: AuthUser, board_id: int, user_id: int) -> None:
    """A manager removes someone, or anyone leaves (user_id = themselves)."""
    b = board_for_viewer(db, board_id, user)
    if user_id != user.id:
        require_manager(db, board_id, user)
    m = db.query(BoardMember).filter(BoardMember.board_id == b.id, BoardMember.user_id == user_id).first()
    if m is None:
        raise NotFound("They aren't on this board.")
    if m.role == "manager" and _managers_left(db, b.id, user_id) == 0:
        raise Conflict("A board needs at least one manager. Make someone else a manager first.")
    db.delete(m)
    if user_id != user.id:
        nt.notify(db, [user_id], "board_removed", f"{nt.name_of(user)} removed you from the board {b.name}",
                  actor=user, board_id=b.id)
    db.commit()


# ─── Requests to join ──────────────────────────────────────────────────────────

def request_access(db: Session, user: AuthUser, board_id: int, note: str | None) -> None:
    b = board_for_viewer(db, board_id, user)
    if role_on(db, b.id, user) is not None:
        raise Conflict("You're already on this board.")
    if db.query(BoardAccessRequest).filter(BoardAccessRequest.board_id == b.id,
                                           BoardAccessRequest.user_id == user.id,
                                           BoardAccessRequest.status == "pending").first():
        raise Conflict("You've already asked. The board's manager will see it.")
    note = (note or "").strip()[:500] or None
    db.add(BoardAccessRequest(board_id=b.id, user_id=user.id, note=note))
    managers = [m.user_id for m in db.query(BoardMember).filter(BoardMember.board_id == b.id,
                                                                BoardMember.role == "manager")]
    nt.notify(db, managers, "board_request", f"{nt.name_of(user)} asked to join the board {b.name}",
              (f"“{note}”\n" if note else "") + "Open the board's members to approve or decline.",
              actor=user, board_id=b.id)
    db.commit()


def decide_request(db: Session, user: AuthUser, board_id: int, request_id: int, approve: bool) -> None:
    b = require_manager(db, board_id, user)
    r = db.get(BoardAccessRequest, request_id)
    if r is None or r.board_id != b.id:
        raise NotFound("No such request.")
    if r.status != "pending":
        raise Conflict("That request was already answered.")
    r.status = "approved" if approve else "declined"
    r.decided_by_user_id, r.decided_at = user.id, datetime.utcnow()
    if approve and role_on(db, b.id, db.get(AuthUser, r.user_id)) is None:
        db.add(BoardMember(board_id=b.id, user_id=r.user_id, role="member", added_by_user_id=user.id))
    nt.notify(db, [r.user_id], "request_answered",
              f"Your request to join {b.name} was {'approved' if approve else 'declined'}",
              "You can now see and work on its tasks." if approve else None, actor=user, board_id=b.id)
    db.commit()


def board_member_ids(db: Session, board_id: int) -> list[int]:
    return [r.user_id for r in db.query(BoardMember.user_id).filter(BoardMember.board_id == board_id)]


def projects(db: Session) -> list[dict]:
    return [{"id": p.id, "name": p.name, "code": p.code}
            for p in db.query(Project).filter(Project.status == "active").order_by(Project.name)]
