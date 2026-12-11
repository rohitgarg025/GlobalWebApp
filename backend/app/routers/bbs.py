"""Bar Bending Schedule API — what the app uses, nothing more.

Drawings go in (upload or Drawing Register); each is read by Claude and comes back with its BBS,
the specs read from it, the assumptions made and the details missing. The project's drawings
together give one combined BBS. People answer assumptions (confirm / change / choose) and
correct a member's facts; approvers issue a BBS. Every route needs the `bbs` module; issuing
needs `bbs_approve`.
"""
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.db.models import AuthUser, BbsDrawing, BbsMember, BbsMemberFact, BbsRun
from app.services import project_service
from app.services.auth_deps import require_module
from app.services.project_access import project_guard, via
from app.services.bbs import attention, drawings, xlsx
from app.services.bbs import service as svc
from app.services.bbs.calc import SHAPES
from app.services.bbs.calc.members import GEOMETRY, ROLE_LABEL, ROLES
from app.services.modules import MODULE_BBS, MODULE_BBS_APPROVE

router = APIRouter(prefix="/api/bbs", tags=["bbs"], dependencies=[
    Depends(require_module(MODULE_BBS)),
    # the project behind each route; the bbs-xlsx POSTs may write a draft run, so they need editor
    Depends(project_guard(resolvers={
        "drawing_id": via(BbsDrawing),
        "run_id": via(BbsRun),
        "member_id": via(BbsMember),
        "fact_id": via(BbsMemberFact, parent=("member_id", BbsMember)),
    })),
])
_user = require_module(MODULE_BBS)
_approver = require_module(MODULE_BBS_APPROVE)
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class Reason(BaseModel):
    reason_code: str
    note: str | None = None


class FactBody(Reason):
    value: dict


class ConflictBody(Reason):
    fact_id: int | None = None
    value: dict | None = None


class RegisterBody(BaseModel):
    revision_ids: list[int]
    floor_level: str | None = None
    method: str | None = None


@router.get("/catalog")
def catalog():
    """Member types with their geometry fields and bar groups, shapes, and correction reasons."""
    return {
        "member_types": [
            {"type": t, "geometry_required": list(GEOMETRY[t][0]), "geometry_optional": list(GEOMETRY[t][1]),
             "roles": [{"role": r, "label": ROLE_LABEL[r]} for r in ROLES[t]]}
            for t in ROLES
        ],
        "shapes": [{"key": s.key, "name": s.name, "params": list(s.params), "optional": list(s.optional),
                    "sketch_svg": s.svg({k: k for k in s.params})} for s in SHAPES.values()],
        "reason_codes": [{"code": k, "label": v} for k, v in svc.REASON_CODES.items()],
    }


# ─── drawings in ────────────────────────────────────────────────────────────


@router.post("/projects/{project_id}/drawings", status_code=201)
async def upload_drawings(project_id: int, files: list[UploadFile] = File(...),
                          floor_level: str | None = Form(None), method: str | None = Form(None),
                          db: Session = Depends(get_db), user: AuthUser = Depends(_user)):
    """Upload DWG / DXF files; each is read in the background. A file already uploaded is reused.
    `method`: "cluster" (by drawing detail) or "standard"; the server default otherwise."""
    return await drawings.upload(db, project_id, files, (floor_level or "").strip().upper() or None, user, method)


@router.get("/projects/{project_id}/register-drawings")
def register_drawings(project_id: int, db: Session = Depends(get_db)):
    """DWG files in the project's Drawing Register that can be read."""
    return drawings.register_drawings(db, project_id)


@router.post("/projects/{project_id}/drawings/from-register", status_code=201)
def drawings_from_register(project_id: int, body: RegisterBody, db: Session = Depends(get_db),
                           user: AuthUser = Depends(_user)):
    return drawings.from_register(db, project_id, body.revision_ids,
                                  (body.floor_level or "").strip().upper() or None, user, body.method)


@router.get("/projects/{project_id}/drawings")
def list_drawings(project_id: int, db: Session = Depends(get_db)):
    return drawings.list_drawings(db, project_id)


