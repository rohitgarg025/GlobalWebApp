"""Tickets: a simple, shared Jira board for site teams, fed by voice.

  spoken update -> tasks (extract.py) -> drafts that ask for anything missing
     "Who should do 'Pour the podium slab'?"  "By when?"
  -> the speaker answers by voice ("Rahul, by Friday"), by tapping, or edits the draft
  -> tickets on a board: To do / In progress / In review / Done, each with a description,
     subtasks, linked work items, assignee, deadline, priority, progress and a blocked flag
  -> anyone posts updates by voice or text ("70 percent done, waiting on steel"),
     which become a comment plus status / progress / blocker changes.

Claude reads answers and updates when VOICE_EXTRACTOR=claude; otherwise built-in rules do.
"""
from __future__ import annotations

import logging
import re
from datetime import date, datetime
from typing import Optional

from pydantic import BaseModel, Field
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.db.models import AuthUser, TaskNotification, Ticket, TicketLink, TicketUpdate, VoiceConversation, VoiceTurn

from . import attachments as att
from . import boards as bd
from . import notify as nt
from . import extract as ex
from .config import settings
from .dates import parse_iso, resolve_deadline
from .extract_rules import find_blocker, find_deadline, find_owner, find_progress, find_status

log = logging.getLogger(__name__)

# The board's columns, in order. "Blocked" isn't a column: a ticket with blockers is flagged.
TICKET_STATUSES = ("todo", "in_progress", "in_review", "done")
FROM_TASK_STATUS = {"not started": "todo", "in progress": "in_progress", "blocked": "in_progress",
                    "done": "done", "unknown": "todo"}
STATUS_LABEL = {"todo": "To do", "in_progress": "In progress", "in_review": "In review", "done": "Done"}

# Linked work items, as seen from each side. Stored once, from the ticket on the left.
LINK_KINDS = {
    # what the user picks:   (stored kind, this ticket is the "from" side)
    "blocks": ("blocks", True),
    "is blocked by": ("blocks", False),
    "relates to": ("relates", True),
    "duplicates": ("duplicates", True),
    "is duplicated by": ("duplicates", False),
}
LINK_LABEL = {("blocks", True): "blocks", ("blocks", False): "is blocked by",
              ("relates", True): "relates to", ("relates", False): "relates to",
              ("duplicates", True): "duplicates", ("duplicates", False): "is duplicated by"}


class NotFound(Exception):
    pass


class Conflict(Exception):
    """The request can't be done as asked; the message says why."""


# ─── People ────────────────────────────────────────────────────────────────────

def match_user(db: Session, name: str | None) -> AuthUser | None:
    """'Diya' / 'diya garg' / 'diya@...' -> that app user, when exactly one matches."""
    if not name:
        return None
    n = name.strip().lower()
    if not n or n == "unassigned":
        return None
    users = db.query(AuthUser).all()

    def names(u: AuthUser) -> tuple[str, str, str]:
        full = (u.display_name or "").strip().lower()
        first = full.split(" ")[0] if full else ""
        local = (u.email or "").split("@")[0].lower()
        return full, first, local

    for pick in (
        lambda u: names(u)[0] == n or (u.email or "").lower() == n,       # exact full name / email
        lambda u: names(u)[1] == n or names(u)[2] == n,                   # first name / email name
        lambda u: names(u)[0].startswith(n + " "),                        # "diya g"
    ):
        hits = [u for u in users if pick(u)]
        if len(hits) == 1:
            return hits[0]
        if len(hits) > 1:
            return None  # two Rahuls: let the speaker say which
    return None


def _person(db: Session, name: str | None) -> tuple[str | None, int | None]:
    """(name to show, app user id or None). Anyone can be assigned, with or without a login."""
    if not name or name.strip().lower() in {"", "unassigned", "nobody", "none"}:
        return None, None
    u = match_user(db, name)
    if u is not None:
        return (u.display_name or u.email), u.id
    return " ".join(w[:1].upper() + w[1:] for w in name.strip().split()), None


# ─── Drafts in a voice turn ───────────────────────────────────────────────────

def questions_for(task: dict) -> list[str]:
    """What still has to be asked before this task can become a ticket."""
    if task.get("ticket_id") or task.get("skip"):
        return []
    q = []
    if not task.get("assignee") or task["assignee"] == "Unassigned":
        q.append("assignee")
    if not task.get("deadline"):
        q.append("deadline")
    return q


def prepare_drafts(db: Session, result: dict) -> dict:
    """After a turn is read: link owners to app users and note the questions to ask."""
    for t in result.get("tasks", []):
        if t.get("assignee") and t["assignee"] != "Unassigned":
            shown, uid = _person(db, t["assignee"])
            t["assignee"], t["assignee_user_id"] = shown or "Unassigned", uid
        t["questions"] = questions_for(t)
    return result


class _Fill(BaseModel):
    task_number: int = Field(description="The number of the task the answer is about (1, 2, ...)")
    assignee: Optional[str] = Field(None, description="Who should do it, if the answer says. Spell team members as listed.")
    deadline_said: Optional[str] = Field(None, description="The deadline words, if the answer gives one, e.g. 'by Friday', 'kal'")
    deadline_iso: Optional[str] = Field(None, description="That deadline as YYYY-MM-DD, from today's date")


class _Answer(BaseModel):
    fills: list[_Fill] = Field(default_factory=list)


