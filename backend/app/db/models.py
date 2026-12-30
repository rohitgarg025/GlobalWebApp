from datetime import datetime, date

from sqlalchemy import (
    Column, Integer, String, Float, DateTime, Date, ForeignKey, Text,
    UniqueConstraint, Boolean, JSON,
)
from sqlalchemy.dialects.postgresql import JSONB

from app.db.database import Base


class AuthRole(Base):
    """A role is a named set of accessible module ids (JSON-encoded list)."""
    __tablename__ = "auth_roles"
    id = Column(Integer, primary_key=True)
    name = Column(String, nullable=False, unique=True)
    modules = Column(Text, nullable=False, default="[]")  # JSON list[str]
    is_system = Column(Boolean, nullable=False, default=False)


class AuthUser(Base):
    __tablename__ = "auth_users"
    id = Column(Integer, primary_key=True)
    email = Column(String, nullable=False, unique=True)  # lowercase
    display_name = Column(String)
    picture_url = Column(String)
    role_id = Column(Integer, ForeignKey("auth_roles.id"), nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)
    last_login_at = Column(DateTime)


class Project(Base):
    """Company-wide project master. Created by admins only."""
    __tablename__ = "projects"
    id = Column(Integer, primary_key=True)
    name = Column(String, nullable=False, unique=True)
    code = Column(String)
    location = Column(String)
    client_name = Column(String)
    status = Column(String, nullable=False, default="active")  # active | archived
    created_at = Column(DateTime, default=datetime.utcnow)
    created_by = Column(String)


class ProjectMember(Base):
    """A user's role on one project: owner | admin | editor | viewer.

    A user sees only the projects they are a member of (global admins see all); what they
    may do there also needs the module in their global role."""
    __tablename__ = "project_members"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("auth_users.id", ondelete="CASCADE"), nullable=False, index=True)
    role = Column(String, nullable=False, default="viewer")
    created_at = Column(DateTime, default=datetime.utcnow)
    created_by_id = Column(Integer, ForeignKey("auth_users.id"))
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    __table_args__ = (UniqueConstraint("project_id", "user_id"),)


class SubProject(Base):
    """A block, building or phase of a project. Every project keeps at least one; a project with
    a single building has one that carries the project's own name."""
    __tablename__ = "sub_projects"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String, nullable=False)
    code = Column(String, unique=True)  # the ERP's sub-project code
    status = Column(String, nullable=False, default="active")  # active | archived
    created_at = Column(DateTime, default=datetime.utcnow)
    created_by = Column(String)
    __table_args__ = (UniqueConstraint("project_id", "name"),)


class QsActivity(Base):
    __tablename__ = "qs_activities"
    id = Column(Integer, primary_key=True)
    name = Column(String, nullable=False, unique=True)
    unit = Column(String, nullable=False)  # e.g. CUM, SQM, RMT, NOS


class QsFloor(Base):
    __tablename__ = "qs_floors"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False)
    name = Column(String, nullable=False)  # e.g. B2, B1, GF, FF, RF
    display_order = Column(Integer, nullable=False, default=0)
    floor_height_m = Column(Float)  # floor-to-floor height, metres
    built_up_area_sqm = Column(Float)  # built-up area, square metres
    __table_args__ = (UniqueConstraint("project_id", "name"),)


class QsBaseline(Base):
    """Locked GFC Drawing quantity per (project, activity, floor).
    Created on first submission; subsequent changes are logged."""
    __tablename__ = "qs_baselines"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False)
    activity_id = Column(Integer, ForeignKey("qs_activities.id"), nullable=False)
    floor_id = Column(Integer, ForeignKey("qs_floors.id"), nullable=False)
    total_estimated_qty = Column(Float, nullable=False)
    locked_by = Column(String)
    locked_at = Column(DateTime, default=datetime.utcnow)
    __table_args__ = (UniqueConstraint("project_id", "activity_id", "floor_id"),)


class QsMonthlyEntry(Base):
    """Monthly progress data per (project, activity, floor, month)."""
    __tablename__ = "qs_monthly_entries"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False)
    activity_id = Column(Integer, ForeignKey("qs_activities.id"), nullable=False)
    floor_id = Column(Integer, ForeignKey("qs_floors.id"), nullable=False)
    month = Column(String, nullable=False)  # YYYY-MM
    estimate_actual_qty_till_date = Column(Float, nullable=False)
    actual_qty = Column(Float, nullable=False)
    justification = Column(Text)
    submitted_by = Column(String)
    submitted_at = Column(DateTime, default=datetime.utcnow)
    __table_args__ = (UniqueConstraint("project_id", "activity_id", "floor_id", "month"),)


