"""Background work for the BBS module, tracked in bbs_tasks so the app can show progress.

Runs in a small thread pool inside the API process — the same approach as the rest of the
app, and no new infrastructure. Conversion is limited to one at a time
(BBS_CONVERT_CONCURRENCY). Work interrupted by a restart is marked failed on start-up so
the user can retry it.

Moving to Celery later only means replacing `submit`: tasks already take ids, not objects,
and write their own status.
"""
from __future__ import annotations

import logging
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Callable

from sqlalchemy.orm import Session

from app.db import database
from app.db.models import BbsTask

log = logging.getLogger(__name__)

_pool = ThreadPoolExecutor(max_workers=int(os.getenv("BBS_WORKERS", "2")), thread_name_prefix="bbs")
convert_slot = threading.Semaphore(int(os.getenv("BBS_CONVERT_CONCURRENCY", "1")))
EAGER = os.getenv("BBS_TASKS_EAGER") == "1"   # tests: run inline


def session() -> Session:
    return database.SessionLocal()


def create(db: Session, project_id: int, task_type: str, drawing_id: int | None = None,
           run_id: int | None = None) -> BbsTask:
    t = BbsTask(project_id=project_id, task_type=task_type, drawing_id=drawing_id, run_id=run_id,
                status="queued", stage="queued", progress_pct=0)
    db.add(t)
    db.commit()
    return t


def submit(task_id: int, fn: Callable[[int], None]) -> None:
    if EAGER:
        _run(task_id, fn)
    else:
        _pool.submit(_run, task_id, fn)


def _run(task_id: int, fn: Callable[[int], None]) -> None:
    db = session()
    try:
        t = db.get(BbsTask, task_id)
        if t is None:
            return
        t.status, t.started_at = "running", datetime.utcnow()
        db.commit()
    finally:
        db.close()
    try:
        fn(task_id)
    except Exception as e:  # the task records its own user-facing error first where it can
        log.exception("bbs task %s failed", task_id)
        fail(task_id, getattr(e, "user_message", None) or "Something went wrong. Please retry.")
        return
    db = session()
    try:
        t = db.get(BbsTask, task_id)
        if t and t.status == "running":
            t.status, t.stage, t.progress_pct, t.finished_at = "done", "done", 100, datetime.utcnow()
            db.commit()
    finally:
        db.close()


def progress(task_id: int, stage: str, pct: int) -> None:
    db = session()
    try:
        t = db.get(BbsTask, task_id)
        if t:
            t.stage, t.progress_pct = stage, pct
            db.commit()
    finally:
        db.close()


def fail(task_id: int, message: str) -> None:
    db = session()
    try:
        t = db.get(BbsTask, task_id)
        if t:
            t.status, t.error, t.finished_at = "failed", message, datetime.utcnow()
            db.commit()
    finally:
        db.close()


def task_dict(t: BbsTask) -> dict:
    return {"id": t.id, "project_id": t.project_id, "task_type": t.task_type, "drawing_id": t.drawing_id,
            "run_id": t.run_id, "status": t.status, "stage": t.stage, "progress_pct": t.progress_pct,
            "error": t.error, "created_at": t.created_at.isoformat() if t.created_at else None,
            "finished_at": t.finished_at.isoformat() if t.finished_at else None}


def recover_interrupted() -> None:
    """On start-up: work that was running when the server stopped won't finish by itself."""
    from app.db.models import BbsDrawing

    db = session()
    try:
        stale = db.query(BbsTask).filter(BbsTask.status.in_(("queued", "running"))).all()
        for t in stale:
            t.status, t.error = "failed", "Interrupted by a server restart — retry."
            t.finished_at = datetime.utcnow()
            if t.drawing_id:
                d = db.get(BbsDrawing, t.drawing_id)
                if d and d.status not in ("done", "failed"):
                    d.status, d.error = "failed", t.error
        db.commit()
    finally:
        db.close()