ANSWER_PROMPT = """The speaker was asked who should do some tasks and/or by when. Read their answer and say, for each task the answer covers, who should do it and by when.
- Only fill what the answer says. "All of them to Rahul" covers every task listed. "The first one" = task 1.
- The answer may mix Hindi and English ("Diya ko de do, Friday tak" = Diya, by Friday).
- Spell team members' names as listed. Don't invent people or dates."""


def _claude_fills(answer: str, open_tasks: list[tuple[int, dict]], today: date, team: list[str]) -> list[_Fill]:
    import anthropic

    listing = "\n".join(
        f"{n}. {t['task']} (needs: {', '.join('who' if q == 'assignee' else 'by when' for q in t['questions'])})"
        for n, t in open_tasks)
    people = f"Team members: {', '.join(team)}.\n" if team else ""
    try:
        client = anthropic.Anthropic(max_retries=2, timeout=60)
        resp = client.messages.parse(
            model=settings.model,
            max_tokens=2000,
            system=ANSWER_PROMPT,
            messages=[{"role": "user", "content":
                       f"Today is {today.isoformat()} ({today.strftime('%A')}).\n{people}\nTasks:\n{listing}\n\nAnswer: \"{answer}\""}],
            output_format=_Answer,
        )
    except Exception as e:  # any Claude problem: the rules below still answer
        log.warning("voice: Claude couldn't read the answer: %s", e)
        return []
    return resp.parsed_output.fills if resp.parsed_output else []


def _rule_fills(answer: str, open_tasks: list[tuple[int, dict]], names: set[str]) -> list[_Fill]:
    """'Rahul, by Friday' -> fills the first task that needs each piece; 'all ...' fills every one."""
    owner, _ = find_owner(answer.strip(), names)   # "Rahul, ...", "Diya ko ...", "I'll do it" -> "I"
    if owner == "Unassigned":
        owner = None
    if owner is None:  # a bare name anywhere: "give it to rahul", "rahul"
        owner = next((w.capitalize() for w in re.findall(r"[A-Za-z]{3,}", answer) if w.lower() in names), None)
    said = find_deadline(answer)
    everyone = bool(re.search(r"\b(?:all|every|sab|sabhi|both|dono)\b", answer, re.I))
    fills, used_owner, used_date = [], False, False
    for n, t in open_tasks:
        f = _Fill(task_number=n)
        if owner and "assignee" in t["questions"] and (everyone or not used_owner):
            f.assignee, used_owner = owner, True
        if said and "deadline" in t["questions"] and (everyone or not used_date):
            f.deadline_said, used_date = said, True
        if f.assignee or f.deadline_said:
            fills.append(f)
    return fills


def answer_questions(db: Session, turn: VoiceTurn, answer: str, today: date, speaker: str,
                     names: set[str], team: list[str]) -> dict:
    """Applies a spoken or typed answer ("Rahul, by Friday") to the drafts still missing things."""
    result = dict(turn.result or {})
    tasks = [dict(t) for t in result.get("tasks", [])]
    open_tasks = [(i + 1, t) for i, t in enumerate(tasks) if questions_for(t)]
    if not open_tasks:
        raise Conflict("Nothing is waiting for an answer here.")
    fills = _claude_fills(answer, open_tasks, today, team) if settings.extractor == "claude" else []
    if not fills:
        fills = _rule_fills(answer, open_tasks, names)
    applied = 0
    for f in fills:
        if not 1 <= f.task_number <= len(tasks):
            continue
        t = tasks[f.task_number - 1]
        if f.assignee and "assignee" in questions_for(t):
            who = speaker if f.assignee.strip().lower() in ex.SELF_WORDS else f.assignee
            shown, uid = _person(db, who)
            if shown:
                t["assignee"], t["assignee_user_id"] = shown, uid
                applied += 1
        if f.deadline_said and "deadline" in questions_for(t):
            d, approx = resolve_deadline(f.deadline_said, today)
            d = d or parse_iso(f.deadline_iso)
            if d:
                t["deadline"], t["deadline_said"] = d.isoformat(), f.deadline_said
                t["needs_review"] = [r for r in t.get("needs_review", []) if r != "no deadline"]
                if approx and "check deadline date" not in t["needs_review"]:
                    t["needs_review"].append("check deadline date")
                applied += 1
        if t.get("assignee") and t["assignee"] != "Unassigned":
            t["needs_review"] = [r for r in t.get("needs_review", []) if r != "no owner"]
        t["questions"] = questions_for(t)
    result["tasks"] = tasks
    result.setdefault("answers", []).append({"text": answer, "applied": applied})
    turn.result = result
    db.commit()
    if applied == 0:
        raise Conflict("I couldn't tell who or when from that. Try a name and a day, like \"Rahul, by Friday\".")
    return result


