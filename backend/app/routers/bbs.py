"""Bar Bending Schedule module API. Every route needs the `bbs` module; approving needs
`bbs_approve`; project settings and consultant profiles are admin-only."""
from typing import Any, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.db.models import AuthUser
from app.services import project_service
from app.services.auth_deps import require_admin, require_module
from app.services.bbs import drawings
from app.services.bbs import service as svc
from app.services.bbs import attention, xlsx
from app.services.bbs.calc import SHAPES, MemberSpec
from app.services.bbs.calc.members import GEOMETRY, ROLE_LABEL, ROLES
from app.services.bbs.calc.settings import EXPOSURE_COVER, covers_for
from app.services.modules import MODULE_BBS, MODULE_BBS_APPROVE

router = APIRouter(
    prefix="/api/bbs",
    tags=["bbs"],
    dependencies=[Depends(require_module(MODULE_BBS))],
)
_user = require_module(MODULE_BBS)


class SettingsBody(BaseModel):
    settings: dict[str, Any]
    consultant_id: int | None = None


class ConsultantBody(BaseModel):
    name: str
    notes: str | None = None


class ProfileBody(BaseModel):
    layer_map: dict = {}
    id_patterns: list = []
    abbreviations: dict = {}
    callout_rules: dict = {}
    note: str | None = None


class Reason(BaseModel):
    reason_code: str
    note: str | None = None


class FactBody(Reason):
    value: dict


class ConflictBody(Reason):
    fact_id: int | None = None
    value: dict | None = None


class RunBody(BaseModel):
    member_ids: list[int]
    title: str | None = None


class BarBody(Reason):
    changes: dict[str, Any]


class FlagBody(Reason):
    code: str


class SheetBody(Reason):
    sheet_type: str


# ─── reference data ─────────────────────────────────────────────────────────


@router.get("/catalog")
def catalog():
    """Member types, their geometry fields and bar groups, shapes, sheet types and reason codes."""
    return {
        "member_types": [
            {"type": t, "geometry_required": list(GEOMETRY[t][0]), "geometry_optional": list(GEOMETRY[t][1]),
             "roles": [{"role": r, "label": ROLE_LABEL[r]} for r in ROLES[t]]}
            for t in ROLES
        ],
        "shapes": [{"key": s.key, "name": s.name, "params": list(s.params), "optional": list(s.optional),
                    "sketch_svg": s.svg({k: k for k in s.params})} for s in SHAPES.values()],
        "sheet_types": list(svc.SHEET_TYPES),
        "exposure_covers": {e: covers_for(e) for e in EXPOSURE_COVER},
        "reason_codes": [{"code": k, "label": v} for k, v in svc.REASON_CODES.items()],
    }


# ─── drawings & jobs ────────────────────────────────────────────────────────


@router.post("/projects/{project_id}/drawings", status_code=201)
async def upload_drawings(project_id: int, files: list[UploadFile] = File(...),
                          floor_level: str | None = Form(None), db: Session = Depends(get_db),
                          user: AuthUser = Depends(_user)):
    """Upload DWG files; each comes back with its job id. A file already uploaded is reused."""
    return await drawings.upload(db, project_id, files, (floor_level or "").strip().upper() or None, user)


class RegisterBody(BaseModel):
    revision_ids: list[int]
    floor_level: str | None = None


@router.get("/projects/{project_id}/register-drawings")
def register_drawings(project_id: int, db: Session = Depends(get_db)):
    """DWG files in the project's Drawing Register that can be read for the BBS."""
    return drawings.register_drawings(db, project_id)


@router.post("/projects/{project_id}/drawings/from-register", status_code=201)
def drawings_from_register(project_id: int, body: RegisterBody, db: Session = Depends(get_db),
                           user: AuthUser = Depends(_user)):
    return drawings.from_register(db, project_id, body.revision_ids,
                                  (body.floor_level or "").strip().upper() or None, user)


@router.get("/projects/{project_id}/drawings")
def list_drawings(project_id: int, db: Session = Depends(get_db)):
    return drawings.list_drawings(db, project_id)


@router.post("/drawings/{drawing_id}/retry")
def retry_drawing(drawing_id: int, db: Session = Depends(get_db)):
    return drawings.retry(db, drawing_id)


@router.post("/drawings/{drawing_id}/apply-notes")
def apply_notes(drawing_id: int, db: Session = Depends(get_db), user: AuthUser = Depends(require_admin)):
    """Apply the covers / grades / lap table the drawing's general notes give to the project settings."""
    return drawings.apply_notes(db, drawing_id, user)


@router.get("/projects/{project_id}/claude-usage")
def claude_usage(project_id: int, db: Session = Depends(get_db), _: AuthUser = Depends(require_admin)):
    from app.services.bbs import llm
    svc.project(db, project_id)
    return {**llm.usage_summary(db, project_id=project_id), "model": llm.model(),
            "month_spent_usd": round(llm.spent_this_month(db), 2), "monthly_budget_usd": llm.monthly_budget()}