class QsBaselineChangeLog(Base):
    """Audit trail when total_estimated_qty is changed after locking."""
    __tablename__ = "qs_baseline_changes"
    id = Column(Integer, primary_key=True)
    baseline_id = Column(Integer, ForeignKey("qs_baselines.id"), nullable=False)
    old_value = Column(Float, nullable=False)
    new_value = Column(Float, nullable=False)
    reason = Column(Text, nullable=False)
    changed_by = Column(String)
    changed_at = Column(DateTime, default=datetime.utcnow)


class PmActivity(Base):
    """A scheduled task on a project (not the QS quantity catalogue)."""
    __tablename__ = "pm_activities"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False)
    name = Column(String, nullable=False)
    code = Column(String, nullable=False)
    duration_days = Column(Integer, nullable=False)
    start_date = Column(Date, nullable=False)
    finish_date = Column(Date, nullable=False)
    start_mode = Column(String, nullable=False, default="manual")  # auto | manual
    row_type = Column(String, nullable=False, default="activity")  # activity | group
    parent_id = Column(Integer, ForeignKey("pm_activities.id"), nullable=True)  # owning group
    floor_id = Column(Integer, ForeignKey("qs_floors.id"), nullable=True)
    quantity = Column(Float)
    unit = Column(String)
    sort_order = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    created_by = Column(String)
    # Progress, cached from the latest PmProgressEntry so the grid and Gantt read one row.
    actual_start = Column(Date)
    actual_finish = Column(Date)
    percent_complete = Column(Float)
    qty_done = Column(Float)
    __table_args__ = (UniqueConstraint("project_id", "code"),)


class PmProgressEntry(Base):
    """Cumulative progress of one activity as of a date (one entry per activity per date)."""
    __tablename__ = "pm_progress_entries"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False)
    activity_id = Column(Integer, ForeignKey("pm_activities.id"), nullable=False)
    as_of_date = Column(Date, nullable=False)
    percent_complete = Column(Float, nullable=False, default=0)
    qty_done = Column(Float)
    remarks = Column(Text)
    created_by = Column(String)
    created_at = Column(DateTime, default=datetime.utcnow)
    __table_args__ = (UniqueConstraint("activity_id", "as_of_date"),)


class PmScheduleRevision(Base):
    """Rev 0 is the frozen baseline; later revisions are published with a reason.

    A draft revision is open while the plan is being revised; publishing snapshots the plan."""
    __tablename__ = "pm_schedule_revisions"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False)
    rev_no = Column(Integer, nullable=False)
    status = Column(String, nullable=False, default="published")  # draft | published
    reason = Column(Text)
    created_by = Column(String)
    created_at = Column(DateTime, default=datetime.utcnow)
    published_at = Column(DateTime)
    __table_args__ = (UniqueConstraint("project_id", "rev_no"),)


class PmRevisionActivity(Base):
    """Snapshot of one schedule row as it was in a published revision."""
    __tablename__ = "pm_revision_activities"
    id = Column(Integer, primary_key=True)
    revision_id = Column(Integer, ForeignKey("pm_schedule_revisions.id"), nullable=False)
    activity_id = Column(Integer, nullable=False)  # no FK: the row may be deleted later
    code = Column(String, nullable=False)
    name = Column(String, nullable=False)
    row_type = Column(String, nullable=False)
    parent_id = Column(Integer)
    floor_id = Column(Integer)
    duration_days = Column(Integer, nullable=False)
    start_date = Column(Date, nullable=False)
    finish_date = Column(Date, nullable=False)
    start_mode = Column(String, nullable=False)
    quantity = Column(Float)
    unit = Column(String)
    sort_order = Column(Integer, nullable=False, default=0)
    predecessors = Column(JSON().with_variant(JSONB(), "postgresql"))  # [{id, type, lag}]


class PmCodeCounter(Base):
    """Last COD number issued per (project, prefix) so codes are never reused."""
    __tablename__ = "pm_code_counters"
    project_id = Column(Integer, ForeignKey("projects.id"), primary_key=True)
    prefix = Column(String, primary_key=True)  # A = activity, G = group
    last_number = Column(Integer, nullable=False, default=0)