def edit_draft(db: Session, turn: VoiceTurn, index: int, changes: dict, today: date) -> dict:
    """A tap: pick a person or a date, fix the wording, or leave a task out."""
    result = dict(turn.result or {})
    tasks = [dict(t) for t in result.get("tasks", [])]
    if not 0 <= index < len(tasks):
        raise NotFound("No such task.")
    t = tasks[index]
    if t.get("ticket_id"):
        raise Conflict("This task is already a ticket; change it there.")
    if "title" in changes and (changes["title"] or "").strip():
        t["task"] = changes["title"].strip()[:200]
    if "details" in changes:
        t["details"] = (changes["details"] or "").strip() or None
    if "assignee" in changes:
        shown, uid = _person(db, changes["assignee"])
        t["assignee"], t["assignee_user_id"] = shown or "Unassigned", uid
    if "deadline" in changes:
        d = parse_iso(changes["deadline"]) if changes["deadline"] else None
        if changes["deadline"] and d is None:
            raise Conflict("Give the date as YYYY-MM-DD.")
        t["deadline"], t["deadline_said"] = (d.isoformat() if d else None), None
    if "priority" in changes:
        p = (changes["priority"] or "").lower() or None
        t["priority"] = p if p in (None, *ex.PRIORITIES) else t.get("priority")
    if "skip" in changes:
        t["skip"] = bool(changes["skip"])
    t["needs_review"] = [r for r in t.get("needs_review", [])
                         if not (r == "no owner" and t.get("assignee") not in (None, "Unassigned"))
                         and not (r == "no deadline" and t.get("deadline"))]
    t["questions"] = questions_for(t)
    tasks[index] = t
    result["tasks"] = tasks
    turn.result = result
    db.commit()
    return result


def create_tickets(db: Session, turn: VoiceTurn, user: AuthUser, board_id: int | None = None) -> list[Ticket]:
    """Every task of the turn that isn't left out and has an owner and a deadline -> a ticket,
    on board_id (the user must be on it), or as direct tasks when it's None."""
    if board_id is not None:
        _board_ok(db, user, board_id)
    result = dict(turn.result or {})
    tasks = [dict(t) for t in result.get("tasks", [])]
    waiting = [t for t in tasks if questions_for(t)]
    if waiting:
        t = waiting[0]
        need = " and ".join("who does it" if q == "assignee" else "by when" for q in t["questions"])
        raise Conflict(f"First tell me {need} for \"{t['task']}\".")
    made: list[Ticket] = []
    for t in tasks:
        if t.get("ticket_id") or t.get("skip"):
            continue
        tk = Ticket(
            title=t["task"][:200],
            details=t.get("details"),
            assignee_name=t.get("assignee"),
            assignee_user_id=t.get("assignee_user_id"),
            deadline=parse_iso(t.get("deadline")),
            deadline_said=t.get("deadline_said"),
            status=FROM_TASK_STATUS.get(t.get("status") or "unknown", "todo"),
            priority=t.get("priority"),
            progress_pct=t.get("progress_pct"),
            blockers=t.get("blockers"),
            reporter_user_id=user.id,
            reporter_name=user.display_name or user.email,
            source_turn_id=turn.id,
            source_quote=t.get("source_quote"),
            board_id=board_id,
        )
        if tk.status == "done":
            tk.closed_at = datetime.utcnow()
        db.add(tk)
        db.flush()
        db.add(TicketUpdate(ticket_id=tk.id, author_user_id=user.id, author_name=tk.reporter_name, via="system",
                            summary=f"Created from a voice update, assigned to {tk.assignee_name}"
                                    + (f", due {tk.deadline:%d %b}" if tk.deadline else "") + "."))
        t["ticket_id"] = tk.id
        made.append(tk)
        _notify_assigned(db, tk, user)
    if not made:
        raise Conflict("There's nothing new to make into tickets here.")
    result["tasks"] = tasks
    turn.result = result
    db.commit()
    return made


def create_ticket(db: Session, user: AuthUser, body: dict) -> Ticket:
    """A ticket made by hand, e.g. a subtask (parent_id) or one added from the board."""
    title = (body.get("title") or "").strip()
    if not title:
        raise Conflict("Give the ticket a title.")
    parent = None
    board_id = body.get("board_id")
    if body.get("parent_id"):
        parent = get_visible(db, user, int(body["parent_id"]))
        if parent.parent_id:
            raise Conflict("A subtask can't have its own subtasks.")
        board_id = parent.board_id   # a subtask lives where its parent does
    elif board_id is not None:
        _board_ok(db, user, int(board_id))
    status = body.get("status") or "todo"
    if status not in TICKET_STATUSES:
        raise Conflict(f"Status must be one of {', '.join(TICKET_STATUSES)}.")
    priority = (body.get("priority") or "").lower() or None
    if priority not in (None, *ex.PRIORITIES):
        raise Conflict("Priority must be low, medium, high or critical.")
    deadline = parse_iso(body.get("deadline")) if body.get("deadline") else None
    if body.get("deadline") and deadline is None:
        raise Conflict("Give the date as YYYY-MM-DD.")
    shown, uid = _person(db, body.get("assignee"))
    tk = Ticket(title=title[:200], details=(body.get("details") or "").strip() or None,
                assignee_name=shown, assignee_user_id=uid, deadline=deadline, status=status,
                priority=priority, parent_id=parent.id if parent else None, board_id=board_id,
                reporter_user_id=user.id, reporter_name=user.display_name or user.email)
    if status == "done":
        tk.closed_at, tk.progress_pct = datetime.utcnow(), 100
    db.add(tk)
    db.flush()
    db.add(TicketUpdate(ticket_id=tk.id, author_user_id=user.id, author_name=tk.reporter_name, via="system",
                        summary=f"Created{f' as a subtask of {ticket_key(parent)}' if parent else ''}."))
    if parent:
        db.add(TicketUpdate(ticket_id=parent.id, author_user_id=user.id, author_name=tk.reporter_name,
                            via="system", summary=f"Subtask {ticket_key(tk)} added: {tk.title}."))
    _notify_assigned(db, tk, user)
    db.commit()
    return tk


# ─── Tickets ───────────────────────────────────────────────────────────────────

