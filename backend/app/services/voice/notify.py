"""Notifications in Task Management: added to a board, a task assigned, a request to join answered,
an update on a task of yours. Each one is a row in task_notifications (the bell and the dashboard
card read them) and, when SMTP is set up, an email.

Emails go out only after the change is committed (nothing is sent for a change that was rolled
back), in a background thread so a slow mail server never holds up a request.

SMTP settings (all optional; with no SMTP_HOST no email is sent):
  SMTP_HOST, SMTP_PORT (587), SMTP_USER, SMTP_PASSWORD, SMTP_FROM (defaults to SMTP_USER),
  SMTP_SSL=1 for port 465 (otherwise STARTTLS when the server offers it),
  APP_URL: the app's address, for the link in each email.
"""
from __future__ import annotations

import logging
import os
import smtplib
import threading
from datetime import datetime
from email.message import EmailMessage

from sqlalchemy import event
from sqlalchemy.orm import Session

from app.db.models import AuthUser, TaskNotification

log = logging.getLogger(__name__)

_PENDING = "task_notification_emails"


def name_of(user: AuthUser | None) -> str | None:
    return (user.display_name or user.email) if user else None


def notify(db: Session, user_ids, kind: str, title: str, body: str | None = None, *,
           actor: AuthUser | None = None, board_id: int | None = None, ticket_id: int | None = None) -> None:
    """Adds a notification for each of [user_ids], leaving out the person who did it. The caller
    commits; emails follow the commit."""
    ids = {u for u in user_ids if u and (actor is None or u != actor.id)}
    for uid in sorted(ids):
        user = db.get(AuthUser, uid)
        if user is None:
            continue
        db.add(TaskNotification(user_id=uid, kind=kind, title=title[:300], body=body, board_id=board_id,
                                ticket_id=ticket_id, actor_name=name_of(actor)))
        if user.email and "@" in user.email:
            db.info.setdefault(_PENDING, []).append((user.email, title, body))


def as_dict(n: TaskNotification) -> dict:
    return {"id": n.id, "kind": n.kind, "title": n.title, "body": n.body, "board_id": n.board_id,
            "ticket_id": n.ticket_id, "actor": n.actor_name,
            "created_at": n.created_at.isoformat() if n.created_at else None, "read": n.read_at is not None}


def for_user(db: Session, user: AuthUser, limit: int = 30) -> dict:
    rows = (db.query(TaskNotification).filter(TaskNotification.user_id == user.id)
            .order_by(TaskNotification.id.desc()).limit(max(1, min(limit, 100))).all())
    return {"items": [as_dict(n) for n in rows], "unread": unread_count(db, user)}


def unread_count(db: Session, user: AuthUser) -> int:
    return db.query(TaskNotification).filter(TaskNotification.user_id == user.id,
                                              TaskNotification.read_at.is_(None)).count()


def mark_read(db: Session, user: AuthUser, ids: list[int] | None = None) -> int:
    """Marks [ids] read, or every unread one when ids is None."""
    q = db.query(TaskNotification).filter(TaskNotification.user_id == user.id, TaskNotification.read_at.is_(None))
    if ids is not None:
        q = q.filter(TaskNotification.id.in_(ids or [-1]))
    n = q.update({TaskNotification.read_at: datetime.utcnow()}, synchronize_session=False)
    db.commit()
    return n


# ─── Email ──────────────────────────────────────────────────────────────────

def _smtp_ready() -> bool:
    return bool(os.environ.get("SMTP_HOST"))


def _send_all(emails: list[tuple[str, str, str | None]]) -> None:
    host = os.environ.get("SMTP_HOST", "")
    port = int(os.environ.get("SMTP_PORT") or (465 if os.environ.get("SMTP_SSL") == "1" else 587))
    user, password = os.environ.get("SMTP_USER"), os.environ.get("SMTP_PASSWORD")
    sender = os.environ.get("SMTP_FROM") or user or "no-reply@localhost"
    app_url = (os.environ.get("APP_URL") or "").rstrip("/")
    try:
        if os.environ.get("SMTP_SSL") == "1":
            server = smtplib.SMTP_SSL(host, port, timeout=20)
        else:
            server = smtplib.SMTP(host, port, timeout=20)
            server.ehlo()
            if server.has_extn("starttls"):
                server.starttls()
                server.ehlo()
        with server:
            if user and password:
                server.login(user, password)
            for to, title, body in emails:
                msg = EmailMessage()
                msg["Subject"] = f"Task Management: {title}"
                msg["From"] = sender
                msg["To"] = to
                lines = [title, ""]
                if body:
                    lines += [body, ""]
                if app_url:
                    lines += [f"Open Task Management: {app_url}", ""]
                lines.append("You get this because of activity on your boards and tasks in Global OS.")
                msg.set_content("\n".join(lines))
                try:
                    server.send_message(msg)
                except Exception as e:   # one bad address shouldn't stop the rest
                    log.warning("task notification email to %s failed: %s", to, e)
    except Exception as e:
        log.warning("task notification emails not sent (SMTP %s:%s): %s", host, port, e)


@event.listens_for(Session, "after_commit")
def _after_commit(session: Session) -> None:
    emails = session.info.pop(_PENDING, None)
    if emails and _smtp_ready():
        threading.Thread(target=_send_all, args=(emails,), daemon=True, name="task-emails").start()


@event.listens_for(Session, "after_rollback")
def _after_rollback(session: Session) -> None:
    session.info.pop(_PENDING, None)