class PmActivityLink(Base):
    __tablename__ = "pm_activity_links"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False)
    predecessor_id = Column(Integer, ForeignKey("pm_activities.id"), nullable=False)
    successor_id = Column(Integer, ForeignKey("pm_activities.id"), nullable=False)
    link_type = Column(String, nullable=False, default="FS")
    lag_days = Column(Integer, nullable=False, default=0)
    __table_args__ = (UniqueConstraint("successor_id", "predecessor_id"),)


class PmHindrance(Base):
    __tablename__ = "pm_hindrances"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False)
    activity_id = Column(Integer, ForeignKey("pm_activities.id"), nullable=True)
    raised_on = Column(Date, nullable=False)
    type = Column(String, nullable=False)
    description = Column(Text, nullable=False)
    start_date = Column(Date)
    end_date = Column(Date)
    delay_days = Column(Integer)
    status = Column(String, nullable=False, default="open")  # open | closed
    remarks = Column(Text)
    raised_by = Column(String)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class MprReport(Base):
    """One generated Monthly Progress Report (Report Transformer). The workbook is kept on disk
    and its quantities here, so next month's MPR can show what changed during the month.
    MPRs of a project not (yet) in the app have no project_id and go by erp_project_name."""
    __tablename__ = "mpr_reports"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=True)
    report_month = Column(String, nullable=False)  # YYYY-MM
    erp_project_name = Column(String, nullable=False)  # Project Name in the ERP exports
    file_name = Column(String, nullable=False)
    figures = Column(JSON().with_variant(JSONB(), "postgresql"))  # {"labour": [...], "material": [...]}
    warnings = Column(JSON().with_variant(JSONB(), "postgresql"))  # [str]
    created_by = Column(String)
    created_at = Column(DateTime, default=datetime.utcnow)


class TakeoffJob(Base):
    """A drawing uploaded for quantity takeoff, and the analysis of one floor."""
    __tablename__ = "takeoff_jobs"
    id = Column(Integer, primary_key=True)
    created_by = Column(String)
    filename = Column(String, nullable=False)
    # uploaded → converting → floors_ready → analysing → done | failed
    status = Column(String, nullable=False, default="uploaded")
    message = Column(Text)
    floors_json = Column(Text)        # [{layout, title}]
    floor_layout = Column(String)
    floor_title = Column(String)
    floor_height_m = Column(Float)
    default_slab_mm = Column(Integer)  # used only where the drawing gives no thickness
    members_json = Column(Text)       # measured + interpreted members
    ai_json = Column(Text)            # Claude's interpretation (notes, missing info)
    rows_json = Column(Text)          # {activity: [rows]} — edited measurement rows
    input_tokens = Column(Integer, default=0)
    output_tokens = Column(Integer, default=0)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class Drawing(Base):
    """A drawing sheet in a project's drawing register; its files live in DrawingRevision."""
    __tablename__ = "drawings"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False)
    number = Column(String, nullable=False)  # uppercase, unique per project
    title = Column(String, nullable=False)
    discipline = Column(String, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)
    created_by = Column(String)
    # soft delete: hidden from the register but kept, so its history survives.
    # The number gets a "~deleted-<id>" suffix so a new drawing can reuse it.
    deleted_at = Column(DateTime)
    deleted_by = Column(String)
    __table_args__ = (UniqueConstraint("project_id", "number"),)


class DrawingRevision(Base):
    """One issued file of a drawing (R0, R1, …); the highest rev_no is current."""
    __tablename__ = "drawing_revisions"
    id = Column(Integer, primary_key=True)
    drawing_id = Column(Integer, ForeignKey("drawings.id"), nullable=False)
    rev_no = Column(Integer, nullable=False)
    filename = Column(String, nullable=False)
    fmt = Column(String, nullable=False)  # PDF | DWG
    size_bytes = Column(Integer, nullable=False, default=0)
    remarks = Column(Text)
    uploaded_by = Column(String)
    uploaded_at = Column(DateTime, default=datetime.utcnow)
    preview_status = Column(String, nullable=False, default="none")  # none | pending | ready | failed
    issue_type = Column(String, nullable=False, default="GFC", server_default="GFC")  # GFC | ADVANCE
    deleted_at = Column(DateTime)  # soft delete; rev numbers are never reused
    deleted_by = Column(String)
    __table_args__ = (UniqueConstraint("drawing_id", "rev_no"),)


# ─── BBS module (DXF → bar bending schedule) ───────────────────────────────────

