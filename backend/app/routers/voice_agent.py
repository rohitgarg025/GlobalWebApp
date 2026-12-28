"""Voice Assistant API: speak (or type) an update, get back a table of tasks, owners,
deadlines, progress and tradeoffs; conversations are kept per user for the history sidebar.

Speech is turned into text in the browser, so turns arrive as text (`spoken` marks dictated ones)."""
import json
import re

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.db.models import AuthUser
from app.services.auth_deps import require_module
from app.services.modules import MODULE_VOICE_AGENT
from app.services.voice import attachments as att
from app.services.voice import boards as bd
from app.services.voice import notify as nt
from app.services.voice import export
from app.services.voice import service as svc
from app.services.voice import tickets as tk
from app.services.voice.config import settings

router = APIRouter(
    prefix="/api/voice-agent",
    tags=["voice-agent"],
    dependencies=[Depends(require_module(MODULE_VOICE_AGENT))],
)

_user = require_module(MODULE_VOICE_AGENT)
MAX_TEXT_CHARS = 20_000


def _speaker(user: AuthUser) -> str:
    return user.display_name or user.email


def _404(e: svc.NotFound):
    return HTTPException(status_code=404, detail=str(e))


class RenameBody(BaseModel):
    title: str


@router.get("/conversations")
def list_conversations(db: Session = Depends(get_db), user: AuthUser = Depends(_user)):
    return svc.list_conversations(db, user.id)


@router.get("/conversations/{conversation_id}")
def get_conversation(conversation_id: int, db: Session = Depends(get_db), user: AuthUser = Depends(_user)):
    try:
        return svc.conversation_with_turns(db, user.id, conversation_id)
    except svc.NotFound as e:
        raise _404(e)


@router.patch("/conversations/{conversation_id}")
def rename_conversation(conversation_id: int, body: RenameBody, db: Session = Depends(get_db),
                        user: AuthUser = Depends(_user)):
    try:
        return svc.rename_conversation(db, user.id, conversation_id, body.title)
    except svc.NotFound as e:
        raise _404(e)


@router.delete("/conversations/{conversation_id}", status_code=204)
def delete_conversation(conversation_id: int, db: Session = Depends(get_db), user: AuthUser = Depends(_user)):
    try:
        svc.delete_conversation(db, user.id, conversation_id)
    except svc.NotFound as e:
        raise _404(e)
    return Response(status_code=204)


def _segments(raw: str | None) -> list:
    """[[start_s, end_s, text], ...] from the browser; bad input is ignored (only used for 'Said at')."""
    if not raw:
        return []
    try:
        data = json.loads(raw)
        return [(float(a), float(b), str(t)) for a, b, t in data][:2000]
    except (ValueError, TypeError):
        return []


def _client_extraction(raw: str | None) -> dict | None:
    """The on-device model's answer from the browser (JSON); unusable input is ignored."""
    if not raw or len(raw) > 200_000:
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


@router.get("/settings")
def voice_settings(db: Session = Depends(get_db), user: AuthUser = Depends(_user)):
    """Which reader the server uses (with "claude" the app doesn't need the on-device model), and
    whether this user may create boards."""
    return {"reader": "claude" if settings.extractor == "claude" else "rules",
            "can_create_boards": bd.can_create_boards(db, user)}


@router.get("/team")
def team(db: Session = Depends(get_db), user: AuthUser = Depends(_user)):
    """App users to pick from when assigning (anyone else can be typed or said by name).
    `boards` lists the ids of the boards each is on, among the caller's boards, so the app can show
    a board's members first."""
    mine = set(bd.my_board_ids(db, user))
    on: dict[int, list[int]] = {}
    if mine:
        for m in db.query(bd.BoardMember).filter(bd.BoardMember.board_id.in_(mine)):
            on.setdefault(m.user_id, []).append(m.board_id)
    users = db.query(AuthUser).order_by(AuthUser.display_name).all()
    return [{"id": u.id, "name": u.display_name or u.email, "email": u.email, "boards": on.get(u.id, [])}
            for u in users]


@router.get("/people")
def people(db: Session = Depends(get_db)):
    """First names of the app's users, so the on-device model spells and recognises them."""
    return sorted(n.capitalize() for n in svc.known_names(db))