@router.get("/jobs/{job_id}")
def get_job(job_id: int, db: Session = Depends(get_db)):
    return drawings.get_task(db, job_id)


@router.get("/drawings/{drawing_id}/sheets")
def list_sheets(drawing_id: int, db: Session = Depends(get_db)):
    return drawings.list_sheets(db, drawing_id)


@router.patch("/sheets/{sheet_id}")
def correct_sheet(sheet_id: int, body: SheetBody, db: Session = Depends(get_db), user: AuthUser = Depends(_user)):
    return drawings.correct_sheet(db, sheet_id, body.sheet_type, body.reason_code, body.note, user)


# ─── settings & consultants ─────────────────────────────────────────────────


@router.get("/projects/{project_id}/settings")
def get_settings(project_id: int, db: Session = Depends(get_db)):
    return svc.settings_dict(db, project_id)


@router.put("/projects/{project_id}/settings")
def put_settings(project_id: int, body: SettingsBody, db: Session = Depends(get_db),
                 user: AuthUser = Depends(require_admin)):
    return svc.save_settings(db, project_id, body.settings, body.consultant_id, user)


@router.get("/consultants")
def list_consultants(db: Session = Depends(get_db)):
    return svc.list_consultants(db)


@router.post("/consultants", status_code=201)
def create_consultant(body: ConsultantBody, db: Session = Depends(get_db),
                      user: AuthUser = Depends(require_admin)):
    return svc.create_consultant(db, body.name, body.notes, user)


@router.get("/consultants/{consultant_id}/profile")
def get_profile(consultant_id: int, db: Session = Depends(get_db), _: AuthUser = Depends(require_admin)):
    return svc.get_profile(db, consultant_id)


@router.put("/consultants/{consultant_id}/profile")
def put_profile(consultant_id: int, body: ProfileBody, db: Session = Depends(get_db),
                user: AuthUser = Depends(require_admin)):
    return svc.save_profile(db, consultant_id, body.model_dump(), user)


# ─── members ────────────────────────────────────────────────────────────────


@router.get("/projects/{project_id}/members")
def list_members(project_id: int, member_type: str | None = Query(None), db: Session = Depends(get_db)):
    return svc.list_members(db, project_id, member_type)


@router.post("/projects/{project_id}/members", status_code=201)
def create_member(project_id: int, spec: MemberSpec, db: Session = Depends(get_db),
                  user: AuthUser = Depends(_user)):
    return svc.create_member(db, project_id, spec, user)


@router.get("/projects/{project_id}/availability")
def availability(project_id: int, db: Session = Depends(get_db)):
    return svc.availability(db, project_id)


@router.get("/members/{member_id}")
def get_member(member_id: int, db: Session = Depends(get_db)):
    return svc.member_dict(db, svc.get_member(db, member_id), full=True)


@router.put("/members/{member_id}")
def update_member(member_id: int, spec: MemberSpec, db: Session = Depends(get_db),
                  user: AuthUser = Depends(_user)):
    return svc.update_member(db, member_id, spec, user)


@router.delete("/members/{member_id}", status_code=204)
def delete_member(member_id: int, db: Session = Depends(get_db)):
    svc.delete_member(db, member_id)


@router.patch("/member-facts/{fact_id}")
def correct_fact(fact_id: int, body: FactBody, db: Session = Depends(get_db), user: AuthUser = Depends(_user)):
    return svc.correct_fact(db, fact_id, body.value, body.reason_code, body.note, user)


@router.post("/members/{member_id}/resolve-conflict")
def resolve_conflict(member_id: int, body: ConflictBody, db: Session = Depends(get_db),
                     user: AuthUser = Depends(_user)):
    return svc.resolve_conflict(db, member_id, body.fact_id, body.value, body.reason_code, body.note, user)


# ─── runs ───────────────────────────────────────────────────────────────────


@router.get("/projects/{project_id}/runs")
def list_runs(project_id: int, db: Session = Depends(get_db)):
    return svc.list_runs(db, project_id)


@router.post("/projects/{project_id}/runs", status_code=201)
def create_run(project_id: int, body: RunBody, db: Session = Depends(get_db), user: AuthUser = Depends(_user)):
    return svc.create_run(db, project_id, body.member_ids, body.title, user)


@router.get("/runs/{run_id}")
def get_run(run_id: int, db: Session = Depends(get_db)):
    return svc.run_dict(db, svc.get_run(db, run_id))


@router.delete("/runs/{run_id}", status_code=204)
def delete_run(run_id: int, db: Session = Depends(get_db)):
    svc.delete_run(db, run_id)