# JSON columns are JSONB on PostgreSQL and JSON (text) on SQLite.
Json = JSON().with_variant(JSONB(), "postgresql")


class BbsJob(Base):
    """One BBS run: DXF files uploaded for a project, read by `app.services.bbs.pipeline`.
    Its files (inputs, BBS.xlsx, result.json, Claude audit log) live in BBS_DIR/jobs/<id>/."""
    __tablename__ = "bbs_jobs"
    id = Column(String, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False, index=True)
    status = Column(String, nullable=False, default="queued")   # queued | running | done | failed
    progress = Column(Float, nullable=False, default=0.0)
    message = Column(Text)
    files = Column(Json)        # uploaded file names
    options = Column(Json)      # pipeline.JobOptions
    result = Column(Json)       # pipeline.summarise(): totals, review item count, Claude usage
    error = Column(Text)
    created_by = Column(String)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


# ─── Contract extractor (contract / work order / PO → key fields as Excel) ─────────────

class ContractJob(Base):
    """One contract extraction: a document uploaded by a user and read by Claude or the private AI
    (`engine` = claude | rag). Not tied to a project. Files live in CONTRACTS_DIR/jobs/<id>/."""
    __tablename__ = "contract_jobs"
    id = Column(String, primary_key=True)
    engine = Column(String, nullable=False)                      # claude | rag
    file_name = Column(String, nullable=False)
    status = Column(String, nullable=False, default="queued")   # queued | running | done | failed
    progress = Column(Float, nullable=False, default=0.0)
    message = Column(Text)
    result = Column(Json)       # {model, pages, fields, timings}
    category = Column(String, index=True)   # tender | potential_project | None (not decided yet)
    error = Column(Text)
    created_by = Column(String, index=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


# ─── Quarterly plan (planned vs achieved quantities per project, per FY quarter) ───────

class QpPlan(Base):
    """A project's plan for one quarter of an Indian financial year (Apr–Mar).
    fy_year is the year the FY starts in: 2026 = FY 2026-27; quarter 1 = Apr–Jun ... 4 = Jan–Mar."""
    __tablename__ = "qp_plans"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    fy_year = Column(Integer, nullable=False)
    quarter = Column(Integer, nullable=False)
    created_by = Column(String)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    __table_args__ = (UniqueConstraint("project_id", "fy_year", "quarter"),)


class QpPlanMonth(Base):
    """One month of a quarterly plan, with the remarks of its Plan and Achieve rows."""
    __tablename__ = "qp_plan_months"
    id = Column(Integer, primary_key=True)
    plan_id = Column(Integer, ForeignKey("qp_plans.id", ondelete="CASCADE"), nullable=False, index=True)
    month = Column(String, nullable=False)  # YYYY-MM
    plan_remarks = Column(Text)
    achieve_remarks = Column(Text)
    __table_args__ = (UniqueConstraint("plan_id", "month"),)


class QpPlanValue(Base):
    """Planned and achieved quantity of one work item in one month (item keys: quarterly_plan_service.ITEMS)."""
    __tablename__ = "qp_plan_values"
    id = Column(Integer, primary_key=True)
    plan_month_id = Column(Integer, ForeignKey("qp_plan_months.id", ondelete="CASCADE"), nullable=False, index=True)
    item_key = Column(String, nullable=False)
    planned_qty = Column(Float)
    achieved_qty = Column(Float)
    __table_args__ = (UniqueConstraint("plan_month_id", "item_key"),)


class QpPqsSheet(Base):
    """Header of a project's Planned Quantity Sheet (PQS) for one plan quarter."""
    __tablename__ = "qp_pqs_sheets"
    id = Column(Integer, primary_key=True)
    plan_id = Column(Integer, ForeignKey("qp_plans.id", ondelete="CASCADE"), nullable=False, unique=True)
    total_area = Column(Float)  # Sq.ft., filled by the project manager
    created_on = Column(Date)  # the sheet's date: set when first saved, never changed after
    # Deadlines set by head office / admin; empty = the default. The project team edits planned
    # quantities through submission_date (default: the day before the quarter starts) and each
    # month's achieved quantity from the month's first day through its deadline (default: the
    # 7th of the next month).
    submission_date = Column(Date)  # the planned-quantity deadline
    ach_deadline_m1 = Column(Date)
    ach_deadline_m2 = Column(Date)
    ach_deadline_m3 = Column(Date)
    updated_by = Column(String)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class QpPqsRow(Base):
    """One PQS row. A high-level row (parent_id null) is a work item picked from
    quarterly_plan_service.ITEMS by an all-project user; its low-level rows (parent_id set)
    are typed by the project team and hold the quantities. m1..m3 are the quarter's months."""
    __tablename__ = "qp_pqs_rows"
    id = Column(Integer, primary_key=True)
    plan_id = Column(Integer, ForeignKey("qp_plans.id", ondelete="CASCADE"), nullable=False, index=True)
    parent_id = Column(Integer, ForeignKey("qp_pqs_rows.id", ondelete="CASCADE"), index=True)
    position = Column(Integer, nullable=False, default=0)
    item_key = Column(String)       # high level only
    description = Column(Text)      # low level only
    plan_m1 = Column(Float)
    plan_m2 = Column(Float)
    plan_m3 = Column(Float)
    ach_m1 = Column(Float)
    ach_m2 = Column(Float)
    ach_m3 = Column(Float)
    start_date = Column(Date)
    finish_date = Column(Date)
    remarks = Column(Text)


class AppSetting(Base):
    """A company-wide setting, stored as JSON under a key (e.g. quarterly_plan.bands)."""
    __tablename__ = "app_settings"
    key = Column(String, primary_key=True)
    value = Column(Json, nullable=False)
    updated_by = Column(String)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


# ─── Voice Assistant ───────────────────────────────────────────────────────────

class VoiceConversation(Base):
    """A chat in the Voice Assistant, listed in its history sidebar. Private to its user."""
    __tablename__ = "voice_conversations"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("auth_users.id"), nullable=False, index=True)
    title = Column(String, nullable=False, default="New chat")
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow)