def ticket_key(t: Ticket) -> str:
    return f"T-{t.id}"


# ─── Notifications ─────────────────────────────────────────────────────────────

_FIELD_LABEL = {"status": "Status", "deadline": "Deadline", "priority": "Priority", "progress_pct": "Progress",
                "blockers": "Blocked by", "title": "Title", "details": "Description", "board": "Board"}


def _show(field: str, v) -> str:
    if v in (None, ""):
        return "none"
    if field == "status":
        return STATUS_LABEL.get(v, v)
    if field == "progress_pct":
        return f"{v}%"
    if field == "deadline":
        d = parse_iso(str(v)) if not isinstance(v, date) else v
        return f"{d:%d %b %Y}" if d else str(v)
    s = str(v)
    return s if len(s) <= 80 else s[:77] + "..."


def _notify_assigned(db: Session, t: Ticket, user: AuthUser) -> None:
    """Tells the assignee (an app user, not the person assigning) about the task."""
    if not t.assignee_user_id:
        return
    where = bd.board_names(db, [t.board_id]).get(t.board_id) if t.board_id else None
    body = "\n".join(x for x in [
        f"Due {t.deadline:%d %b %Y}" if t.deadline else None,
        f"Priority: {t.priority}" if t.priority else None,
        f"Board: {where}" if where else "A direct task",
        t.details,
    ] if x)
    nt.notify(db, [t.assignee_user_id], "task_assigned",
              f"{nt.name_of(user)} assigned you {ticket_key(t)}: {t.title}", body,
              actor=user, board_id=t.board_id, ticket_id=t.id)


def _notify_updated(db: Session, t: Ticket, user: AuthUser, body: str, skip: set[int] | None = None) -> None:
    """Tells the assignee and whoever made the task that someone else changed it."""
    people = {t.assignee_user_id, t.reporter_user_id} - (skip or set())
    nt.notify(db, people, "task_updated", f"{nt.name_of(user)} updated {ticket_key(t)}: {t.title}", body,
              actor=user, board_id=t.board_id, ticket_id=t.id)


def _describe(changes: list) -> str:
    return "\n".join(f"{_FIELD_LABEL.get(c['field'], c['field'])}: {_show(c['field'], c.get('from'))} → "
                     f"{_show(c['field'], c.get('to'))}" for c in changes if c["field"] in _FIELD_LABEL)


def ticket_dict(t: Ticket, today: date | None = None, updates: list[TicketUpdate] | None = None,
                subtasks: tuple[int, int] = (0, 0), boards: dict[int, str] | None = None) -> dict:
    """subtasks: (done, total), shown on the board card as "Subtasks 1/3".
    boards: board names by id, to say which board a ticket is on (None = a direct task)."""
    today = today or date.today()
    d = {
        "id": t.id,
        "key": ticket_key(t),
        "title": t.title,
        "details": t.details,
        "assignee": t.assignee_name,
        "assignee_user_id": t.assignee_user_id,
        "deadline": t.deadline.isoformat() if t.deadline else None,
        "deadline_said": t.deadline_said,
        "status": t.status,
        "priority": t.priority,
        "progress_pct": t.progress_pct,
        "blockers": t.blockers,
        "blocked": bool(t.blockers) and t.status != "done",
        "parent_id": t.parent_id,
        "parent_key": f"T-{t.parent_id}" if t.parent_id else None,
        "board_id": t.board_id,
        "board_name": (boards or {}).get(t.board_id) if t.board_id else None,
        "subtasks_done": subtasks[0],
        "subtasks_total": subtasks[1],
        "reporter": t.reporter_name,
        "reporter_user_id": t.reporter_user_id,
        "source_turn_id": t.source_turn_id,
        "source_quote": t.source_quote,
        "overdue": bool(t.deadline and t.deadline < today and t.status != "done"),
        "created_at": t.created_at.isoformat() if t.created_at else None,
        "updated_at": t.updated_at.isoformat() if t.updated_at else None,
        "closed_at": t.closed_at.isoformat() if t.closed_at else None,
    }
    if updates is not None:
        d["updates"] = [{
            "id": u.id, "author": u.author_name, "author_user_id": u.author_user_id, "text": u.text,
            "summary": u.summary, "via": u.via, "changes": u.changes or [],
            "created_at": u.created_at.isoformat() if u.created_at else None,
        } for u in updates]
    return d


def get_ticket(db: Session, ticket_id: int) -> Ticket:
    t = db.get(Ticket, ticket_id)
    if t is None:
        raise NotFound("Ticket not found.")
    return t


def get_visible(db: Session, user: AuthUser, ticket_id: int) -> Ticket:
    """The ticket, if this user may see it (a ticket you may not see looks like one that isn't there)."""
    t = get_ticket(db, ticket_id)
    if not bd.can_see(db, user, t):
        raise NotFound("Ticket not found.")
    return t


def _board_ok(db: Session, user: AuthUser, board_id: int) -> None:
    try:
        bd.require_member(db, board_id, user)
    except bd.NotFound as e:
        raise NotFound(str(e))
    except bd.Forbidden as e:
        raise Conflict(str(e))


def _subtask_counts(db: Session, parent_ids: list[int]) -> dict[int, tuple[int, int]]:
    if not parent_ids:
        return {}
    rows = (db.query(Ticket.parent_id, Ticket.status, func.count(Ticket.id))
            .filter(Ticket.parent_id.in_(parent_ids)).group_by(Ticket.parent_id, Ticket.status).all())
    out: dict[int, list[int]] = {}
    for pid, status, n in rows:
        c = out.setdefault(pid, [0, 0])
        c[1] += n
        if status == "done":
            c[0] += n
    return {k: (v[0], v[1]) for k, v in out.items()}


