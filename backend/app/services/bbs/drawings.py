"""BBS drawings: upload DWG/DXF to a project, convert it, have Claude read it (`ai_reader`),
and make the drawing's draft BBS.

Pipeline per drawing (a background task): converting → opening → reading (Claude, part by
part) → linking members → calculating the BBS → done. Every member type is read: footings,
pedestals, raft, pits, walls, columns, beams, slabs, staircases. Members link across drawings
by mark, so a beam's span from the framing plan and its bars from the detail sheet make one
member.

Files live under BBS_DIR (on the server's data volume), at
projects/<project>/drawings/<drawing>/<file>; the database stores paths relative to it.
"""
from __future__ import annotations

import hashlib
import logging
import os
import shutil
from pathlib import Path

from fastapi import HTTPException, UploadFile
from sqlalchemy.orm import Session

from app.db.models import AuthUser, BbsDrawing, BbsMember, BbsMemberFact, BbsSheet, BbsTask
from app.services.bbs import ai_reader, convert, llm, service, tasks

log = logging.getLogger(__name__)

MAX_UPLOAD_MB = int(os.getenv("BBS_MAX_UPLOAD_MB", "50"))


def root() -> Path:
    p = Path(os.getenv("BBS_DIR") or Path(__file__).resolve().parents[3] / "temp" / "bbs")
    p.mkdir(parents=True, exist_ok=True)
    return p


def _dir(d: BbsDrawing) -> Path:
    p = root() / "projects" / str(d.project_id) / "drawings" / str(d.id)
    p.mkdir(parents=True, exist_ok=True)
    return p


def _rel(p: Path) -> str:
    return str(p.relative_to(root()))


def drawing_dict(db: Session, d: BbsDrawing) -> dict:
    task = (db.query(BbsTask).filter_by(drawing_id=d.id).order_by(BbsTask.id.desc()).first())
    sheets = db.query(BbsSheet).filter_by(drawing_id=d.id).count()
    members = (db.query(BbsMemberFact.member_id).filter_by(source_drawing_id=d.id).distinct().count())
    return {"id": d.id, "project_id": d.project_id, "filename": d.filename, "size_bytes": d.size_bytes,
            "sha256": d.sha256, "dwg_version": d.dwg_version, "converter": d.converter,
            "converter_version": d.converter_version, "status": d.status, "error": d.error,
            "warnings": d.warnings_json or [], "sheets": sheets, "members_found": members,
            "drawing_revision_id": d.drawing_revision_id, "read_method": d.read_method,
            "claude": llm.usage_summary(db, drawing_id=d.id),
            "bbs": service.drawing_run_summary(db, d.id),
            "uploaded_by": service._user_names(db, [d.uploaded_by_id]).get(d.uploaded_by_id),
            "created_at": d.created_at.isoformat() if d.created_at else None,
            "task": tasks.task_dict(task) if task else None}


def list_drawings(db: Session, project_id: int) -> list[dict]:
    service.project(db, project_id)
    rows = db.query(BbsDrawing).filter_by(project_id=project_id).order_by(BbsDrawing.id.desc()).all()
    return [drawing_dict(db, d) for d in rows]


def _method(method: str | None) -> str:
    """How the drawing is read: "cluster" (by drawing detail) or "standard"; default from the server."""
    return method if method in ai_reader.METHODS else ai_reader.default_method()


async def upload(db: Session, project_id: int, files: list[UploadFile], floor_level: str | None,
                 user: AuthUser, method: str | None = None) -> list[dict]:
    """Store each file; a file already uploaded to this project (same SHA-256) is reused."""
    service.project(db, project_id, write=True)
    if not files:
        raise HTTPException(422, "Choose at least one drawing.")
    for f in files:
        if not (f.filename or "").lower().endswith((".dwg", ".dxf")):
            raise HTTPException(422, f"'{f.filename}' isn't an AutoCAD drawing. Upload .dwg files.")
    limit = MAX_UPLOAD_MB * 1024 * 1024
    out = []
    for f in files:
        name = os.path.basename(f.filename)
        staging = root() / "incoming"
        staging.mkdir(exist_ok=True)
        tmp = staging / f"{os.getpid()}-{id(f)}-{name}"
        h, size = hashlib.sha256(), 0
        with tmp.open("wb") as fh:
            while chunk := await f.read(1024 * 1024):
                size += len(chunk)
                if size > limit:
                    fh.close()
                    tmp.unlink(missing_ok=True)
                    raise HTTPException(413, f"'{name}' is larger than {MAX_UPLOAD_MB} MB.")
                h.update(chunk)
                fh.write(chunk)
        out.append(_add_file(db, project_id, tmp, name, size, h.hexdigest(), floor_level, user,
                             method=_method(method)))
    return out


