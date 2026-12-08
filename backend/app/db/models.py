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


class BbsJob(Base):
    """Legacy (pre-project) BBS upload. No longer used by the app; the table is kept so
    existing rows aren't lost. Superseded by the bbs_* tables below."""
    __tablename__ = "bbs_jobs"
    id = Column(Integer, primary_key=True)
    created_by = Column(String)
    filename = Column(String, nullable=False)
    # uploaded → reading → needs_settings → computing → done | failed
    status = Column(String, nullable=False, default="uploaded")
    message = Column(Text)
    notes_json = Column(Text)       # what the drawing's general notes say
    strips_json = Column(Text)      # beam lines read from the drawing
    settings_json = Column(Text)    # confirmed lap / cover / stock / offcut settings
    lines_json = Column(Text)       # BBS lines (editable)
    issues_json = Column(Text)
    plan_json = Column(Text)        # cutting plan per dia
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
    # soft delete: hidden from the register but kept, because BBS drawings link to its revisions.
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


# ─── BBS module (bar bending schedules per project) ────────────────────────────
# JSON columns are JSONB on PostgreSQL and JSON (text) on SQLite.
Json = JSON().with_variant(JSONB(), "postgresql")


class BbsConsultant(Base):
    """A structural consultant whose drafting style the BBS reader learns."""
    __tablename__ = "bbs_consultants"
    id = Column(Integer, primary_key=True)
    name = Column(String, nullable=False, unique=True)
    notes = Column(Text)
    created_by_id = Column(Integer, ForeignKey("auth_users.id"))
    created_at = Column(DateTime, default=datetime.utcnow)


class BbsConsultantProfile(Base):
    """Versioned drafting conventions of a consultant (layers, ID patterns, callouts)."""
    __tablename__ = "bbs_consultant_profiles"
    id = Column(Integer, primary_key=True)
    consultant_id = Column(Integer, ForeignKey("bbs_consultants.id"), nullable=False, index=True)
    version = Column(Integer, nullable=False)
    status = Column(String, nullable=False, default="active")  # proposed | active | rejected | retired
    layer_map_json = Column(Json, nullable=False, default=dict)
    id_patterns_json = Column(Json, nullable=False, default=list)
    abbreviations_json = Column(Json, nullable=False, default=dict)
    callout_rules_json = Column(Json, nullable=False, default=dict)
    note = Column(Text)
    created_at = Column(DateTime, default=datetime.utcnow)
    approved_by_id = Column(Integer, ForeignKey("auth_users.id"))
    approved_at = Column(DateTime)
    __table_args__ = (UniqueConstraint("consultant_id", "version"),)


class BbsProjectSettings(Base):
    """BBS rules for one project (covers, grades, laps, hooks…). One row per project."""
    __tablename__ = "bbs_project_settings"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False, unique=True)
    consultant_id = Column(Integer, ForeignKey("bbs_consultants.id"))
    concrete_grade = Column(String, nullable=False)
    steel_grade = Column(String, nullable=False)
    cover_json = Column(Json, nullable=False)
    lap_rule_json = Column(Json, nullable=False)
    hook_rules_json = Column(Json, nullable=False)
    bend_deductions_json = Column(Json, nullable=False)
    code_edition = Column(String, nullable=False)
    stock_length_mm = Column(Float, nullable=False)
    rounding_mm = Column(Float, nullable=False)
    other_json = Column(Json, nullable=False, default=dict)  # remaining engine settings
    updated_by_id = Column(Integer, ForeignKey("auth_users.id"))
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class BbsDrawing(Base):
    """One uploaded DWG for a project's BBS, with its converted DXF."""
    __tablename__ = "bbs_drawings"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False, index=True)
    drawing_revision_id = Column(Integer, ForeignKey("drawing_revisions.id"))  # if taken from the register
    filename = Column(String, nullable=False)
    dwg_path = Column(String)   # relative to BBS_DIR
    dxf_path = Column(String)
    sha256 = Column(String(64), nullable=False, index=True)
    size_bytes = Column(Integer, nullable=False, default=0)
    dwg_version = Column(String)
    converter = Column(String)
    converter_version = Column(String)
    # queued → converting → reading → classifying → linking → done | failed
    status = Column(String, nullable=False, default="queued")
    error = Column(Text)
    warnings_json = Column(Json, nullable=False, default=list)
    notes_json = Column(Json)   # general notes as read: grades, covers, lap table (the drawing's specs)
    read_method = Column(String, nullable=False, default="standard", server_default="standard")  # cluster | standard
    uploaded_by_id = Column(Integer, ForeignKey("auth_users.id"))
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class BbsSheet(Base):
    """A sheet (layout or region) inside a BBS drawing."""
    __tablename__ = "bbs_sheets"
    id = Column(Integer, primary_key=True)
    drawing_id = Column(Integer, ForeignKey("bbs_drawings.id"), nullable=False, index=True)
    layout_name = Column(String)
    title = Column(String)
    bbox_json = Column(Json)
    sheet_type = Column(String, nullable=False, default="unknown")
    floor_level = Column(String)
    confidence = Column(Float, nullable=False, default=0)
    svg_path = Column(String)
    corrected = Column(Boolean, nullable=False, default=False)