@router.post("/turns", status_code=201)
def create_turn(
    background: BackgroundTasks,
    text: str = Form(...),
    spoken: bool = Form(False),
    duration_s: float | None = Form(None),
    segments: str | None = Form(None),
    extraction: str | None = Form(None),
    conversation_id: int | None = Form(None),
    db: Session = Depends(get_db),
    user: AuthUser = Depends(_user),
):
    """Starts reading one update: the transcript of a voice note (`spoken=true`, from the
    browser's speech recognition) or typed text. `extraction` is the task list the on-device
    model in the browser made, if it ran; otherwise the server reads the tasks. Leave out
    `conversation_id` to start a new chat. Poll GET /turns/{id} until done or failed."""
    text = (text or "").strip()
    if not text:
        raise HTTPException(status_code=422, detail="I didn't catch anything. Speak again or type your update.")
    if len(text) > MAX_TEXT_CHARS:
        raise HTTPException(status_code=422, detail=f"Keep updates under {MAX_TEXT_CHARS} characters.")
    try:
        conv, turn = svc.create_turn(db, user.id, conversation_id, text, spoken, duration_s)
    except svc.NotFound as e:
        raise _404(e)
    background.add_task(svc.process_turn, turn.id, _speaker(user), _segments(segments), _client_extraction(extraction))
    return {"conversation": svc.conversation_dict(conv), "turn": svc.turn_dict(turn)}


@router.get("/turns/{turn_id}")
def get_turn(turn_id: int, db: Session = Depends(get_db), user: AuthUser = Depends(_user)):
    try:
        t = svc.get_turn(db, user.id, turn_id)
    except svc.NotFound as e:
        raise _404(e)
    return svc.turn_dict(t)


@router.post("/turns/{turn_id}/retry")
def retry_turn(turn_id: int, background: BackgroundTasks, db: Session = Depends(get_db),
               user: AuthUser = Depends(_user)):
    """Reads the tasks again from a failed turn's transcript (e.g. Claude was busy)."""
    try:
        t = svc.retry_turn(db, user.id, turn_id)
    except svc.NotFound as e:
        raise _404(e)
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))
    background.add_task(svc.process_turn, t.id, _speaker(user), None)
    return svc.turn_dict(t)


@router.get("/turns/{turn_id}/download")
def download(turn_id: int, format: str = Query("xlsx", pattern="^(xlsx|csv)$"),
             db: Session = Depends(get_db), user: AuthUser = Depends(_user)):
    try:
        t = svc.get_turn(db, user.id, turn_id)
    except svc.NotFound as e:
        raise _404(e)
    if t.status != "done" or not t.result:
        raise HTTPException(status_code=409, detail="This update hasn't been read yet.")
    stem = re.sub(r"[\s_]+", "_", re.sub(r"[^A-Za-z0-9 _-]+", "", t.result.get("title") or "Tasks").strip()) or "Tasks"
    stem = f"{stem}_{t.created_at:%Y-%m-%d}" if t.created_at else stem
    if format == "csv":
        body, mime = export.to_csv(t.result), "text/csv; charset=utf-8"
    else:
        body = export.to_xlsx(t.result, t.transcript or "")
        mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    return Response(content=body, media_type=mime,
                    headers={"Content-Disposition": f'attachment; filename="{stem}.{format}"'})


# ─── Ticket drafts in a voice turn: follow-up questions, taps, create ─────────

class AnswerBody(BaseModel):
    text: str
    spoken: bool = False


class DraftEdit(BaseModel):
    title: str | None = None
    details: str | None = None
    assignee: str | None = None
    deadline: str | None = None      # YYYY-MM-DD, or null to clear
    priority: str | None = None
    skip: bool | None = None


def _turn_for_tickets(db: Session, user: AuthUser, turn_id: int):
    try:
        return tk.turn_owner_check(db, user.id, turn_id)
    except tk.NotFound as e:
        raise HTTPException(status_code=404, detail=str(e))
    except tk.Conflict as e:
        raise HTTPException(status_code=409, detail=str(e))