def _search(qry, q: str):
    like = f"%{q.strip().lower()}%"
    key = re.fullmatch(r"\s*t-?(\d+)\s*", q, re.I)
    conds = [func.lower(Ticket.title).like(like), func.lower(Ticket.details).like(like),
             func.lower(Ticket.assignee_name).like(like)]
    if key:
        conds.append(Ticket.id == int(key.group(1)))
    return qry.filter(or_(*conds))


def _scoped(db: Session, user: AuthUser, scope: str, board_id: int | None):
    """The tickets in one place: a board, my tasks (assigned to me anywhere), the ones I assigned,
    or everything I may see."""
    qry = bd.visible(db, user, db.query(Ticket))
    if scope == "board":
        _board_ok(db, user, board_id)
        qry = qry.filter(Ticket.board_id == board_id)
    elif scope == "mine":
        qry = qry.filter(Ticket.assignee_user_id == user.id)
    elif scope == "reported":
        qry = qry.filter(Ticket.reporter_user_id == user.id)
    return qry


def list_tickets(db: Session, user: AuthUser, view: str, q: str | None, today: date,
                 scope: str | None = None, board_id: int | None = None) -> dict:
    """scope: board (board_id) | mine | reported | all. view narrows it: all | mine | open |
    overdue | blocked | done | reported. On a board, subtasks show on their parent's card unless
    searching; in My tasks and Assigned by me they're listed in their own right.
    The client puts each ticket in its status column; within one, overdue first, then by deadline."""
    scope = scope or ("board" if board_id is not None else "all")
    base = _scoped(db, user, scope, board_id)
    top = base.filter(Ticket.parent_id.is_(None)) if scope in ("board", "all") else base
    counts = {
        "all": top.count(),
        "mine": top.filter(Ticket.assignee_user_id == user.id, Ticket.status != "done").count(),
        "open": top.filter(Ticket.status != "done").count(),
        "overdue": top.filter(Ticket.status != "done", Ticket.deadline < today).count(),
        "blocked": top.filter(Ticket.status != "done", Ticket.blockers.isnot(None)).count(),
        "done": top.filter(Ticket.status == "done").count(),
    }
    for s in TICKET_STATUSES:
        counts[f"status_{s}"] = top.filter(Ticket.status == s).count()
    searching = bool(q and q.strip())
    qry = _search(base, q) if searching else top
    if view == "mine":
        qry = qry.filter(Ticket.assignee_user_id == user.id, Ticket.status != "done")
    elif view == "open":
        qry = qry.filter(Ticket.status != "done")
    elif view == "overdue":
        qry = qry.filter(Ticket.status != "done", Ticket.deadline < today)
    elif view == "blocked":
        qry = qry.filter(Ticket.status != "done", Ticket.blockers.isnot(None))
    elif view == "done":
        qry = qry.filter(Ticket.status == "done")
    elif view == "reported":
        qry = qry.filter(Ticket.reporter_user_id == user.id)
    rows = qry.all()
    rows.sort(key=lambda t: (
        not (t.deadline and t.deadline < today and t.status != "done"),   # overdue first
        t.deadline or date.max,
        -(t.id or 0),
    ))
    rows = rows[:1000]
    subs = _subtask_counts(db, [t.id for t in rows])
    names = bd.board_names(db, [t.board_id for t in rows])
    files = att.counts(db, [t.id for t in rows])
    out = [ticket_dict(t, today, subtasks=subs.get(t.id, (0, 0)), boards=names) for t in rows]
    for d in out:
        d["attachments_count"] = files.get(d["id"], 0)
    return {"tickets": out,
            "counts": counts}


def _links(db: Session, t: Ticket, today: date, user: AuthUser | None = None) -> list[dict]:
    out = []
    for link in db.query(TicketLink).filter(or_(TicketLink.from_ticket_id == t.id, TicketLink.to_ticket_id == t.id)) \
            .order_by(TicketLink.id):
        mine = link.from_ticket_id == t.id
        other = db.get(Ticket, link.to_ticket_id if mine else link.from_ticket_id)
        if other is not None and (user is None or bd.can_see(db, user, other)):
            out.append({"id": link.id, "kind": LINK_LABEL[(link.kind, mine)], "ticket": ticket_dict(other, today)})
    return out


def can_move(db: Session, user: AuthUser, t: Ticket) -> bool:
    """Who may put a task on a board or take it off: whoever created it, a manager of the board
    it's on, or an admin. Subtasks follow their parent."""
    return t.parent_id is None and bd.can_delete(db, user, t)


def _move_board(db: Session, t: Ticket, user: AuthUser, board_id: int | None, changes: list) -> None:
    """Puts the task, with its subtasks, on [board_id] (one the user is on), or makes it a direct
    task when that's None."""
    if board_id == t.board_id:
        return
    if t.parent_id is not None:
        raise Conflict("A subtask stays on its parent's board. Move the parent task instead.")
    if not bd.can_delete(db, user, t):
        raise Conflict("Only the person who created this task, a manager of its board or an admin can move it.")
    if board_id is not None:
        _board_ok(db, user, board_id)
    names = bd.board_names(db, [t.board_id, board_id])
    changes.append({"field": "board", "from": names.get(t.board_id), "to": names.get(board_id)})
    t.board_id = board_id
    for s in db.query(Ticket).filter(Ticket.parent_id == t.id):
        s.board_id = board_id


