"""Bar Bending Schedule API: upload DXF drawings for a project, get the BBS as Excel.

  1. POST /api/bbs/projects/{project_id}/jobs   files[] (.dxf / .dwg) + options (JSON form field) -> job
  2. GET  /api/bbs/jobs/{job_id}                 status / progress / totals
  3. GET  /api/bbs/jobs/{job_id}/bbs.xlsx        the workbook (with its "Review Items" sheet)
     GET  /api/bbs/jobs/{job_id}/audit.zip       every Claude call of the run, for tracing a figure

The reading and calculation is `app.services.bbs.pipeline`. Every route needs the `bbs` module.
"""
import json
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.db.models import AuthUser, BbsJob
from app.services import project_service
from app.services.auth_deps import require_module
from app.services.bbs import jobs, pipeline
from app.services.bbs.config import settings
from app.services.bbs.conventions import PRESETS, get_conventions
from app.services.modules import MODULE_BBS

router = APIRouter(prefix="/api/bbs", tags=["bbs"], dependencies=[Depends(require_module(MODULE_BBS))])
_user = require_module(MODULE_BBS)
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

PRESET_LABELS = {"gbpl_site": "Site practice (GBPL)", "is_code_default": "IS code defaults"}


@router.get("/conventions")
def conventions():
    """Convention presets for cut lengths, laps, ties and chairs."""
    return [{"name": k, "label": PRESET_LABELS.get(k, k), "values": v.model_dump()} for k, v in PRESETS.items()]


def _job(db: Session, job_id: str) -> BbsJob:
    j = db.get(BbsJob, job_id)
    if not j:
        raise HTTPException(404, "BBS job not found")
    return j


def _parse_options(raw: str, project_name: str) -> pipeline.JobOptions:
    try:
        opt = pipeline.JobOptions(**json.loads(raw or "{}"))
    except Exception as exc:
        raise HTTPException(422, f"options: {exc}")
    try:
        get_conventions(opt.conventions_preset, opt.conventions)
    except Exception as exc:
        raise HTTPException(422, f"conventions: {exc}")
    if not opt.project:
        opt.project = project_name.upper()
    return opt


async def _save(job_id: str, files: list[UploadFile]) -> list[str]:
    if not files:
        raise HTTPException(400, "No files")
    d = jobs.input_dir(job_id)
    d.mkdir(parents=True, exist_ok=True)
    limit = settings.max_upload_mb * 1024 * 1024
    names = []
    for k, f in enumerate(files, 1):
        name = Path(f.filename or "").name
        if not name.lower().endswith((".dxf", ".dwg")):
            raise HTTPException(400, f"{name or 'file'}: only .dxf or .dwg drawings")
        dest = d / f"{k:02d}_{name}"
        size = 0
        with open(dest, "wb") as out:
            while chunk := await f.read(1 << 20):
                size += len(chunk)
                if size > limit:
                    raise HTTPException(413, f"{name} is larger than {settings.max_upload_mb} MB")
                out.write(chunk)
        names.append(name)
    return names


@router.post("/projects/{project_id}/jobs", status_code=201)
async def start_job(project_id: int, files: list[UploadFile] = File(...), options: str = Form("{}"),
                    db: Session = Depends(get_db), user: AuthUser = Depends(_user)):
    """Upload one or more DXF or DWG files (DWG is converted on the server) (e.g. the beam/slab drawing and the column schedule) and start
    the BBS. `options` is a JSON object of `pipeline.JobOptions` (title_filter, column_band,
    elements, conventions_preset, conventions, beam_counts, …)."""
    proj = project_service.require_active_project(db, project_id)
    opt = _parse_options(options, proj.name)
    jid = jobs.new_id()
    try:
        names = await _save(jid, files)
    except BaseException:
        jobs.delete_files(jid)
        raise
    j = BbsJob(id=jid, project_id=project_id, status="queued", progress=0.0, message="queued",
               files=names, options=opt.model_dump(), created_by=user.email)
    db.add(j)
    db.commit()
    jobs.submit(jid)
    db.refresh(j)
    return jobs.job_dict(j)


@router.get("/projects/{project_id}/jobs")
def list_jobs(project_id: int, db: Session = Depends(get_db)):
    project_service.get_project(db, project_id)
    rows = (db.query(BbsJob).filter_by(project_id=project_id)
            .order_by(BbsJob.created_at.desc()).limit(50).all())
    return [jobs.job_dict(j) for j in rows]


@router.get("/jobs/{job_id}")
def get_job(job_id: str, db: Session = Depends(get_db)):
    return jobs.job_dict(_job(db, job_id))


def _done_file(db: Session, job_id: str, name: str) -> tuple[BbsJob, Path]:
    j = _job(db, job_id)
    if j.status != "done":
        raise HTTPException(409, "The BBS is not ready yet")
    p = jobs.job_dir(job_id) / name
    if not p.exists():
        raise HTTPException(404, f"{name} not found")
    return j, p


@router.get("/jobs/{job_id}/bbs.xlsx")
def get_xlsx(job_id: str, db: Session = Depends(get_db)):
    j, p = _done_file(db, job_id, "BBS.xlsx")
    proj = (j.options or {}).get("project") or "BBS"
    safe = "".join(c for c in proj if c.isalnum() or c in " -_.").strip() or "BBS"
    return FileResponse(p, media_type=XLSX, headers={"Content-Disposition": f'attachment; filename="BBS - {safe}.xlsx"'})


@router.get("/jobs/{job_id}/audit.zip")
def get_audit(job_id: str, db: Session = Depends(get_db)):
    _done_file(db, job_id, "result.json")
    return Response(jobs.audit_zip(job_id), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="bbs-audit-{job_id}.zip"'})


@router.delete("/jobs/{job_id}", status_code=204)
def delete_job(job_id: str, db: Session = Depends(get_db)):
    j = _job(db, job_id)
    if j.status in ("queued", "running"):
        raise HTTPException(409, "This BBS is still running")
    db.delete(j)
    db.commit()
    jobs.delete_files(job_id)
    return Response(status_code=204)