@router.post("/turns/{turn_id}/answer")
def answer(turn_id: int, body: AnswerBody, db: Session = Depends(get_db), user: AuthUser = Depends(_user)):
    """The speaker's answer to "who should do this / by when?", e.g. "Rahul, by Friday"."""
    t = _turn_for_tickets(db, user, turn_id)
    if not body.text.strip():
        raise HTTPException(status_code=422, detail="I didn't catch an answer.")
    try:
        tk.answer_questions(db, t, body.text.strip(), svc.today(), _speaker(user), svc.known_names(db),
                            svc.team_names(db))
    except tk.Conflict as e:
        raise HTTPException(status_code=409, detail=str(e))
    return svc.turn_dict(t)


@router.patch("/turns/{turn_id}/tasks/{index}")
def edit_draft(turn_id: int, index: int, body: DraftEdit, db: Session = Depends(get_db),
               user: AuthUser = Depends(_user)):
    """A tap on a draft: pick who or when, fix the wording, or leave it out (skip)."""
    t = _turn_for_tickets(db, user, turn_id)
    try:
        tk.edit_draft(db, t, index, body.model_dump(exclude_unset=True), svc.today())
    except tk.NotFound as e:
        raise HTTPException(status_code=404, detail=str(e))
    except tk.Conflict as e:
        raise HTTPException(status_code=409, detail=str(e))
    return svc.turn_dict(t)


class CreateTicketsBody(BaseModel):
    board_id: int | None = None      # None = direct tasks, on no board


@router.post("/turns/{turn_id}/tickets", status_code=201)
def create_tickets(turn_id: int, body: CreateTicketsBody | None = None, db: Session = Depends(get_db),
                   user: AuthUser = Depends(_user)):
    """Makes tickets from this update's tasks, once each has an owner and a deadline, on a board
    the user is on, or as direct tasks."""
    t = _turn_for_tickets(db, user, turn_id)
    board_id = body.board_id if body else None
    try:
        made = tk.create_tickets(db, t, user, board_id)
    except tk.NotFound as e:
        raise HTTPException(status_code=404, detail=str(e))
    except tk.Conflict as e:
        raise HTTPException(status_code=409, detail=str(e))
    today = svc.today()
    names = bd.board_names(db, [board_id])
    return {"turn": svc.turn_dict(t), "tickets": [tk.ticket_dict(x, today, boards=names) for x in made]}


# ─── Tickets ─────────────────────────────────────────────────────────────────

class TicketEdit(BaseModel):
    title: str | None = None
    details: str | None = None
    assignee: str | None = None
    deadline: str | None = None
    status: str | None = None
    priority: str | None = None
    progress_pct: int | None = None
    blockers: str | None = None
    board_id: int | None = None      # sent as null: take it off its board (a direct task)


class TicketCreate(BaseModel):
    title: str
    details: str | None = None
    assignee: str | None = None
    deadline: str | None = None      # YYYY-MM-DD
    priority: str | None = None
    status: str | None = None        # todo | in_progress | in_review | done
    parent_id: int | None = None     # makes it a subtask
    board_id: int | None = None      # None = a direct task


class LinkBody(BaseModel):
    ticket: str                      # "T-12"
    kind: str                        # blocks | is blocked by | relates to | duplicates | is duplicated by


class UpdateBody(BaseModel):
    text: str
    spoken: bool = False


def _ticket(db: Session, ticket_id: int, user: AuthUser):
    try:
        return tk.get_visible(db, user, ticket_id)
    except tk.NotFound as e:
        raise HTTPException(status_code=404, detail=str(e))


def _scope_errors(fn):
    try:
        return fn()
    except tk.NotFound as e:
        raise HTTPException(status_code=404, detail=str(e))
    except tk.Conflict as e:
        raise HTTPException(status_code=403, detail=str(e))


_SCOPE = "^(board|mine|reported|all)$"
_VIEW = "^(all|mine|open|overdue|blocked|done|reported)$"