def ticket_with_history(db: Session, ticket_id: int, today: date, user: AuthUser | None = None) -> dict:
    t = get_ticket(db, ticket_id)
    ups = db.query(TicketUpdate).filter(TicketUpdate.ticket_id == t.id).order_by(TicketUpdate.id).all()
    subs = db.query(Ticket).filter(Ticket.parent_id == t.id).order_by(Ticket.id).all()
    names = bd.board_names(db, [t.board_id])
    d = ticket_dict(t, today, ups, subtasks=(sum(s.status == "done" for s in subs), len(subs)), boards=names)
    d["subtasks"] = [ticket_dict(s, today, boards=names) for s in subs]
    d["links"] = _links(db, t, today, user)
    parent = db.get(Ticket, t.parent_id) if t.parent_id else None
    d["parent"] = ticket_dict(parent, today, boards=names) if parent else None
    if user is not None:
        d["can_delete"] = bd.can_delete(db, user, t)
        d["can_move"] = can_move(db, user, t)
    d["attachments"] = att.for_ticket(db, t, user)
    d["attachments_count"] = len(d["attachments"])
    return d


def _note(db: Session, t: Ticket, user: AuthUser, summary: str) -> None:
    db.add(TicketUpdate(ticket_id=t.id, author_user_id=user.id, author_name=user.display_name or user.email,
                        via="system", summary=summary))


def find_ticket_ref(db: Session, ref: str, user: AuthUser | None = None) -> Ticket:
    """'T-12', 't12', '12' -> that ticket (one this user may see)."""
    m = re.fullmatch(r"\s*(?:t-?)?(\d+)\s*", ref or "", re.I)
    if not m:
        raise Conflict("Give the ticket number, like T-12.")
    t = db.get(Ticket, int(m.group(1)))
    if t is None or (user is not None and not bd.can_see(db, user, t)):
        raise NotFound(f"There's no ticket T-{m.group(1)}.")
    return t


def add_link(db: Session, t: Ticket, user: AuthUser, ref: str, kind: str) -> None:
    if kind not in LINK_KINDS:
        raise Conflict(f"Link type must be one of: {', '.join(LINK_KINDS)}.")
    other = find_ticket_ref(db, ref, user)
    if other.id == t.id:
        raise Conflict("A ticket can't be linked to itself.")
    stored, forward = LINK_KINDS[kind]
    a, b = (t, other) if forward else (other, t)
    exists = db.query(TicketLink).filter(
        or_((TicketLink.from_ticket_id == t.id) & (TicketLink.to_ticket_id == other.id),
            (TicketLink.from_ticket_id == other.id) & (TicketLink.to_ticket_id == t.id))).first()
    if exists:
        raise Conflict(f"{ticket_key(t)} and {ticket_key(other)} are already linked.")
    db.add(TicketLink(from_ticket_id=a.id, to_ticket_id=b.id, kind=stored, created_by_user_id=user.id))
    _note(db, t, user, f"Linked: {kind} {ticket_key(other)}.")
    _note(db, other, user, f"Linked: {LINK_LABEL[(stored, other.id == a.id)]} {ticket_key(t)}.")
    db.commit()


def remove_link(db: Session, t: Ticket, user: AuthUser, link_id: int) -> None:
    link = db.get(TicketLink, link_id)
    if link is None or t.id not in (link.from_ticket_id, link.to_ticket_id):
        raise NotFound("No such link.")
    other_id = link.to_ticket_id if link.from_ticket_id == t.id else link.from_ticket_id
    db.delete(link)
    _note(db, t, user, f"Link to T-{other_id} removed.")
    db.commit()


def _set(t: Ticket, field: str, value, changes: list) -> None:
    old = getattr(t, field)
    if old == value:
        return
    shown = (lambda v: v.isoformat() if isinstance(v, date) else v)
    changes.append({"field": field, "from": shown(old), "to": shown(value)})
    setattr(t, field, value)
    if field == "status":
        t.closed_at = datetime.utcnow() if value == "done" else None
        if value == "done" and (t.progress_pct or 0) < 100:
            changes.append({"field": "progress_pct", "from": t.progress_pct, "to": 100})
            t.progress_pct = 100


def edit_ticket(db: Session, t: Ticket, user: AuthUser, body: dict) -> Ticket:
    changes: list = []
    if "title" in body and (body["title"] or "").strip():
        _set(t, "title", body["title"].strip()[:200], changes)
    if "details" in body:
        _set(t, "details", (body["details"] or "").strip() or None, changes)
    if "assignee" in body:
        shown, uid = _person(db, body["assignee"])
        _set(t, "assignee_name", shown, changes)
        _set(t, "assignee_user_id", uid, changes)
    if "deadline" in body:
        d = parse_iso(body["deadline"]) if body["deadline"] else None
        if body["deadline"] and d is None:
            raise Conflict("Give the date as YYYY-MM-DD.")
        _set(t, "deadline", d, changes)
        if d is not None:
            t.deadline_said = None
    if "status" in body:
        if body["status"] not in TICKET_STATUSES:
            raise Conflict(f"Status must be one of {', '.join(TICKET_STATUSES)}.")
        _set(t, "status", body["status"], changes)
    if "priority" in body:
        p = (body["priority"] or "").lower() or None
        if p not in (None, *ex.PRIORITIES):
            raise Conflict("Priority must be low, medium, high or critical.")
        _set(t, "priority", p, changes)
    if "progress_pct" in body:
        p = body["progress_pct"]
        _set(t, "progress_pct", None if p is None else max(0, min(100, int(p))), changes)
    if "blockers" in body:
        _set(t, "blockers", (body["blockers"] or "").strip() or None, changes)
    if "board_id" in body:
        _move_board(db, t, user, body["board_id"], changes)
    if changes:
        db.add(TicketUpdate(ticket_id=t.id, author_user_id=user.id, author_name=user.display_name or user.email,
                            via="text", changes=[c for c in changes if c["field"] != "assignee_user_id"]))
        t.updated_at = datetime.utcnow()
        reassigned = any(c["field"] == "assignee_user_id" for c in changes)
        if reassigned:
            _notify_assigned(db, t, user)
        rest = _describe(changes)
        if rest:   # the new assignee already heard about it
            _notify_updated(db, t, user, rest, skip={t.assignee_user_id} if reassigned else None)
    db.commit()
    return t