def _add_file(db: Session, project_id: int, tmp: Path, name: str, size: int, digest: str,
              floor_level: str | None, user: AuthUser, revision_id: int | None = None,
              method: str = "cluster") -> dict:
    """Keep a received file (or reuse the same file already in the project) and start reading it."""
    same = (db.query(BbsDrawing).filter_by(project_id=project_id, sha256=digest)
            .filter(BbsDrawing.status != "failed").first())
    if same:
        tmp.unlink(missing_ok=True)
        if revision_id and not same.drawing_revision_id:
            same.drawing_revision_id = revision_id
            db.commit()
        return {**drawing_dict(db, same), "reused": True}
    d = BbsDrawing(project_id=project_id, filename=name, sha256=digest, size_bytes=size, status="queued",
                   uploaded_by_id=user.id, drawing_revision_id=revision_id, read_method=method,
                   warnings_json=[{"code": "floor", "floor_level": floor_level}] if floor_level else [])
    db.add(d)
    db.flush()
    dest = _dir(d) / name
    shutil.move(str(tmp), dest)
    d.dwg_path = _rel(dest)
    d.dwg_version = convert.dwg_version(dest) if name.lower().endswith(".dwg") else "DXF"
    db.commit()
    t = tasks.create(db, project_id, "process_drawing", drawing_id=d.id)
    tasks.submit(t.id, process_drawing)
    db.expire_all()   # the task updates these rows from its own session
    return {**drawing_dict(db, d), "reused": False}


def register_drawings(db: Session, project_id: int) -> list[dict]:
    """DWG files in the project's Drawing Register, newest revision first, marked if already read here."""
    from app.db.models import Drawing, DrawingRevision

    service.project(db, project_id)
    taken = {r for (r,) in db.query(BbsDrawing.drawing_revision_id)
             .filter(BbsDrawing.project_id == project_id, BbsDrawing.drawing_revision_id.isnot(None))}
    out = []
    for dwg in (db.query(Drawing).filter(Drawing.project_id == project_id, Drawing.deleted_at.is_(None))
                .order_by(Drawing.number)):
        revs = (db.query(DrawingRevision).filter(DrawingRevision.drawing_id == dwg.id,
                                                 DrawingRevision.deleted_at.is_(None))
                .order_by(DrawingRevision.rev_no.desc()).all())
        if not revs:
            continue
        current = revs[0].id
        for r in revs:
            if r.fmt != "DWG":
                continue
            out.append({"revision_id": r.id, "number": dwg.number, "title": dwg.title,
                        "discipline": dwg.discipline, "rev": f"R{r.rev_no}", "current": r.id == current,
                        "filename": r.filename, "size_bytes": r.size_bytes,
                        "uploaded_at": r.uploaded_at.isoformat() if r.uploaded_at else None,
                        "imported": r.id in taken})
    return out


def from_register(db: Session, project_id: int, revision_ids: list[int], floor_level: str | None,
                  user: AuthUser, method: str | None = None) -> list[dict]:
    """Read DWGs already in the Drawing Register: each is copied, so later register changes don't
    alter a BBS that was built from it."""
    from app.db.models import Drawing, DrawingRevision
    from app.services import drawing_service

    service.project(db, project_id, write=True)
    if not revision_ids:
        raise HTTPException(422, "Choose at least one drawing from the register.")
    staging = root() / "incoming"
    staging.mkdir(exist_ok=True)
    out = []
    for rid in dict.fromkeys(revision_ids):
        rev = db.get(DrawingRevision, rid)
        dwg = db.get(Drawing, rev.drawing_id) if rev else None
        if (rev is None or dwg is None or dwg.project_id != project_id
                or rev.deleted_at is not None or dwg.deleted_at is not None):
            raise HTTPException(404, "That register drawing isn't in this project.")
        if rev.fmt != "DWG":
            raise HTTPException(422, f"{dwg.number} {rev.filename} is a {rev.fmt}; only DWG files can be read.")
        src = drawing_service.revision_path(rev)
        if not src.exists():
            raise HTTPException(404, f"The file for {dwg.number} R{rev.rev_no} is missing from the register.")
        tmp = staging / f"{os.getpid()}-reg{rev.id}-{rev.filename}"
        h = hashlib.sha256()
        with src.open("rb") as fi, tmp.open("wb") as fo:
            while chunk := fi.read(1024 * 1024):
                h.update(chunk)
                fo.write(chunk)
        out.append(_add_file(db, project_id, tmp, rev.filename, tmp.stat().st_size, h.hexdigest(), floor_level,
                             user, revision_id=rev.id, method=_method(method)))
    return out


def retry(db: Session, drawing_id: int) -> dict:
    d = db.get(BbsDrawing, drawing_id)
    if not d:
        raise HTTPException(404, "Drawing not found")
    service.project(db, d.project_id, write=True)
    if d.status not in ("failed", "done"):
        raise HTTPException(409, "This drawing is still being read.")
    d.status, d.error = "queued", None
    db.commit()
    t = tasks.create(db, d.project_id, "process_drawing", drawing_id=d.id)
    tasks.submit(t.id, process_drawing)
    db.expire_all()
    return drawing_dict(db, d)


# ─── background pipeline ──────────────────────────────────────────────────