class BbsTask(Base):
    """Background work status shown in the app (conversion, reading, generation, export)."""
    __tablename__ = "bbs_tasks"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False, index=True)
    drawing_id = Column(Integer, ForeignKey("bbs_drawings.id"))
    run_id = Column(Integer, ForeignKey("bbs_runs.id"))
    task_type = Column(String, nullable=False)
    backend_task_id = Column(String)   # Celery task id when a broker is used
    status = Column(String, nullable=False, default="queued")  # queued | running | done | failed
    stage = Column(String)
    progress_pct = Column(Integer, nullable=False, default=0)
    error = Column(Text)
    created_at = Column(DateTime, default=datetime.utcnow)
    started_at = Column(DateTime)
    finished_at = Column(DateTime)


class BbsMember(Base):
    """A structural member of a project (beam B12 on GF, column C3…)."""
    __tablename__ = "bbs_members"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False, index=True)
    member_type = Column(String, nullable=False)
    member_code = Column(String, nullable=False, index=True)
    floor_level = Column(String, nullable=False, default="")
    count = Column(Integer, nullable=False, default=1)  # identical members
    source = Column(String, nullable=False, default="manual")  # manual | drawing
    status = Column(String, nullable=False, default="not_detectable")  # ready | partial | not_detectable | conflict
    missing_json = Column(Json, nullable=False, default=list)
    created_by_id = Column(Integer, ForeignKey("auth_users.id"))
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    __table_args__ = (UniqueConstraint("project_id", "member_type", "member_code", "floor_level"),)


class BbsMemberFact(Base):
    """One fact about a member (geometry, a reinforcement group…) from one source."""
    __tablename__ = "bbs_member_facts"
    id = Column(Integer, primary_key=True)
    member_id = Column(Integer, ForeignKey("bbs_members.id"), nullable=False, index=True)
    fact_type = Column(String, nullable=False)
    value_json = Column(Json, nullable=False)
    source_drawing_id = Column(Integer, ForeignKey("bbs_drawings.id"))
    source_sheet_id = Column(Integer, ForeignKey("bbs_sheets.id"))
    source_handles_json = Column(Json, nullable=False, default=list)
    confidence = Column(Float, nullable=False, default=1.0)
    extractor = Column(String, nullable=False, default="user")  # rule | llm | user
    extractor_version = Column(String)
    status = Column(String, nullable=False, default="active")  # active | superseded | conflict
    created_by_id = Column(Integer, ForeignKey("auth_users.id"))
    created_at = Column(DateTime, default=datetime.utcnow)


class BbsRequirement(Base):
    """Recipe: which facts a member type needs, and which drawings usually supply them."""
    __tablename__ = "bbs_requirements"
    id = Column(Integer, primary_key=True)
    member_type = Column(String, nullable=False)
    fact_type = Column(String, nullable=False)
    required = Column(Boolean, nullable=False, default=True)
    typical_sheet_types_json = Column(Json, nullable=False, default=list)
    description = Column(String)
    __table_args__ = (UniqueConstraint("member_type", "fact_type"),)