@router.get("/tickets")
def list_tickets(view: str = Query("all", pattern=_VIEW), q: str | None = None,
                 scope: str | None = Query(None, pattern=_SCOPE), board_id: int | None = None,
                 db: Session = Depends(get_db), user: AuthUser = Depends(_user)):
    """Tickets in one place, overdue first; the app groups them into status columns.
    scope: board (with board_id) | mine (assigned to me on any board) | reported (assigned by me)
    | all (everything I may see). `counts` gives the number in each view and status."""
    return _scope_errors(lambda: tk.list_tickets(db, user, view, q, svc.today(), scope, board_id))


@router.post("/tickets", status_code=201)
def create_ticket(body: TicketCreate, db: Session = Depends(get_db), user: AuthUser = Depends(_user)):
    """A ticket made by hand: a subtask (parent_id) or one added on the board."""
    try:
        t = tk.create_ticket(db, user, body.model_dump())
    except tk.NotFound as e:
        raise HTTPException(status_code=404, detail=str(e))
    except tk.Conflict as e:
        raise HTTPException(status_code=409, detail=str(e))
    return tk.ticket_with_history(db, t.id, svc.today(), user)


@router.get("/tickets/export")
def export_tickets(scope: str = Query("all", pattern=_SCOPE), board_id: int | None = None,
                   db: Session = Depends(get_db), user: AuthUser = Depends(_user)):
    """The tickets in one place (a board, my tasks, assigned by me, everything I may see) as Excel."""
    today = svc.today()
    data = _scope_errors(lambda: tk.export_xlsx(db, today, user, scope, board_id))
    return Response(content=data,
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="tickets_{today.isoformat()}.xlsx"'})


@router.get("/tickets/{ticket_id}")
def get_ticket(ticket_id: int, db: Session = Depends(get_db), user: AuthUser = Depends(_user)):
    _ticket(db, ticket_id, user)
    return tk.ticket_with_history(db, ticket_id, svc.today(), user)


@router.patch("/tickets/{ticket_id}")
def edit_ticket(ticket_id: int, body: TicketEdit, db: Session = Depends(get_db), user: AuthUser = Depends(_user)):
    t = _ticket(db, ticket_id, user)
    try:
        tk.edit_ticket(db, t, user, body.model_dump(exclude_unset=True))
    except tk.NotFound as e:
        raise HTTPException(status_code=404, detail=str(e))
    except tk.Conflict as e:
        raise HTTPException(status_code=409, detail=str(e))
    return tk.ticket_with_history(db, ticket_id, svc.today(), user)


@router.post("/tickets/{ticket_id}/updates", status_code=201)
def post_update(ticket_id: int, body: UpdateBody, db: Session = Depends(get_db), user: AuthUser = Depends(_user)):
    """A spoken or typed update ("70 percent done, waiting on steel"): kept as a comment, and the
    status, progress, blocker or new deadline in it are applied to the ticket."""
    t = _ticket(db, ticket_id, user)
    if not body.text.strip():
        raise HTTPException(status_code=422, detail="Say or type an update.")
    if len(body.text) > MAX_TEXT_CHARS:
        raise HTTPException(status_code=422, detail=f"Keep updates under {MAX_TEXT_CHARS} characters.")
    return tk.post_update(db, t, user, body.text, body.spoken, svc.today())


@router.post("/tickets/{ticket_id}/links", status_code=201)
def add_link(ticket_id: int, body: LinkBody, db: Session = Depends(get_db), user: AuthUser = Depends(_user)):
    """Links another work item: "T-3 blocks T-5", "relates to", "duplicates"."""
    t = _ticket(db, ticket_id, user)
    try:
        tk.add_link(db, t, user, body.ticket, body.kind)
    except tk.NotFound as e:
        raise HTTPException(status_code=404, detail=str(e))
    except tk.Conflict as e:
        raise HTTPException(status_code=409, detail=str(e))
    return tk.ticket_with_history(db, ticket_id, svc.today(), user)


@router.delete("/tickets/{ticket_id}/links/{link_id}")
def remove_link(ticket_id: int, link_id: int, db: Session = Depends(get_db), user: AuthUser = Depends(_user)):
    t = _ticket(db, ticket_id, user)
    try:
        tk.remove_link(db, t, user, link_id)
    except tk.NotFound as e:
        raise HTTPException(status_code=404, detail=str(e))
    return tk.ticket_with_history(db, ticket_id, svc.today(), user)


@router.delete("/tickets/{ticket_id}", status_code=204)
def delete_ticket(ticket_id: int, db: Session = Depends(get_db), user: AuthUser = Depends(_user)):
    t = _ticket(db, ticket_id, user)
    try:
        tk.delete_ticket(db, t, user)
    except tk.Conflict as e:
        raise HTTPException(status_code=403, detail=str(e))
    return Response(status_code=204)


# ─── Attachments ─────────────────────────────────────────────────────────────

@router.post("/tickets/{ticket_id}/attachments", status_code=201)
async def add_attachments(ticket_id: int, files: list[UploadFile] = File(...), db: Session = Depends(get_db),
                          user: AuthUser = Depends(_user)):
    """Attaches Excel, Word, PDF or photo files (up to 10 at a time, VOICE_MAX_FILE_MB each)."""
    t = _ticket(db, ticket_id, user)
    limit = settings.max_file_mb * 1024 * 1024
    read: list[tuple[str, bytes]] = []
    for f in files[:att.MAX_FILES_PER_UPLOAD + 1]:
        data = await f.read(limit + 1)   # one byte over the limit is enough to say it's too big
        read.append((f.filename or "file", data))
    try:
        att.add(db, t, user, read)
    except att.Rejected as e:
        raise HTTPException(status_code=422, detail=str(e))
    return tk.ticket_with_history(db, ticket_id, svc.today(), user)


@router.get("/tickets/{ticket_id}/attachments/{attachment_id}")
def get_attachment(ticket_id: int, attachment_id: int, inline: bool = False, db: Session = Depends(get_db),
                   user: AuthUser = Depends(_user)):
    """The file itself; inline=true to open it in the browser (PDF, photos) rather than download."""
    t = _ticket(db, ticket_id, user)
    try:
        a = att.get(db, t, attachment_id)
    except att.Rejected as e:
        raise HTTPException(status_code=404, detail=str(e))
    path = att.path_of(a)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="That file is missing. Attach it again.")
    return FileResponse(path, media_type=a.content_type or "application/octet-stream", filename=a.filename,
                        content_disposition_type="inline" if inline else "attachment")


