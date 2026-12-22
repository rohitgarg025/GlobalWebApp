"""Contract Management API (module id `contract_extractor`): upload a contract, work order or purchase order (any project) and get its key fields,
each with the quote and page it was taken from, as an Excel file.

  GET    /api/contracts/engines          which engines are set up on this server
  POST   /api/contracts/jobs             file (PDF, Word, photo) + engine (claude | rag)
  GET    /api/contracts/jobs?category=   your recent runs (all, tender or potential_project)
  PATCH  /api/contracts/jobs/{job_id}    {"category": "tender" | "potential_project" | null}
  GET    /api/contracts/jobs/{job_id}    status, progress, counts
  GET    /api/contracts/jobs/{job_id}/excel
  DELETE /api/contracts/jobs/{job_id}

Runs are not tied to a project; each user sees their own. The engines are `app.services.contracts`.
Every route needs the `contract_extractor` module.
"""
import tempfile
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.db.models import AuthUser, ContractJob
from app.services.auth_deps import require_module
from app.services.contracts import jobs
from app.services.contracts.config import EXTENSIONS, settings
from app.services.modules import MODULE_CONTRACT_EXTRACTOR

router = APIRouter(prefix="/api/contracts", tags=["contracts"],
                   dependencies=[Depends(require_module(MODULE_CONTRACT_EXTRACTOR))])
_user = require_module(MODULE_CONTRACT_EXTRACTOR)
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@router.get("/engines")
def engines():
    return jobs.engines_status()


def _job(db: Session, job_id: str, user: AuthUser) -> ContractJob:
    j = db.get(ContractJob, job_id)
    if not j or j.created_by != user.email:      # each user sees only their own runs
        raise HTTPException(404, "Run not found")
    return j


async def _save(job_id: str, f: UploadFile) -> str:
    name = Path(f.filename or "").name
    if Path(name).suffix.lower() not in EXTENSIONS:
        raise HTTPException(400, f"{name or 'file'}: use a PDF, Word (.docx) or photo (JPG, PNG, HEIC)")
    limit = settings.max_upload_mb * 1024 * 1024
    size = 0
    with tempfile.TemporaryDirectory(prefix="contract-upload-") as tmp:
        path = Path(tmp) / "upload"
        with open(path, "wb") as out:
            while chunk := await f.read(1 << 20):
                size += len(chunk)
                if size > limit:
                    raise HTTPException(413, f"{name} is larger than {settings.max_upload_mb} MB")
                out.write(chunk)
        if size == 0:
            raise HTTPException(400, f"{name} is empty")
        await run_in_threadpool(jobs.store.put_file, jobs.input_key(job_id, name), path)
    return name


@router.post("/jobs", status_code=201)
async def start_job(file: UploadFile = File(...), engine: str = Form("claude"),
                    db: Session = Depends(get_db), user: AuthUser = Depends(_user)):
    if engine not in jobs.ENGINES:
        raise HTTPException(422, f"engine must be one of {', '.join(jobs.ENGINES)}")
    if not jobs.engines_status()[engine]["available"]:
        raise HTTPException(503, f"{jobs.ENGINE_NAMES[engine]} is not available on this server right now")
    jid = jobs.new_id()
    name = await _save(jid, file)     # stored only once it is complete and accepted
    j = ContractJob(id=jid, engine=engine, file_name=name, status="queued", progress=0.0, message="queued",
                    created_by=user.email)
    db.add(j)
    db.commit()
    jobs.submit(jid)
    db.refresh(j)
    return jobs.job_dict(j)


@router.get("/jobs")
def list_jobs(category: str | None = None, db: Session = Depends(get_db), user: AuthUser = Depends(_user)):
    q = db.query(ContractJob).filter_by(created_by=user.email)
    if category:
        if category not in jobs.CATEGORIES:
            raise HTTPException(422, f"category must be one of {', '.join(jobs.CATEGORIES)}")
        q = q.filter_by(category=category)
    return [jobs.job_dict(j) for j in q.order_by(ContractJob.created_at.desc()).limit(200).all()]


class JobUpdate(BaseModel):
    category: str | None = None     # tender | potential_project | None (clear)


@router.patch("/jobs/{job_id}")
def update_job(job_id: str, body: JobUpdate, db: Session = Depends(get_db), user: AuthUser = Depends(_user)):
    """Mark a run as a tender or a potential project (asked when the run finishes; can be changed later)."""
    if body.category is not None and body.category not in jobs.CATEGORIES:
        raise HTTPException(422, f"category must be one of {', '.join(jobs.CATEGORIES)}")
    j = _job(db, job_id, user)
    j.category = body.category
    db.commit()
    return jobs.job_dict(j)


@router.get("/jobs/{job_id}")
def get_job(job_id: str, db: Session = Depends(get_db), user: AuthUser = Depends(_user)):
    return jobs.job_dict(_job(db, job_id, user))


@router.get("/jobs/{job_id}/excel")
def get_excel(job_id: str, db: Session = Depends(get_db), user: AuthUser = Depends(_user)):
    j = _job(db, job_id, user)
    if j.status != "done":
        raise HTTPException(409, "The Excel file is not ready yet")
    try:
        return jobs.store.response(
            jobs.file_key(job_id, jobs.EXCEL), XLSX,
            headers={"Content-Disposition": f'attachment; filename="{jobs.excel_name(j.file_name)}"'})
    except FileNotFoundError:
        raise HTTPException(404, "Excel file not found")


@router.delete("/jobs/{job_id}", status_code=204)
def delete_job(job_id: str, db: Session = Depends(get_db), user: AuthUser = Depends(_user)):
    j = _job(db, job_id, user)
    if j.status in ("queued", "running"):
        raise HTTPException(409, "This run is still in progress")
    db.delete(j)
    db.commit()
    jobs.delete_files(job_id)
    return Response(status_code=204)