class BbsRun(Base):
    """One BBS generation for a set of members. Approved runs are locked; edits make a revision."""
    __tablename__ = "bbs_runs"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False, index=True)
    title = Column(String)
    member_ids_json = Column(Json, nullable=False, default=list)
    member_specs_json = Column(Json, nullable=False, default=list)  # engine input as used
    engine_version = Column(String, nullable=False)
    settings_snapshot_json = Column(Json, nullable=False)
    status = Column(String, nullable=False, default="draft")  # draft | approved | superseded
    revision = Column(Integer, nullable=False, default=1)
    parent_run_id = Column(Integer, ForeignKey("bbs_runs.id"))
    # set on the draft generated automatically when this drawing was read
    source_drawing_id = Column(Integer, ForeignKey("bbs_drawings.id"), index=True)
    totals_json = Column(Json, nullable=False, default=dict)
    created_by_id = Column(Integer, ForeignKey("auth_users.id"))
    created_at = Column(DateTime, default=datetime.utcnow)
    approved_by_id = Column(Integer, ForeignKey("auth_users.id"))
    approved_at = Column(DateTime)


class BbsBar(Base):
    """One row of a BBS run."""
    __tablename__ = "bbs_bars"
    id = Column(Integer, primary_key=True)
    run_id = Column(Integer, ForeignKey("bbs_runs.id"), nullable=False, index=True)
    member_id = Column(Integer, ForeignKey("bbs_members.id"))
    sort_order = Column(Integer, nullable=False, default=0)
    bar_mark = Column(String, nullable=False)
    member_code = Column(String, nullable=False)
    member_type = Column(String, nullable=False)
    floor_level = Column(String, nullable=False, default="")
    role = Column(String)
    description = Column(String)
    shape_key = Column(String, nullable=False)
    shape_code = Column(String, nullable=False)
    params_json = Column(Json, nullable=False)
    dia_mm = Column(Integer, nullable=False)
    nos_per_member = Column(Integer, nullable=False)
    members = Column(Integer, nullable=False, default=1)
    nos = Column(Integer, nullable=False)
    laps = Column(Integer, nullable=False, default=0)
    pieces_json = Column(Json, nullable=False, default=list)
    cut_length_mm = Column(Float, nullable=False)
    total_length_m = Column(Float, nullable=False)
    weight_kg = Column(Float, nullable=False)
    confidence = Column(Float, nullable=False, default=1.0)
    source_fact_id = Column(Integer, ForeignKey("bbs_member_facts.id"))
    flags_json = Column(Json, nullable=False, default=list)
    trace_json = Column(Json, nullable=False, default=list)
    overridden = Column(Boolean, nullable=False, default=False)


class BbsCorrection(Base):
    """Every engineer edit (sheet type, fact, bar row), with a reason code — the learning data."""
    __tablename__ = "bbs_corrections"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False, index=True)
    target_type = Column(String, nullable=False)  # sheet | fact | bar | flag
    target_id = Column(Integer, nullable=False)
    field = Column(String, nullable=False)
    before_json = Column(Json)
    after_json = Column(Json)
    reason_code = Column(String, nullable=False)
    note = Column(Text)
    consultant_id = Column(Integer, ForeignKey("bbs_consultants.id"))
    drawing_id = Column(Integer, ForeignKey("bbs_drawings.id"))
    user_id = Column(Integer, ForeignKey("auth_users.id"), nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)


class BbsLlmCall(Base):
    """Every Claude call made for the BBS module: cached by content hash, with tokens and cost."""
    __tablename__ = "bbs_llm_calls"
    id = Column(Integer, primary_key=True)
    cache_key = Column(String(64), nullable=False, index=True)
    project_id = Column(Integer, ForeignKey("projects.id"), index=True)
    drawing_id = Column(Integer, ForeignKey("bbs_drawings.id"))
    purpose = Column(String, nullable=False)        # e.g. read_sheet
    model = Column(String, nullable=False)
    prompt_version = Column(String, nullable=False)
    status = Column(String, nullable=False, default="ok")  # ok | error | refused | skipped
    input_tokens = Column(Integer, nullable=False, default=0)
    output_tokens = Column(Integer, nullable=False, default=0)
    cache_read_tokens = Column(Integer, nullable=False, default=0)
    cost_usd = Column(Float, nullable=False, default=0)
    response_json = Column(Json)
    error = Column(Text)
    created_at = Column(DateTime, default=datetime.utcnow)