@router.delete("/tickets/{ticket_id}/attachments/{attachment_id}")
def remove_attachment(ticket_id: int, attachment_id: int, db: Session = Depends(get_db),
                      user: AuthUser = Depends(_user)):
    t = _ticket(db, ticket_id, user)
    try:
        att.remove(db, t, user, att.get(db, t, attachment_id))
    except att.Rejected as e:
        raise HTTPException(status_code=404, detail=str(e))
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e))
    return tk.ticket_with_history(db, ticket_id, svc.today(), user)


# ─── Notifications ───────────────────────────────────────────────────────────

class ReadBody(BaseModel):
    ids: list[int] | None = None     # None: all of mine


@router.get("/notifications")
def list_notifications(limit: int = Query(30, ge=1, le=100), db: Session = Depends(get_db),
                       user: AuthUser = Depends(_user)):
    """My latest notifications, newest first, and how many are unread."""
    return nt.for_user(db, user, limit)


@router.get("/notifications/unread")
def unread_notifications(db: Session = Depends(get_db), user: AuthUser = Depends(_user)):
    """How many I haven't read: the bell's badge and the dashboard card."""
    return {"unread": nt.unread_count(db, user)}


@router.post("/notifications/read")
def read_notifications(body: ReadBody, db: Session = Depends(get_db), user: AuthUser = Depends(_user)):
    """Marks some (ids) or all of mine read."""
    nt.mark_read(db, user, body.ids)
    return {"unread": nt.unread_count(db, user)}


# ─── Boards ──────────────────────────────────────────────────────────────────

class BoardBody(BaseModel):
    name: str | None = None
    kind: str | None = None              # team | project
    description: str | None = None
    visibility: str | None = None        # hidden | listed
    project_id: int | None = None        # a company project, for a project board
    member_ids: list[int] | None = None  # people to add when creating


class MemberBody(BaseModel):
    user_id: int
    role: str = "member"                 # manager | member


class RoleBody(BaseModel):
    role: str


