"""BBS jobs: DXF files in, BBS Excel out. Rows in `bbs_jobs`, work in a small thread pool
inside the API process (the same approach as the rest of the app). Each job keeps its files in
<BBS_DIR>/jobs/<job_id>/: input/*.dxf, BBS.xlsx, result.json and llm/ (every Claude call, for audit).

Work interrupted by a restart is marked failed on start-up so the user can run it again."""
from __future__ import annotations

import io
import logging
import os
import shutil
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from app.db import database
from app.db.models import BbsJob

from . import pipeline
from .config import settings

log = logging.getLogger(__name__)

_pool = ThreadPoolExecutor(max_workers=max(1, settings.job_workers), thread_name_prefix="bbs")
EAGER = os.getenv("BBS_TASKS_EAGER") == "1"   # tests: run inline


def job_dir(job_id: str) -> Path:
    return Path(settings.data_dir) / "jobs" / job_id


def input_dir(job_id: str) -> Path:
    return job_dir(job_id) / "input"


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def input_files(job_id: str, progress=None) -> list[str]:
    """DXF paths of the job's uploads, in upload order. DWG uploads are converted first (IN1, with the
    dwgread fallback of IN2); a file that cannot be converted stops the job with 'export as DXF'."""
    from .dxf.convert import ensure_dxf
    d = input_dir(job_id)
    if not d.exists():
        return []
    files = sorted(p for p in d.iterdir() if p.suffix.lower() in (".dxf", ".dwg"))
    conv_dir = job_dir(job_id) / "converted"
    out = []
    for p in files:
        if p.suffix.lower() == ".dwg":
            conv_dir.mkdir(parents=True, exist_ok=True)
            if progress:
                progress(f"converting {p.name[3:]} from DWG", 0.01)
            out.append(ensure_dxf(p, conv_dir))
        else:
            out.append(str(p))
    return out


def job_dict(j: BbsJob) -> dict:
    done = j.status == "done"
    base = f"/api/bbs/jobs/{j.id}"
    return {
        "id": j.id, "project_id": j.project_id, "status": j.status, "progress": j.progress or 0.0,
        "message": j.message, "error": j.error, "files": j.files or [], "options": j.options or {},
        "result": j.result, "created_by": j.created_by,
        "created_at": j.created_at.isoformat() if j.created_at else None,
        "updated_at": j.updated_at.isoformat() if j.updated_at else None,
        "downloads": {"xlsx": f"{base}/bbs.xlsx", "audit": f"{base}/audit.zip"} if done else None,
    }


def _update(job_id: str, **kw) -> None:
    db = database.SessionLocal()
    try:
        j = db.get(BbsJob, job_id)
        if j:
            for k, v in kw.items():
                setattr(j, k, v)
            j.updated_at = datetime.utcnow()
            db.commit()
    finally:
        db.close()


def submit(job_id: str) -> None:
    if EAGER:
        _run(job_id)
    else:
        _pool.submit(_run, job_id)


def _run(job_id: str) -> None:
    db = database.SessionLocal()
    try:
        j = db.get(BbsJob, job_id)
        if j is None:
            return
        options = pipeline.JobOptions(**(j.options or {}))
        j.status, j.message = "running", "starting"
        db.commit()
    finally:
        db.close()
    try:
        prog = lambda msg, frac: _update(job_id, message=msg, progress=round(frac, 3))  # noqa: E731
        res = pipeline.run(input_files(job_id, prog), options, job_dir(job_id), prog)
        _update(job_id, status="done", progress=1.0, message="done", result=pipeline.summarise(res, options))
    except Exception as exc:  # report, never kill the worker
        log.exception("bbs job %s failed", job_id)
        _update(job_id, status="failed", error=str(exc) or type(exc).__name__)


def recover_interrupted() -> None:
    """On start-up: work that was running when the server stopped won't finish by itself."""
    db = database.SessionLocal()
    try:
        for j in db.query(BbsJob).filter(BbsJob.status.in_(("queued", "running"))).all():
            j.status, j.error = "failed", "Interrupted by a server restart. Please run it again."
        db.commit()
    finally:
        db.close()


def audit_zip(job_id: str) -> bytes:
    d = job_dir(job_id)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for p in d.rglob("*"):
            if p.is_file() and p.parent != input_dir(job_id):
                z.write(p, p.relative_to(d))
    return buf.getvalue()


def delete_files(job_id: str) -> None:
    shutil.rmtree(job_dir(job_id), ignore_errors=True)