class VoiceTurn(Base):
    """One spoken (or typed) update in a conversation and the task table read from it.
    Speech becomes text in the browser; no audio reaches the server."""
    __tablename__ = "voice_turns"
    id = Column(Integer, primary_key=True)
    conversation_id = Column(Integer, ForeignKey("voice_conversations.id", ondelete="CASCADE"),
                             nullable=False, index=True)
    input_type = Column(String, nullable=False, default="voice")      # voice | text
    status = Column(String, nullable=False, default="extracting")     # extracting | done | failed
    transcript = Column(Text)
    language = Column(String)
    duration_s = Column(Float)   # length of the voice note
    result = Column(Json)        # {title, tasks: [...], decisions: [...], open_questions: [...]}
    error = Column(Text)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class Ticket(Base):
    """A task in the Voice Assistant's ticket list: a simple, shared Jira. Usually created from a
    spoken update (source_turn_id), assigned to an app user or to anyone by name."""
    __tablename__ = "tickets"
    id = Column(Integer, primary_key=True)
    title = Column(String, nullable=False)
    details = Column(Text)
    assignee_name = Column(String, index=True)            # as shown; may be someone without a login
    assignee_user_id = Column(Integer, ForeignKey("auth_users.id"), index=True)  # when an app user
    deadline = Column(Date, index=True)
    deadline_said = Column(String)                         # "by Friday", "kal tak"
    status = Column(String, nullable=False, default="todo", index=True)  # todo | in_progress | in_review | done
    priority = Column(String)                              # low | medium | high | critical
    progress_pct = Column(Integer)
    blockers = Column(Text)                                # set = flagged as blocked, whatever the status
    parent_id = Column(Integer, ForeignKey("tickets.id", ondelete="CASCADE"), index=True)  # set on a subtask
    board_id = Column(Integer, ForeignKey("boards.id", ondelete="SET NULL"), index=True)  # null = a direct task
    reporter_user_id = Column(Integer, ForeignKey("auth_users.id"), nullable=False)
    reporter_name = Column(String)
    source_turn_id = Column(Integer, ForeignKey("voice_turns.id", ondelete="SET NULL"))
    source_quote = Column(Text)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    closed_at = Column(DateTime)


class TicketUpdate(Base):
    """One entry in a ticket's history: a comment (typed or spoken) and/or field changes."""
    __tablename__ = "ticket_updates"
    id = Column(Integer, primary_key=True)
    ticket_id = Column(Integer, ForeignKey("tickets.id", ondelete="CASCADE"), nullable=False, index=True)
    author_user_id = Column(Integer, ForeignKey("auth_users.id"))
    author_name = Column(String)
    text = Column(Text)                # what was said or typed
    summary = Column(Text)             # the update in clear English (spoken updates)
    via = Column(String, nullable=False, default="text")   # voice | text | system
    changes = Column(Json)             # [{"field": "status", "from": "todo", "to": "in_progress"}, ...]
    created_at = Column(DateTime, default=datetime.utcnow)


