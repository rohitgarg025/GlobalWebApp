"""BBS drawings: upload DWG/DXF to a project, convert, read, and link what was found to
members as facts.

What is read today: beam elevations (span marks, continuous/extra callouts, stirrup zones)
via `reader.py`. Sheet classification, schedules, columns, footings and slabs arrive with
Phase 1; the pipeline stages and tables are already in place for them.

Files live under BBS_DIR (on the server's data volume), at
projects/<project>/drawings/<drawing>/<file>; the database stores paths relative to it.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import shutil
from pathlib import Path

from fastapi import HTTPException, UploadFile
from sqlalchemy.orm import Session

from app.db.models import AuthUser, BbsDrawing, BbsMember, BbsMemberFact, BbsSheet, BbsTask
from app.services.bbs import ai_reader, convert, llm, reader, service, tasks

log = logging.getLogger(__name__)

EXTRACTOR_VERSION = "beam-reader-1"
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
            "drawing_revision_id": d.drawing_revision_id,
            "claude": llm.usage_summary(db, drawing_id=d.id),
            "bbs": service.drawing_run_summary(db, d.id),
            "uploaded_by": service._user_names(db, [d.uploaded_by_id]).get(d.uploaded_by_id),
            "created_at": d.created_at.isoformat() if d.created_at else None,
            "task": tasks.task_dict(task) if task else None}


def list_drawings(db: Session, project_id: int) -> list[dict]:
    service.project(db, project_id)
    rows = db.query(BbsDrawing).filter_by(project_id=project_id).order_by(BbsDrawing.id.desc()).all()
    return [drawing_dict(db, d) for d in rows]


async def upload(db: Session, project_id: int, files: list[UploadFile], floor_level: str | None,
                 user: AuthUser) -> list[dict]:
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
        out.append(_add_file(db, project_id, tmp, name, size, h.hexdigest(), floor_level, user))
    return out


def _add_file(db: Session, project_id: int, tmp: Path, name: str, size: int, digest: str,
              floor_level: str | None, user: AuthUser, revision_id: int | None = None) -> dict:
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
                   uploaded_by_id=user.id, drawing_revision_id=revision_id,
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
    for dwg in db.query(Drawing).filter_by(project_id=project_id).order_by(Drawing.number):
        revs = (db.query(DrawingRevision).filter_by(drawing_id=dwg.id)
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
                  user: AuthUser) -> list[dict]:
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
        if rev is None or dwg is None or dwg.project_id != project_id:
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
                             user, revision_id=rev.id))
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


def get_task(db: Session, task_id: int) -> dict:
    t = db.get(BbsTask, task_id)
    if not t:
        raise HTTPException(404, "Job not found")
    service.project(db, t.project_id)
    return tasks.task_dict(t)


def list_sheets(db: Session, drawing_id: int) -> list[dict]:
    d = db.get(BbsDrawing, drawing_id)
    if not d:
        raise HTTPException(404, "Drawing not found")
    service.project(db, d.project_id)
    return [sheet_dict(s) for s in db.query(BbsSheet).filter_by(drawing_id=d.id).order_by(BbsSheet.id)]


def sheet_dict(s: BbsSheet) -> dict:
    return {"id": s.id, "drawing_id": s.drawing_id, "layout_name": s.layout_name, "title": s.title,
            "sheet_type": s.sheet_type, "floor_level": s.floor_level, "confidence": s.confidence,
            "corrected": s.corrected}


def correct_sheet(db: Session, sheet_id: int, sheet_type: str, reason_code: str, note: str | None,
                  user: AuthUser) -> dict:
    s = db.get(BbsSheet, sheet_id)
    if not s:
        raise HTTPException(404, "Sheet not found")
    d = db.get(BbsDrawing, s.drawing_id)
    service.project(db, d.project_id, write=True)
    if sheet_type not in service.SHEET_TYPES:
        raise HTTPException(422, f"Sheet type must be one of: {', '.join(service.SHEET_TYPES)}")
    service._correction(db, d.project_id, user, "sheet", s.id, "sheet_type", s.sheet_type, sheet_type,
                        reason_code, note, d.id)
    s.sheet_type, s.corrected, s.confidence = sheet_type, True, 1.0
    db.commit()
    return sheet_dict(s)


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

    from app.services.takeoff.drawing import units_to_m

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

    _set(db, d, task_id, "classifying", 55)
    # reading again replaces what this drawing said before (a user's corrections stay)
    earlier: set[int] = set()
    for f in db.query(BbsMemberFact).filter_by(source_drawing_id=d.id):
        if f.extractor != "user" and f.status != "superseded":
            f.status = "superseded"
            earlier.add(f.member_id)
        f.source_sheet_id = None
    db.flush()
    db.query(BbsSheet).filter_by(drawing_id=d.id).delete()
    strips = reader.read_beams(doc)
    sheets = {}
    for lay in doc.layouts:
        if lay.name != "Model" and not len(lay):
            continue
        is_model = lay.name == "Model"
        s = BbsSheet(drawing_id=d.id, layout_name=lay.name, title=lay.name, floor_level=floor or None,
                     sheet_type="beam_elevation" if (is_model and strips) else "unknown",
                     confidence=0.6 if (is_model and strips) else 0.0)
        db.add(s)
        sheets[lay.name] = s
    db.flush()

    _set(db, d, task_id, "reading with Claude", 60)
    read_by_claude = False
    member_ids: list[int] = []
    try:
        result = ai_reader.read_drawing(
            db, d, doc, sheets, floor,
            progress=lambda k, n: _set(db, d, task_id, f"reading part {k} of {n}", 60 + 25 * (k - 1) // max(n, 1)))
        member_ids = result.get("member_ids") or []
        read_by_claude = True
        for msg in result.get("info") or []:
            warnings.append({"code": "read", "message": msg})
        if result["members"] == 0:
            warnings.append({"code": "nothing_read", "message": "Claude found no reinforced members on this drawing."})
        for w in result["warnings"][:30]:
            warnings.append({"code": "claude", "message": w})
        current = service.get_settings(db, d.project_id)
        suggested = ai_reader.suggested_settings(result["notes"], current)
        if suggested:
            warnings.append({"code": "notes", "message": "The general notes differ from the project's BBS settings: "
                             + ", ".join(sorted(suggested)) + ". An admin can apply them.",
                             "suggested_settings": suggested})
        d.warnings_json = warnings
    except llm.LlmError as e:
        warnings.append({"code": "claude_off", "message": f"Not read by Claude ({e}). Beam elevations were read by "
                                                          "rules; add other members by hand."})
        d.warnings_json = warnings

    _set(db, d, task_id, "linking", 85)
    if not read_by_claude:
        scale, _ = ai_reader.drawing_scale_mm(doc)
        model_sheet = sheets.get("Model")
        member_ids = link_beams(db, d, strips, scale, floor, model_sheet.id if model_sheet else None)
    db.flush()
    for mid in earlier:  # members this drawing no longer describes
        m = db.get(BbsMember, mid)
        if m is not None:
            service.refresh_status(db, m)
    if not read_by_claude and not strips:
        warnings = warnings + [{"code": "nothing_read", "message":
                                "No beam elevations were recognised. Members can still be added by hand."}]

    _set(db, d, task_id, "calculating BBS", 92)
    auto = service.auto_run(db, d.id, d.project_id, d.filename, member_ids, d.uploaded_by_id)
    if auto["waiting"]:
        warnings = warnings + [{"code": "waiting", "message":
                                f"{len(auto['waiting'])} member(s) are not in the draft BBS yet because information is "
                                "missing or two drawings disagree: " + ", ".join(auto["waiting"][:40])
                                + ". Open them on the Members tab, or add the drawing that details them."}]
    if auto["skipped"]:
        warnings = warnings + [{"code": "engine", "message": "Left out of the draft BBS: " + "; ".join(auto["skipped"][:20])}]
    d.warnings_json = warnings
    db.commit()


def normalise_code(mark: str) -> str:
    """'B-12', 'B 12' → 'B12'. Consultant-specific patterns come with the learning loop."""
    return re.sub(r"[\s\-_]", "", mark.upper())


def _support_width(strip, x: float, side: str, scale: float) -> float | None:
    tol = max((strip.y_top - strip.y_bot) * 0.1, 1e-6)
    for a, b in strip.supports:
        if side == "left" and abs(b - x) <= tol:
            return round((b - a) * scale)
        if side == "right" and abs(a - x) <= tol:
            return round((b - a) * scale)
    return None


def link_beams(db: Session, d: BbsDrawing, strips, scale: float, floor: str, sheet_id: int | None) -> list[int]:
    """Each span mark becomes a beam member; what the reader found becomes its facts."""
    touched: dict[int, BbsMember] = {}
    for strip in strips:
        for sp in strip.spans:
            code = normalise_code(sp.mark)
            m = (db.query(BbsMember).filter_by(project_id=d.project_id, member_type="beam", member_code=code,
                                               floor_level=floor).first())
            if m is None:
                m = BbsMember(project_id=d.project_id, member_type="beam", member_code=code, floor_level=floor,
                              source="drawing", created_by_id=d.uploaded_by_id)
                db.add(m)
                db.flush()
            # re-reading the same drawing replaces its own earlier facts
            for f in db.query(BbsMemberFact).filter_by(member_id=m.id, source_drawing_id=d.id):
                if f.status != "superseded" and f.extractor != "user":
                    f.status = "superseded"
            sl = _support_width(strip, sp.x0, "left", scale)
            sr = _support_width(strip, sp.x1, "right", scale)
            geo = {"width": sp.b, "depth": sp.d, "clear_span": round((sp.x1 - sp.x0) * scale),
                   "support_left": sl or 0, "support_right": sr or 0}

            def fact(ft, value, conf):
                db.add(BbsMemberFact(member_id=m.id, fact_type=ft, value_json=value, source_drawing_id=d.id,
                                     source_sheet_id=sheet_id, confidence=conf, extractor="rule",
                                     extractor_version=EXTRACTOR_VERSION))

            fact("geometry", geo, 0.92 if (sl and sr) else 0.75)
            inside = [c for c in strip.callouts if sp.x0 - 1 <= c.x <= sp.x1 + 1] or strip.callouts
            for pos in ("top", "bottom"):
                conts = {(c.n, c.dia) for c in inside if c.position == pos and c.kind == "cont"}
                for n, dia in sorted(conts):
                    fact(f"rebar_{pos}", {"role": pos, "dia": dia, "nos": n}, 0.92)
            for c in inside:
                if c.kind != "extra":
                    continue
                if c.position == "top":
                    role = "extra_top_left" if c.x < (sp.x0 + sp.x1) / 2 else "extra_top_right"
                    fact("extra_bars", {"role": role, "dia": c.dia, "nos": c.n}, 0.75)
                else:
                    fact("extra_bars", {"role": "extra_bottom", "dia": c.dia, "nos": c.n}, 0.6)
            zones = [z for z in strip.stirrups if sp.x0 - 1 <= (z.x0 + z.x1) / 2 <= sp.x1 + 1]
            if zones:
                fact("stirrups", {"role": "stirrup", "dia": zones[0].dia, "legs": zones[0].legs,
                                  "zones": [{"name": z.text, "length_mm": z.length, "spacing_mm": z.spacing}
                                            for z in sorted(zones, key=lambda z: z.x0)]},
                     0.9 if len({z.dia for z in zones}) == 1 else 0.6)
            touched[m.id] = m
    db.flush()
    for m in touched.values():
        service.refresh_status(db, m)
    return list(touched)


def apply_notes(db: Session, drawing_id: int, user: AuthUser) -> dict:
    """Admin applies the settings the drawing's general notes call for."""
    d = db.get(BbsDrawing, drawing_id)
    if not d:
        raise HTTPException(404, "Drawing not found")
    note = next((w for w in d.warnings_json or [] if w.get("code") == "notes"), None)
    if not note:
        raise HTTPException(409, "This drawing has no settings to apply.")
    current = service.get_settings(db, d.project_id).model_dump()
    row = service.settings_dict(db, d.project_id)
    consultant = (row.get("consultant") or {}).get("id")
    out = service.save_settings(db, d.project_id, {**current, **note["suggested_settings"]}, consultant, user)
    d.warnings_json = [w for w in d.warnings_json if w.get("code") != "notes"] + [
        {"code": "notes_applied", "message": "General notes applied to the project's BBS settings."}]
    db.commit()
    return out
