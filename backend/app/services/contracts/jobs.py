"""Contract extraction jobs: one uploaded document read by Claude or by the private AI, giving an Excel file.
Rows in `contract_jobs`, work in a small thread pool inside the API process (as BBS does). Each job keeps its
files in <CONTRACTS_DIR>/jobs/<job_id>/: input/<file>, result.json and fields.xlsx.

Work interrupted by a restart is marked failed on start-up so the user can run it again."""
from __future__ import annotations

import json
import logging
import os
import shutil
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from app.db import database
from app.db.models import ContractJob

from . import claude_engine, rag_engine
from .config import settings
from .excel import fields_xlsx, status_of

log = logging.getLogger(__name__)

ENGINES = ("claude", "rag")
ENGINE_NAMES = {"claude": "Claude", "rag": "Private AI"}
CATEGORIES = ("tender", "potential_project")
EXCEL = "fields.xlsx"

_pool = ThreadPoolExecutor(max_workers=max(1, settings.job_workers), thread_name_prefix="contracts")
EAGER = os.getenv("CONTRACTS_TASKS_EAGER") == "1"   # tests: run inline

# Replaced in tests.
claude_client = None
run_engine = {
    "claude": lambda path, progress: claude_engine.extract(path, client=claude_client, progress=progress),
    "rag": lambda path, progress: rag_engine.extract(path, progress=progress),
}


def claude_available() -> bool:
    return bool(os.getenv("ANTHROPIC_API_KEY")) or claude_client is not None


def engines_status() -> dict:
    return {
        "claude": {"available": claude_available(), "model": settings.model,
                   "where": "Sent to Anthropic's Claude API (not used for training; deleted after the run)."},
        "rag": {"available": rag_engine.available(),
                "where": "Stays on our own server. Nothing is sent outside the company."},
    }


def job_dir(job_id: str) -> Path:
    return Path(settings.data_dir) / "jobs" / job_id


def input_dir(job_id: str) -> Path:
    return job_dir(job_id) / "input"


def input_file(job_id: str) -> Path | None:
    d = input_dir(job_id)
    files = sorted(d.iterdir()) if d.exists() else []
    return files[0] if files else None


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def excel_name(file_name: str) -> str:
    stem = "".join(c for c in Path(file_name).stem if c.isalnum() or c in " -_.").strip()[:80] or "Contract"
    return f"{stem} - extracted fields.xlsx"


def summary(result: dict | None) -> dict | None:
    """Counts shown on the run card; the details are in the Excel file."""
    if not result:
        return None
    checks = [status_of(f) for f in result.get("fields") or []]
    return {"fields": len(checks), "verified": checks.count("Verified"), "check": checks.count("Please check"),
            "not_found": checks.count("Not found"), "pages": result.get("pages"), "model": result.get("model"),
            "seconds": (result.get("timings") or {}).get("total_s")}


def job_dict(j: ContractJob) -> dict:
    done = j.status == "done"
    return {
        "id": j.id, "engine": j.engine, "file_name": j.file_name, "status": j.status,
        "progress": j.progress or 0.0, "message": j.message, "error": j.error, "category": j.category,
        "summary": summary(j.result) if done else None,
        "excel": f"/api/contracts/jobs/{j.id}/excel" if done else None,
        "excel_name": excel_name(j.file_name), "created_by": j.created_by,
        "created_at": j.created_at.isoformat() if j.created_at else None,
        "updated_at": j.updated_at.isoformat() if j.updated_at else None,
    }


def _update(job_id: str, **kw) -> None:
    db = database.SessionLocal()
    try:
        j = db.get(ContractJob, job_id)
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
        j = db.get(ContractJob, job_id)
        if j is None:
            return
        engine, file_name = j.engine, j.file_name
        j.status, j.message = "running", "starting"
        db.commit()
    finally:
        db.close()
    try:
        out = run_engine[engine](input_file(job_id),
                                 lambda msg, frac: _update(job_id, message=msg, progress=round(frac, 3)))
        note = f"Claude ({out.get('model')}) via the Anthropic API" if engine == "claude" else rag_engine.MODEL_NOTE
        fields_xlsx(job_dir(job_id) / EXCEL, file_name, note, out["fields"], out.get("timings"), out.get("pages"))
        (job_dir(job_id) / "result.json").write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
        _update(job_id, status="done", progress=1.0, message="done",
                result={k: out.get(k) for k in ("model", "pages", "fields", "timings")})
    except Exception as exc:  # report, never kill the worker
        log.exception("contract job %s (%s) failed", job_id, engine)
        _update(job_id, status="failed", error=str(exc)[:400] or type(exc).__name__)


def recover_interrupted() -> None:
    """On start-up: work that was running when the server stopped won't finish by itself."""
    db = database.SessionLocal()
    try:
        for j in db.query(ContractJob).filter(ContractJob.status.in_(("queued", "running"))).all():
            j.status, j.error = "failed", "Interrupted by a server restart. Please run it again."
        db.commit()
    finally:
        db.close()


def delete_files(job_id: str) -> None:
    shutil.rmtree(job_dir(job_id), ignore_errors=True)