# ─── Updates from the assignee ─────────────────────────────────────────────────

class _UpdateRead(BaseModel):
    summary: str = Field(description="The update in one or two clear English sentences")
    status: Optional[str] = Field(None, description="todo | in_progress | in_review | done, only if the update says or clearly implies it")
    progress_pct: Optional[int] = Field(None, description="0-100, only if a percentage or clear fraction was said")
    blockers: Optional[str] = Field(None, description="What is stopping the work, in English, if said")
    blocker_cleared: bool = Field(False, description="True if the update says a previous blocker is resolved")
    deadline_said: Optional[str] = Field(None, description="A new deadline the speaker commits to, as said ('by Monday'). null if none")


UPDATE_PROMPT = """A team member is giving an update on their ticket at a construction company, often by voice and in Hindi-English. Read what they said and fill the fields. Only fill what they said or clearly implied; the summary always. "Ho gaya" / "khatam" / "finished" = done. "Kar raha hoon" / "started" / "working on it" = in progress. "Sent for review / approval", "check kar lo" = in_review. "Waiting for", "stuck", "ruka hua" = a blocker (fill blockers; the status stays unless they say otherwise)."""


def _claude_update(text: str, t: Ticket, today: date) -> _UpdateRead | None:
    import anthropic

    try:
        client = anthropic.Anthropic(max_retries=2, timeout=60)
        resp = client.messages.parse(
            model=settings.model,
            max_tokens=1500,
            system=UPDATE_PROMPT,
            messages=[{"role": "user", "content":
                       f"Today is {today.isoformat()} ({today.strftime('%A')}).\nTicket: {t.title}\n"
                       f"Current status: {STATUS_LABEL.get(t.status, t.status)}"
                       f"{f', {t.progress_pct}% done' if t.progress_pct is not None else ''}"
                       f"{f', blocked by: {t.blockers}' if t.blockers else ''}\n\nUpdate: \"{text}\""}],
            output_format=_UpdateRead,
        )
    except Exception as e:
        log.warning("voice: Claude couldn't read the ticket update: %s", e)
        return None
    return resp.parsed_output


REVIEW = re.compile(r"\b(?:for (?:review|approval|checking)|in review|review (?:kar|ke liye)|check kar(?:o|lo|na|ke)?"
                    r"|approval (?:ke liye|pe|par)|sent (?:it )?to .{0,20}for)\b", re.I)


def _rules_update(text: str) -> _UpdateRead:
    s = "in review" if REVIEW.search(text) else find_status(text)
    blocker, _ = find_blocker(text)
    cleared = bool(re.search(r"\b(?:got|received|arrived|aa gay[ae]|mil gay[ae]|resolved|cleared|unblocked)\b", text, re.I))
    return _UpdateRead(
        summary=text.strip()[:1000],
        status=("in_review" if s == "in review" else FROM_TASK_STATUS.get(s)) if s else None,
        progress_pct=find_progress(text),
        blockers=blocker,
        blocker_cleared=cleared and not blocker,
        deadline_said=find_deadline(text),
    )


def post_update(db: Session, t: Ticket, user: AuthUser, text: str, spoken: bool, today: date) -> dict:
    """A comment from anyone on the ticket. Status, progress, blocker and a new deadline in it
    are applied to the ticket and listed in the history, so they're easy to see and undo."""
    text = text.strip()
    read = _claude_update(text, t, today) if settings.extractor == "claude" else None
    read = read or _rules_update(text)
    changes: list = []
    if read.progress_pct is not None:
        _set(t, "progress_pct", max(0, min(100, read.progress_pct)), changes)
    if read.blockers:
        _set(t, "blockers", read.blockers, changes)
    elif read.blocker_cleared and t.blockers:
        _set(t, "blockers", None, changes)
    status = read.status if read.status in TICKET_STATUSES else None
    if status is None and t.status == "todo" and (read.blockers or read.blocker_cleared or
                                                  (read.progress_pct is not None and 0 < read.progress_pct < 100)):
        status = "in_progress"   # work has started
    if read.progress_pct == 100:
        status = "done"
    if status:
        _set(t, "status", status, changes)
    if read.deadline_said:
        d, _ = resolve_deadline(read.deadline_said, today)
        if d and d != t.deadline:
            _set(t, "deadline", d, changes)
            t.deadline_said = read.deadline_said
    up = TicketUpdate(ticket_id=t.id, author_user_id=user.id, author_name=user.display_name or user.email,
                      text=text, summary=read.summary if read.summary != text else None,
                      via="voice" if spoken else "text", changes=changes)
    db.add(up)
    t.updated_at = datetime.utcnow()
    said = read.summary or text
    _notify_updated(db, t, user, "\n".join(x for x in [f"“{said if len(said) <= 300 else said[:297] + '...'}”",
                                                       _describe(changes)] if x))
    db.commit()
    return ticket_with_history(db, t.id, today, user)