class Board(Base):
    """A board of tickets for a team (Sales, Site A) or a project. Whoever creates it manages it.
    hidden: only members know it exists; listed: everyone sees its name and can ask to join,
    but only members see its tickets."""
    __tablename__ = "boards"
    id = Column(Integer, primary_key=True)
    name = Column(String, nullable=False)
    kind = Column(String, nullable=False, default="team")              # team | project
    description = Column(Text)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="SET NULL"), index=True)
    visibility = Column(String, nullable=False, default="hidden")      # hidden | listed
    created_by_user_id = Column(Integer, ForeignKey("auth_users.id"), nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)


class BoardMember(Base):
    __tablename__ = "board_members"
    __table_args__ = (UniqueConstraint("board_id", "user_id", name="uq_board_members_pair"),)
    id = Column(Integer, primary_key=True)
    board_id = Column(Integer, ForeignKey("boards.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("auth_users.id", ondelete="CASCADE"), nullable=False, index=True)
    role = Column(String, nullable=False, default="member")            # manager | member
    added_by_user_id = Column(Integer, ForeignKey("auth_users.id"))
    created_at = Column(DateTime, default=datetime.utcnow)


class BoardAccessRequest(Base):
    __tablename__ = "board_access_requests"
    id = Column(Integer, primary_key=True)
    board_id = Column(Integer, ForeignKey("boards.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("auth_users.id", ondelete="CASCADE"), nullable=False, index=True)
    note = Column(Text)
    status = Column(String, nullable=False, default="pending")         # pending | approved | declined
    decided_by_user_id = Column(Integer, ForeignKey("auth_users.id"))
    created_at = Column(DateTime, default=datetime.utcnow)
    decided_at = Column(DateTime)


class TicketAttachment(Base):
    """A file attached to a ticket (Excel, Word, PDF, a photo). The bytes are kept on disk under
    VOICE_FILES_DIR/<ticket_id>/<stored_name>; the name people see is [filename]."""
    __tablename__ = "ticket_attachments"
    id = Column(Integer, primary_key=True)
    ticket_id = Column(Integer, ForeignKey("tickets.id", ondelete="CASCADE"), nullable=False, index=True)
    filename = Column(String, nullable=False)
    content_type = Column(String)
    size_bytes = Column(Integer, nullable=False)
    stored_name = Column(String, nullable=False)
    uploaded_by_user_id = Column(Integer, ForeignKey("auth_users.id"))
    uploaded_by_name = Column(String)
    created_at = Column(DateTime, default=datetime.utcnow)


class TaskNotification(Base):
    """Something that happened to a user in Task Management: added to a board, a task assigned,
    a request to join answered, an update on a task of theirs. Shown under the bell and on the
    dashboard; also emailed when SMTP is set up."""
    __tablename__ = "task_notifications"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("auth_users.id", ondelete="CASCADE"), nullable=False, index=True)
    kind = Column(String, nullable=False)   # board_added | board_role | board_removed | board_request |
    #                                         request_answered | task_assigned | task_updated
    title = Column(String, nullable=False)
    body = Column(Text)
    board_id = Column(Integer, ForeignKey("boards.id", ondelete="SET NULL"))
    ticket_id = Column(Integer, ForeignKey("tickets.id", ondelete="SET NULL"))
    actor_name = Column(String)
    created_at = Column(DateTime, default=datetime.utcnow)
    read_at = Column(DateTime)


class TicketLink(Base):
    """A linked work item: from_ticket "blocks" / "relates to" / "duplicates" to_ticket."""
    __tablename__ = "ticket_links"
    __table_args__ = (UniqueConstraint("from_ticket_id", "to_ticket_id", name="uq_ticket_links_pair"),)
    id = Column(Integer, primary_key=True)
    from_ticket_id = Column(Integer, ForeignKey("tickets.id", ondelete="CASCADE"), nullable=False, index=True)
    to_ticket_id = Column(Integer, ForeignKey("tickets.id", ondelete="CASCADE"), nullable=False, index=True)
    kind = Column(String, nullable=False)          # blocks | relates | duplicates
    created_by_user_id = Column(Integer, ForeignKey("auth_users.id"))
    created_at = Column(DateTime, default=datetime.utcnow)