@router.patch("/bars/{bar_id}")
def override_bar(bar_id: int, body: BarBody, db: Session = Depends(get_db), user: AuthUser = Depends(_user)):
    return svc.override_bar(db, bar_id, body.changes, body.reason_code, body.note, user)


@router.post("/bars/{bar_id}/resolve-flag")
def resolve_flag(bar_id: int, body: FlagBody, db: Session = Depends(get_db), user: AuthUser = Depends(_user)):
    return svc.resolve_flag(db, bar_id, body.code, body.reason_code, body.note, user)


@router.post("/runs/{run_id}/approve")
def approve(run_id: int, db: Session = Depends(get_db), user: AuthUser = Depends(require_module(MODULE_BBS_APPROVE))):
    return svc.approve_run(db, run_id, user)


@router.post("/runs/{run_id}/revise", status_code=201)
def revise(run_id: int, db: Session = Depends(get_db), user: AuthUser = Depends(_user)):
    return svc.revise_run(db, run_id, user)


def _xlsx(db: Session, run, waiting: list[dict] | None = None, specs: list[dict] | None = None) -> Response:
    p = project_service.project_to_dict(svc.project(db, run.project_id))
    consultant = (svc.settings_dict(db, run.project_id).get("consultant") or {}).get("name")
    data, filename = xlsx.build(project=p, run=svc.run_dict(db, run), consultant=consultant,
                                drawings=svc.run_drawings(db, run), waiting=waiting, specs=specs)
    return Response(content=data,
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@router.get("/runs/{run_id}/export")
def export(run_id: int, format: Literal["xlsx"] = Query("xlsx"), db: Session = Depends(get_db)):
    """An approved BBS is the issued record; a draft exports too, marked DRAFT with rows to check."""
    run = svc.get_run(db, run_id)
    specs = None
    if run.source_drawing_id:   # a drawing's BBS lists the specs it was calculated with
        from app.db.models import BbsDrawing
        from app.services.bbs.specs import drawing_specs
        d = db.get(BbsDrawing, run.source_drawing_id)
        if d is not None:
            _, specs = drawing_specs(db, d, {m.get("member_type") for m in run.member_specs_json or []})
    return _xlsx(db, run, None, specs)


@router.get("/projects/{project_id}/overview")
def overview(project_id: int, db: Session = Depends(get_db)):
    """The simple screen: totals of the project's BBS and what needs attention before it's issued."""
    return attention.overview(db, project_id)


@router.post("/members/{member_id}/confirm")
def confirm(member_id: int, body: dict, db: Session = Depends(get_db), user: AuthUser = Depends(_user)):
    return attention.confirm(db, member_id, body, user)


@router.post("/members/{member_id}/choose")
def choose(member_id: int, body: dict, db: Session = Depends(get_db), user: AuthUser = Depends(_user)):
    return attention.choose(db, member_id, body, user)


@router.post("/projects/{project_id}/issue")
def issue(project_id: int, db: Session = Depends(get_db),
          user: AuthUser = Depends(require_module(MODULE_BBS_APPROVE))):
    """Approve and issue the project's BBS (every complete member, all drawings)."""
    return attention.issue(db, project_id, user)


@router.get("/drawings/{drawing_id}/result")
def drawing_result(drawing_id: int, db: Session = Depends(get_db)):
    """One drawing's BBS: specs read from it, totals, members, assumptions made and details missing."""
    return attention.drawing_result(db, drawing_id)


@router.post("/drawings/{drawing_id}/bbs-xlsx")
def drawing_bbs_xlsx(drawing_id: int, db: Session = Depends(get_db), user: AuthUser = Depends(_user)):
    """The drawing's BBS as an Excel file (draft until issued), with its specs, assumptions and
    the members still missing details."""
    run, waiting, specs = attention.drawing_bbs(db, drawing_id, user)
    if run is None:
        raise HTTPException(409, "No member on this drawing has everything the BBS needs yet"
                                 + (f" ({len(waiting)} found — see what is missing)." if waiting else "."))
    return _xlsx(db, run, waiting, specs)


@router.post("/drawings/{drawing_id}/issue")
def issue_drawing(drawing_id: int, db: Session = Depends(get_db),
                  user: AuthUser = Depends(require_module(MODULE_BBS_APPROVE))):
    return attention.issue_drawing(db, drawing_id, user)


@router.post("/projects/{project_id}/bbs-xlsx")
def project_bbs(project_id: int, db: Session = Depends(get_db), user: AuthUser = Depends(_user)):
    """Drawings in, BBS out: one draft workbook of every complete member from all the project's
    drawings, with the rows to check and the members still waiting for information."""
    run, waiting = svc.project_draft(db, project_id, user)
    if run is None:
        raise HTTPException(409, "No member has everything the BBS needs yet"
                                 + (f" ({len(waiting)} found, waiting for information — see the Members tab)."
                                    if waiting else ". Upload the project's structural drawings first."))
    return _xlsx(db, run, waiting)