def delete_ticket(db: Session, t: Ticket, user: AuthUser) -> None:
    """Deletes the ticket with its subtasks, history and links (done here, not left to the
    database, since SQLite doesn't enforce cascades by default)."""
    if not bd.can_delete(db, user, t):
        raise Conflict("Only the person who created a ticket, or the board's manager, can delete it.")
    ids = [t.id] + [s.id for s in db.query(Ticket.id).filter(Ticket.parent_id == t.id)]
    db.query(TicketLink).filter(or_(TicketLink.from_ticket_id.in_(ids), TicketLink.to_ticket_id.in_(ids))) \
        .delete(synchronize_session=False)
    db.query(TicketUpdate).filter(TicketUpdate.ticket_id.in_(ids)).delete(synchronize_session=False)
    att.drop_all(db, ids)
    db.query(TaskNotification).filter(TaskNotification.ticket_id.in_(ids)) \
        .update({TaskNotification.ticket_id: None}, synchronize_session=False)
    db.query(Ticket).filter(Ticket.parent_id == t.id).delete(synchronize_session=False)
    if t.parent_id:
        _note(db, db.get(Ticket, t.parent_id), user, f"Subtask {ticket_key(t)} deleted: {t.title}.")
    db.delete(t)
    db.commit()
    att.remove_folders(ids)


# ─── Excel ─────────────────────────────────────────────────────────────────────

def export_xlsx(db: Session, today: date, user: AuthUser | None = None, scope: str = "all",
                board_id: int | None = None) -> bytes:
    """The tickets in one place (a board, my tasks, assigned by me, or all I may see), subtasks
    under their parent, as one Excel sheet."""
    from io import BytesIO

    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    qry = _scoped(db, user, scope, board_id) if user is not None else db.query(Ticket)
    tickets = qry.order_by(Ticket.id).all()
    names = bd.board_names(db, [t.board_id for t in tickets])
    by_parent: dict[int, list[Ticket]] = {}
    for t in tickets:
        if t.parent_id:
            by_parent.setdefault(t.parent_id, []).append(t)
    links: dict[int, list[str]] = {}
    shown = {t.id for t in tickets}
    for link in db.query(TicketLink):
        if link.from_ticket_id not in shown or link.to_ticket_id not in shown:
            continue
        links.setdefault(link.from_ticket_id, []).append(f"{LINK_LABEL[(link.kind, True)]} T-{link.to_ticket_id}")
        links.setdefault(link.to_ticket_id, []).append(f"{LINK_LABEL[(link.kind, False)]} T-{link.from_ticket_id}")
    ordered = []
    for t in tickets:
        if not t.parent_id:
            ordered.append(t)
            ordered.extend(by_parent.get(t.id, []))
    known = {t.id for t in ordered}
    ordered.extend(t for t in tickets if t.id not in known)   # a subtask whose parent is gone

    wb = Workbook()
    ws = wb.active
    ws.title = "Tickets"
    head = ["Key", "Title", "Description", "Status", "Assignee", "Deadline", "Overdue", "Priority", "Progress %",
            "Blocked by", "Parent", "Subtasks done", "Linked work items", "Reporter", "Created", "Updated", "Board"]
    ws.append(head)
    for t in ordered:
        subs = by_parent.get(t.id, [])
        ws.append([
            ticket_key(t), t.title, t.details or "", STATUS_LABEL.get(t.status, t.status), t.assignee_name or "",
            t.deadline, "Yes" if t.deadline and t.deadline < today and t.status != "done" else "",
            (t.priority or "").capitalize(), t.progress_pct, t.blockers or "",
            f"T-{t.parent_id}" if t.parent_id else "",
            f"{sum(s.status == 'done' for s in subs)}/{len(subs)}" if subs else "",
            ", ".join(links.get(t.id, [])), t.reporter_name or "",
            t.created_at.replace(microsecond=0) if t.created_at else None,
            t.updated_at.replace(microsecond=0) if t.updated_at else None,
            names.get(t.board_id, "") if t.board_id else "Direct task",
        ])
    bold, fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="1F4E79")
    for c in ws[1]:
        c.font, c.fill = bold, fill
    widths = [8, 40, 50, 12, 18, 12, 9, 10, 10, 30, 8, 12, 30, 18, 18, 18, 22]
    for i, w in enumerate(widths):
        ws.column_dimensions[chr(65 + i)].width = w
    for row in ws.iter_rows(min_row=2):
        row[5].number_format = "dd mmm yyyy"
        for c in (row[1], row[2], row[9], row[12]):
            c.alignment = Alignment(wrap_text=True, vertical="top")
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def turn_owner_check(db: Session, user_id: int, turn_id: int) -> VoiceTurn:
    t = (db.query(VoiceTurn).join(VoiceConversation)
         .filter(VoiceTurn.id == turn_id, VoiceConversation.user_id == user_id).first())
    if t is None:
        raise NotFound("Not found.")
    if t.status != "done":
        raise Conflict("This update hasn't been read yet.")
    return t