@router.post("/drawings/{drawing_id}/retry")
def retry_drawing(drawing_id: int, db: Session = Depends(get_db)):
    """Read a drawing again (a failed one, or a done one after a fix)."""
    return drawings.retry(db, drawing_id)


# ─── BBS out: one drawing, or all the project's drawings together ──────────


def _xlsx(db: Session, run, waiting: list[dict] | None = None, specs: list[dict] | None = None) -> Response:
    p = project_service.project_to_dict(svc.project(db, run.project_id))
    data, filename = xlsx.build(project=p, run=svc.run_dict(db, run), drawings=svc.run_drawings(db, run),
                                waiting=waiting, specs=specs)
    return Response(content=data, media_type=XLSX,
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


def _nothing_yet(waiting: list[dict]) -> HTTPException:
    return HTTPException(409, "No member has everything the BBS needs yet"
                         + (f" ({len(waiting)} found — see what is missing)." if waiting else "."))


@router.get("/drawings/{drawing_id}/result")
def drawing_result(drawing_id: int, db: Session = Depends(get_db)):
    """A drawing's BBS: specs, totals, members, assumptions made and details missing."""
    return attention.drawing_result(db, drawing_id)


@router.post("/drawings/{drawing_id}/bbs-xlsx")
def drawing_bbs_xlsx(drawing_id: int, db: Session = Depends(get_db), user: AuthUser = Depends(_user)):
    run, waiting, specs = attention.drawing_bbs(db, drawing_id, user)
    if run is None:
        raise _nothing_yet(waiting)
    return _xlsx(db, run, waiting, specs)


@router.post("/drawings/{drawing_id}/issue")
def issue_drawing(drawing_id: int, db: Session = Depends(get_db), user: AuthUser = Depends(_approver)):
    return attention.issue_drawing(db, drawing_id, user)


@router.get("/projects/{project_id}/result")
def project_result(project_id: int, db: Session = Depends(get_db)):
    """All the project's drawings together: one BBS (each member with the specs of its drawing)."""
    return attention.project_result(db, project_id)


@router.post("/projects/{project_id}/bbs-xlsx")
def project_bbs_xlsx(project_id: int, db: Session = Depends(get_db), user: AuthUser = Depends(_user)):
    run, waiting, specs = attention.project_bbs(db, project_id, user)
    if run is None:
        raise _nothing_yet(waiting)
    return _xlsx(db, run, waiting, specs)


@router.post("/projects/{project_id}/issue")
def issue_project(project_id: int, db: Session = Depends(get_db), user: AuthUser = Depends(_approver)):
    return attention.issue_project(db, project_id, user)


@router.get("/runs/{run_id}/export")
def export(run_id: int, format: Literal["xlsx"] = Query("xlsx"), db: Session = Depends(get_db)):
    """An issued (or draft) BBS as Excel, with the specs it was calculated with."""
    run = svc.get_run(db, run_id)
    return _xlsx(db, run, None, attention.run_specs(db, run))


# ─── answers and corrections ────────────────────────────────────────────────


@router.post("/members/{member_id}/confirm")
def confirm(member_id: int, body: dict, db: Session = Depends(get_db), user: AuthUser = Depends(_user)):
    """An assumption is right, or here is the right value."""
    return attention.confirm(db, member_id, body, user)


@router.post("/members/{member_id}/choose")
def choose(member_id: int, body: dict, db: Session = Depends(get_db), user: AuthUser = Depends(_user)):
    """Two drawings disagree: this one is right."""
    return attention.choose(db, member_id, body, user)


@router.get("/members/{member_id}")
def get_member(member_id: int, db: Session = Depends(get_db)):
    return svc.member_dict(db, svc.get_member(db, member_id), full=True)


@router.patch("/member-facts/{fact_id}")
def correct_fact(fact_id: int, body: FactBody, db: Session = Depends(get_db), user: AuthUser = Depends(_user)):
    return svc.correct_fact(db, fact_id, body.value, body.reason_code, body.note, user)


@router.post("/members/{member_id}/resolve-conflict")
def resolve_conflict(member_id: int, body: ConflictBody, db: Session = Depends(get_db),
                     user: AuthUser = Depends(_user)):
    return svc.resolve_conflict(db, member_id, body.fact_id, body.value, body.reason_code, body.note, user)
