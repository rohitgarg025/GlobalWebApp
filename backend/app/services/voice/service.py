"""Voice Assistant conversations and turns (database + background processing)."""
from __future__ import annotations

import logging
from datetime import date, datetime
from zoneinfo import ZoneInfo

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.db.database import SessionLocal
from app.db.models import AuthUser, VoiceConversation, VoiceTurn

from . import extract as extract_mod
from .config import settings

log = logging.getLogger(__name__)

# What people see when an update can't be read; the real error is in the server log.
TURN_FAILED = "Task Management isn't working right now. Please try again in a moment."

NEW_CHAT = "New chat"


class NotFound(Exception):
    pass


def today() -> date:
    return datetime.now(ZoneInfo(settings.timezone)).date()


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


def turn_dict(t: VoiceTurn) -> dict:
    return {
        "id": t.id,
        "conversation_id": t.conversation_id,
        "input_type": t.input_type,
        "status": t.status,
        "transcript": t.transcript,
        "language": t.language,
        "duration_s": t.duration_s,
        "result": t.result,
        "error": t.error,
        "created_at": _iso(t.created_at),
    }


def conversation_dict(c: VoiceConversation, turns: list[VoiceTurn] | None = None) -> dict:
    d = {"id": c.id, "title": c.title, "created_at": _iso(c.created_at), "updated_at": _iso(c.updated_at)}
    if turns is not None:
        d["turns"] = [turn_dict(t) for t in turns]
    return d


# ─── Conversations ─────────────────────────────────────────────────────────────

def list_conversations(db: Session, user_id: int) -> list[dict]:
    counts = dict(db.query(VoiceTurn.conversation_id, func.count(VoiceTurn.id))
                  .join(VoiceConversation).filter(VoiceConversation.user_id == user_id)
                  .group_by(VoiceTurn.conversation_id).all())
    convs = (db.query(VoiceConversation).filter(VoiceConversation.user_id == user_id)
             .order_by(VoiceConversation.updated_at.desc(), VoiceConversation.id.desc()).all())
    return [{**conversation_dict(c), "turn_count": counts.get(c.id, 0)} for c in convs]


def get_conversation(db: Session, user_id: int, conversation_id: int) -> VoiceConversation:
    c = db.query(VoiceConversation).filter(VoiceConversation.id == conversation_id,
                                           VoiceConversation.user_id == user_id).first()
    if c is None:
        raise NotFound("Conversation not found.")
    return c


def conversation_with_turns(db: Session, user_id: int, conversation_id: int) -> dict:
    c = get_conversation(db, user_id, conversation_id)
    turns = db.query(VoiceTurn).filter(VoiceTurn.conversation_id == c.id).order_by(VoiceTurn.id).all()
    return conversation_dict(c, turns)


def rename_conversation(db: Session, user_id: int, conversation_id: int, title: str) -> dict:
    c = get_conversation(db, user_id, conversation_id)
    c.title = title.strip()[:80] or NEW_CHAT
    db.commit()
    return conversation_dict(c)


def delete_conversation(db: Session, user_id: int, conversation_id: int) -> None:
    c = get_conversation(db, user_id, conversation_id)
    db.query(VoiceTurn).filter(VoiceTurn.conversation_id == c.id).delete()
    db.delete(c)
    db.commit()


# ─── Turns ─────────────────────────────────────────────────────────────────────

def get_turn(db: Session, user_id: int, turn_id: int) -> VoiceTurn:
    t = (db.query(VoiceTurn).join(VoiceConversation)
         .filter(VoiceTurn.id == turn_id, VoiceConversation.user_id == user_id).first())
    if t is None:
        raise NotFound("Not found.")
    return t


def known_names(db: Session) -> set[str]:
    """First names of the app's users, so "rahul" in a lower-case transcript is read as a person."""
    names = set()
    for display, email in db.query(AuthUser.display_name, AuthUser.email).all():
        first = (display or "").strip().split(" ")[0] or (email or "").split("@")[0].split(".")[0]
        if len(first) >= 3 and first.isalpha():
            names.add(first.lower())
    return names


def team_names(db: Session) -> list[str]:
    """Full names of the app's users, so Claude spells the people it hears correctly."""
    names = {(d or "").strip() for (d,) in db.query(AuthUser.display_name).all()}
    return sorted(n for n in names if n and len(n) <= 60)[:300]


def create_turn(db: Session, user_id: int, conversation_id: int | None, text: str, spoken: bool,
                duration_s: float | None) -> tuple[VoiceConversation, VoiceTurn]:
    if conversation_id:
        conv = get_conversation(db, user_id, conversation_id)
    else:
        conv = VoiceConversation(user_id=user_id, title=NEW_CHAT)
        db.add(conv)
        db.flush()
    turn = VoiceTurn(
        conversation_id=conv.id,
        input_type="voice" if spoken else "text",
        status="extracting",
        transcript=text.strip(),
        duration_s=round(duration_s, 1) if spoken and duration_s else None,
    )
    db.add(turn)
    conv.updated_at = datetime.utcnow()
    db.commit()
    return conv, turn


def retry_turn(db: Session, user_id: int, turn_id: int) -> VoiceTurn:
    t = get_turn(db, user_id, turn_id)
    if t.status != "failed" or not t.transcript:
        raise ValueError("Only a failed update with a transcript can be retried. Record it again.")
    t.status, t.error = "extracting", None
    db.commit()
    return t


def process_turn(turn_id: int, speaker: str, segments: list | None = None, client: dict | None = None) -> None:
    """Background task: read the tasks out of the transcript. Never raises."""
    db = SessionLocal()
    try:
        t = db.get(VoiceTurn, turn_id)
        if t is None:
            return
        result = extract_mod.extract(t.transcript, segments or [], today(), speaker, known_names(db), client,
                                     team_names(db))
        from . import tickets
        result = tickets.prepare_drafts(db, result)   # owners -> app users; questions for what's missing
        t.result, t.status = result, "done"
        conv = db.get(VoiceConversation, t.conversation_id)
        if conv is not None:
            if conv.title == NEW_CHAT and result.get("title"):
                conv.title = result["title"]
            conv.updated_at = datetime.utcnow()
        db.commit()
    except Exception:  # keep the turn from spinning forever; the details stay in the log
        log.exception("voice turn %s failed", turn_id)
        _fail(db, turn_id, TURN_FAILED)
    finally:
        db.close()


def _fail(db: Session, turn_id: int, message: str) -> None:
    db.rollback()
    t = db.get(VoiceTurn, turn_id)
    if t is not None:
        t.status, t.error = "failed", message
        db.commit()