class AccessBody(BaseModel):
    note: str | None = None


class DecisionBody(BaseModel):
    approve: bool


def _board_call(fn):
    try:
        return fn()
    except bd.NotFound as e:
        raise HTTPException(status_code=404, detail=str(e))
    except bd.Forbidden as e:
        raise HTTPException(status_code=403, detail=str(e))
    except bd.Conflict as e:
        raise HTTPException(status_code=409, detail=str(e))


@router.get("/boards")
def list_boards(db: Session = Depends(get_db), user: AuthUser = Depends(_user)):
    """Boards I'm on, then listed boards I could ask to join (admins: every board)."""
    return bd.list_boards(db, user, svc.today())


@router.post("/boards", status_code=201)
def create_board(body: BoardBody, db: Session = Depends(get_db), user: AuthUser = Depends(_user)):
    """A new board; whoever creates it is its manager."""
    b = _board_call(lambda: bd.create_board(db, user, body.model_dump(exclude_unset=True)))
    return bd.board_detail(db, user, b.id, svc.today())


@router.get("/boards/{board_id}")
def get_board(board_id: int, db: Session = Depends(get_db), user: AuthUser = Depends(_user)):
    """Members (and, for managers, requests to join); a listed board's name only, to others."""
    return _board_call(lambda: bd.board_detail(db, user, board_id, svc.today()))


@router.patch("/boards/{board_id}")
def update_board(board_id: int, body: BoardBody, db: Session = Depends(get_db), user: AuthUser = Depends(_user)):
    changes = body.model_dump(exclude_unset=True)
    changes.pop("member_ids", None)
    _board_call(lambda: bd.update_board(db, user, board_id, changes))
    return bd.board_detail(db, user, board_id, svc.today())


@router.delete("/boards/{board_id}", status_code=204)
def delete_board(board_id: int, db: Session = Depends(get_db), user: AuthUser = Depends(_user)):
    """The board goes; its tickets stay with the people they're assigned to, as direct tasks."""
    _board_call(lambda: bd.delete_board(db, user, board_id))
    return Response(status_code=204)


@router.post("/boards/{board_id}/members")
def add_member(board_id: int, body: MemberBody, db: Session = Depends(get_db), user: AuthUser = Depends(_user)):
    """A manager gives someone access (that's how a team member gets a project)."""
    _board_call(lambda: bd.add_member(db, user, board_id, body.user_id, body.role))
    return bd.board_detail(db, user, board_id, svc.today())


@router.patch("/boards/{board_id}/members/{user_id}")
def set_role(board_id: int, user_id: int, body: RoleBody, db: Session = Depends(get_db),
             user: AuthUser = Depends(_user)):
    _board_call(lambda: bd.set_role(db, user, board_id, user_id, body.role))
    return bd.board_detail(db, user, board_id, svc.today())


@router.delete("/boards/{board_id}/members/{user_id}")
def remove_member(board_id: int, user_id: int, db: Session = Depends(get_db), user: AuthUser = Depends(_user)):
    """A manager removes someone, or you leave (your own id)."""
    _board_call(lambda: bd.remove_member(db, user, board_id, user_id))
    if user_id == user.id:
        return {"left": True}
    return bd.board_detail(db, user, board_id, svc.today())


@router.post("/boards/{board_id}/requests", status_code=201)
def request_access(board_id: int, body: AccessBody, db: Session = Depends(get_db), user: AuthUser = Depends(_user)):
    """Ask to join a listed board; its managers see it."""
    _board_call(lambda: bd.request_access(db, user, board_id, body.note))
    return bd.board_detail(db, user, board_id, svc.today())


@router.post("/boards/{board_id}/requests/{request_id}")
def decide_request(board_id: int, request_id: int, body: DecisionBody, db: Session = Depends(get_db),
                   user: AuthUser = Depends(_user)):
    _board_call(lambda: bd.decide_request(db, user, board_id, request_id, body.approve))
    return bd.board_detail(db, user, board_id, svc.today())


@router.get("/projects")
def company_projects(db: Session = Depends(get_db)):
    """Global OS projects, to link a project board to."""
    return bd.projects(db)
