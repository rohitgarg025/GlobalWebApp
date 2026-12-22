"""Files attached to tickets: Excel, Word, PDF and photos. Anyone who can see a ticket can attach
files to it and open them; a file is removed by whoever attached it, or by whoever may delete the
ticket. The bytes live on disk (settings.files_dir/<ticket_id>/), the details in ticket_attachments."""
from __future__ import annotations

import logging
import shutil
import uuid
from datetime import datetime
from pathlib import Path

from sqlalchemy.orm import Session

from app.db.models import AuthUser, Ticket, TicketAttachment, TicketUpdate

from . import boards as bd
from . import notify as nt
from .config import settings

log = logging.getLogger(__name__)

# what may be attached, with the type each is served as
TYPES = {
    "pdf": "application/pdf",
    "doc": "application/msword",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xls": "application/vnd.ms-excel",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "csv": "text/csv",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
}
MAX_FILES_PER_UPLOAD = 10


class Rejected(Exception):
    """A file that can't be attached; the message says why, for people."""


def _ext(name: str) -> str:
    return Path(name or "").suffix.lower().lstrip(".")


def _clean_name(name: str) -> str:
    """The name to show: no folders, no control characters, not too long."""
    base = Path((name or "file").replace("\\", "/")).name
    base = "".join(ch for ch in base if ch.isprintable() and ch not in '<>:"/\\|?*').strip() or "file"
    if len(base) > 120:
        stem, dot, ext = base.rpartition(".")
        base = (stem[:110] + dot + ext) if dot else base[:120]
    return base


def _folder(ticket_id: int) -> Path:
    return Path(settings.files_dir) / str(int(ticket_id))


def check(name: str, size: int) -> None:
    ext = _ext(name)
    if ext not in TYPES:
        raise Rejected(f"{_clean_name(name)}: attach Excel, Word, PDF or a photo (JPG, PNG).")
    if size <= 0:
        raise Rejected(f"{_clean_name(name)} is empty.")
    if size > settings.max_file_mb * 1024 * 1024:
        raise Rejected(f"{_clean_name(name)} is bigger than {settings.max_file_mb} MB.")


def add(db: Session, t: Ticket, user: AuthUser, files: list[tuple[str, bytes]]) -> list[TicketAttachment]:
    """Saves [files] (name, bytes) on the ticket. All are checked first, so a bad one saves none."""
    if not files:
        raise Rejected("Choose a file to attach.")
    if len(files) > MAX_FILES_PER_UPLOAD:
        raise Rejected(f"Attach up to {MAX_FILES_PER_UPLOAD} files at a time.")
    for name, data in files:
        check(name, len(data))
    folder = _folder(t.id)
    folder.mkdir(parents=True, exist_ok=True)
    who = user.display_name or user.email
    made, written = [], []
    try:
        for name, data in files:
            ext = _ext(name)
            stored = f"{uuid.uuid4().hex}.{ext}"
            (folder / stored).write_bytes(data)
            written.append(folder / stored)
            a = TicketAttachment(ticket_id=t.id, filename=_clean_name(name), content_type=TYPES[ext],
                                 size_bytes=len(data), stored_name=stored, uploaded_by_user_id=user.id,
                                 uploaded_by_name=who)
            db.add(a)
            made.append(a)
        names = ", ".join(a.filename for a in made)
        db.add(TicketUpdate(ticket_id=t.id, author_user_id=user.id, author_name=who, via="system",
                            summary=f"Attached {names}."))
        nt.notify(db, {t.assignee_user_id, t.reporter_user_id}, "task_updated",
                  f"{who} updated T-{t.id}: {t.title}", f"Attached {names}.",
                  actor=user, board_id=t.board_id, ticket_id=t.id)
        t.updated_at = datetime.utcnow()
        db.commit()
    except Exception:
        db.rollback()
        for p in written:
            p.unlink(missing_ok=True)
        raise
    return made


def get(db: Session, t: Ticket, attachment_id: int) -> TicketAttachment:
    a = db.get(TicketAttachment, attachment_id)
    if a is None or a.ticket_id != t.id:
        raise Rejected("That file isn't on this ticket any more.")
    return a


def path_of(a: TicketAttachment) -> Path:
    return _folder(a.ticket_id) / a.stored_name


def can_remove(db: Session, user: AuthUser, t: Ticket, a: TicketAttachment) -> bool:
    return a.uploaded_by_user_id == user.id or bd.can_delete(db, user, t)


def remove(db: Session, t: Ticket, user: AuthUser, a: TicketAttachment) -> None:
    if not can_remove(db, user, t, a):
        raise PermissionError("Only the person who attached a file, or whoever may delete the ticket, can remove it.")
    db.add(TicketUpdate(ticket_id=t.id, author_user_id=user.id, author_name=user.display_name or user.email,
                        via="system", summary=f"Removed {a.filename}."))
    path = path_of(a)
    db.delete(a)
    db.commit()
    path.unlink(missing_ok=True)


def for_ticket(db: Session, t: Ticket, user: AuthUser | None = None) -> list[dict]:
    rows = (db.query(TicketAttachment).filter(TicketAttachment.ticket_id == t.id)
            .order_by(TicketAttachment.id).all())
    return [{
        "id": a.id, "name": a.filename, "size": a.size_bytes, "content_type": a.content_type,
        "uploaded_by": a.uploaded_by_name,
        "created_at": a.created_at.isoformat() if a.created_at else None,
        "can_remove": bool(user and can_remove(db, user, t, a)),
    } for a in rows]


def counts(db: Session, ticket_ids: list[int]) -> dict[int, int]:
    """Files on each ticket, for the paperclip on board cards."""
    if not ticket_ids:
        return {}
    from sqlalchemy import func
    rows = (db.query(TicketAttachment.ticket_id, func.count(TicketAttachment.id))
            .filter(TicketAttachment.ticket_id.in_(ticket_ids)).group_by(TicketAttachment.ticket_id).all())
    return {tid: n for tid, n in rows}


def drop_all(db: Session, ticket_ids: list[int]) -> None:
    """With deleted tickets: their file rows now, their folders once the delete is committed."""
    if not ticket_ids:
        return
    db.query(TicketAttachment).filter(TicketAttachment.ticket_id.in_(ticket_ids)).delete(synchronize_session=False)


def remove_folders(ticket_ids: list[int]) -> None:
    for tid in ticket_ids:
        shutil.rmtree(_folder(tid), ignore_errors=True)