class StageError(Exception):
    def __init__(self, user_message: str):
        super().__init__(user_message)
        self.user_message = user_message


def _set(db: Session, d: BbsDrawing, task_id: int, status: str, pct: int) -> None:
    d.status = status
    db.commit()
    tasks.progress(task_id, status, pct)


def process_drawing(task_id: int) -> None:
    db = tasks.session()
    try:
        t = db.get(BbsTask, task_id)
        d = db.get(BbsDrawing, t.drawing_id)
        try:
            _pipeline(db, d, task_id)
        except StageError as e:
            d.status, d.error = "failed", e.user_message
            db.commit()
            raise
        except Exception:
            d.status, d.error = "failed", "This drawing couldn't be read. Try saving it as DXF from AutoCAD."
            db.commit()
            raise StageError(d.error)
        d.status, d.error = "done", None
        db.commit()
    finally:
        db.close()


def _pipeline(db: Session, d: BbsDrawing, task_id: int) -> None:
    from ezdxf import recover


    src = root() / d.dwg_path
    _set(db, d, task_id, "converting", 10)
    convert_notes: list[str] = []
    with tasks.convert_slot:
        try:
            dxf, name, version = convert.to_dxf(src, _dir(d), convert_notes)
        except convert.ConversionError as e:
            raise StageError(str(e))
    d.dxf_path, d.converter, d.converter_version = _rel(dxf), name, version
    _set(db, d, task_id, "reading", 35)
    try:
        doc, auditor = recover.readfile(str(dxf))
    except Exception as e:
        why = f" {convert_notes[0]}" if convert_notes else ""
        raise StageError(f"The converted drawing couldn't be opened ({type(e).__name__}).{why}")
    warnings = [w for w in (d.warnings_json or []) if w.get("code") == "floor"]
    warnings += [{"code": "converter", "message": n} for n in convert_notes]
    if auditor.has_errors:
        log.warning("bbs drawing %s: %d DXF audit errors", d.id, len(auditor.errors))
        warnings.append({"code": "audit", "message": f"{len(auditor.errors)} drawing errors were repaired "
                                                     "while reading; check the values carefully."})
    xrefs = [b.name for b in doc.blocks if b.block_record.is_xref]
    if xrefs:
        warnings.append({"code": "xref", "message": "External references aren't included: "
                                                    + ", ".join(xrefs[:10]) + ". Upload those drawings too."})
    proxies = len(doc.modelspace().query("ACAD_PROXY_ENTITY"))
    if proxies:
        warnings.append({"code": "proxy", "message": f"{proxies} proxy objects (from add-on software) "
                                                     "can't be read."})
    d.warnings_json = warnings
    floor = next((w["floor_level"] for w in warnings if w.get("code") == "floor"), "") or ""

    _set(db, d, task_id, "reading", 50)
    # reading again replaces what this drawing said before (a user's corrections stay)
    earlier: set[int] = set()
    for f in db.query(BbsMemberFact).filter_by(source_drawing_id=d.id):
        if f.extractor != "user" and f.status != "superseded":
            f.status = "superseded"
            earlier.add(f.member_id)
        f.source_sheet_id = None
    db.flush()
    db.query(BbsSheet).filter_by(drawing_id=d.id).delete()
    sheets = {}
    for lay in doc.layouts:
        if lay.name != "Model" and not len(lay):
            continue
        sheets[lay.name] = BbsSheet(drawing_id=d.id, layout_name=lay.name, title=lay.name,
                                    floor_level=floor or None, sheet_type="unknown", confidence=0.0)
        db.add(sheets[lay.name])
    db.flush()

    try:
        result = ai_reader.read_drawing(
            db, d, doc, sheets, floor,
            progress=lambda k, n: _set(db, d, task_id, f"reading part {k} of {n}", 55 + 30 * k // max(n, 1)),
            method=d.read_method or "standard")
    except llm.LlmError as e:
        raise StageError(f"Claude couldn't read this drawing: {e} Press Try again.")
    member_ids = result.get("member_ids") or []
    for msg in result.get("info") or []:
        warnings.append({"code": "read", "message": msg})
    if result["members"] == 0:
        warnings.append({"code": "nothing_read", "message": "No reinforced members were found on this drawing."})
    for w in result["warnings"][:30]:
        warnings.append({"code": "claude", "message": w})
    # the drawing's own specs (grades, covers, lap table): its BBS is calculated with them
    d.notes_json = result["notes"] or None
    db.flush()
    for mid in earlier:  # members this drawing no longer describes
        m = db.get(BbsMember, mid)
        if m is not None:
            service.refresh_status(db, m)

    _set(db, d, task_id, "calculating BBS", 92)
    auto = service.auto_run(db, d.id, d.project_id, d.filename, member_ids, d.uploaded_by_id)
    if auto["skipped"]:
        warnings.append({"code": "engine", "message": "Left out of the BBS: " + "; ".join(auto["skipped"][:20])})
    d.warnings_json = warnings
    db.commit()
