"""Schedule baselines and revisions.

Freeze baseline -> Rev 0 (published). The plan is then locked.
Revise schedule -> opens a draft Rev N+1 and unlocks the plan.
Publish (reason required) -> snapshots the plan into the draft and locks it again.
Discard -> puts the plan back as it was in the latest published revision.
Progress can be recorded at any time.
"""
from __future__ import annotations

from datetime import datetime

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.db.models import (
    PmActivity, PmActivityLink, PmHindrance, PmProgressEntry, PmRevisionActivity,
    PmScheduleRevision,
)
from app.services.project_service import get_project, require_active_project
from app.services.schedule_service import (
    _iso, _recalculate, get_schedule, schedule_state,
)


def _revisions(db: Session, project_id: int) -> list[PmScheduleRevision]:
    return (
        db.query(PmScheduleRevision)
        .filter_by(project_id=project_id)
        .order_by(PmScheduleRevision.rev_no)
        .all()
    )


def _snapshot_into(db: Session, project_id: int, rev: PmScheduleRevision) -> None:
    db.query(PmRevisionActivity).filter_by(revision_id=rev.id).delete()
    links: dict[int, list[dict]] = {}
    for link in db.query(PmActivityLink).filter_by(project_id=project_id).order_by(PmActivityLink.id):
        links.setdefault(link.successor_id, []).append(
            {"id": link.predecessor_id, "type": link.link_type or "FS", "lag": link.lag_days or 0}
        )
    for a in db.query(PmActivity).filter_by(project_id=project_id).all():
        db.add(PmRevisionActivity(
            revision_id=rev.id,
            activity_id=a.id,
            code=a.code,
            name=a.name,
            row_type=a.row_type or "activity",
            parent_id=a.parent_id,
            floor_id=a.floor_id,
            duration_days=a.duration_days,
            start_date=a.start_date,
            finish_date=a.finish_date,
            start_mode=a.start_mode or "manual",
            quantity=a.quantity,
            unit=a.unit,
            sort_order=a.sort_order or 0,
            predecessors=links.get(a.id, []),
        ))


def _restore_from(db: Session, project_id: int, rev: PmScheduleRevision) -> None:
    snap = {s.activity_id: s for s in db.query(PmRevisionActivity).filter_by(revision_id=rev.id)}
    current = {a.id: a for a in db.query(PmActivity).filter_by(project_id=project_id).all()}

    added = [a for aid, a in current.items() if aid not in snap]
    blocked = [
        a for a in added
        if db.query(PmProgressEntry).filter_by(activity_id=a.id).first()
        or db.query(PmHindrance).filter_by(activity_id=a.id).first()
    ]
    if blocked:
        names = ", ".join(f"{a.code} {a.name}" for a in blocked[:5])
        raise HTTPException(
            409, f"Cannot discard: progress or hindrances were recorded on new rows ({names})."
        )

    db.query(PmActivityLink).filter_by(project_id=project_id).delete()
    for a in added:
        a.parent_id = None
    db.flush()
    for a in added:
        db.delete(a)
    db.flush()

    # Put every snapshot row back (re-creating any that were deleted), parents afterwards.
    for aid, s in snap.items():
        a = current.get(aid)
        if a is None:
            a = PmActivity(id=aid, project_id=project_id, created_by=None)
            db.add(a)
        a.code = s.code
        a.name = s.name
        a.row_type = s.row_type
        a.parent_id = None
        a.floor_id = s.floor_id
        a.duration_days = s.duration_days
        a.start_date = s.start_date
        a.finish_date = s.finish_date
        a.start_mode = s.start_mode
        a.quantity = s.quantity
        a.unit = s.unit
        a.sort_order = s.sort_order
    db.flush()
    for aid, s in snap.items():
        current_row = db.query(PmActivity).filter_by(id=aid).first()
        current_row.parent_id = s.parent_id if s.parent_id in snap else None
    for aid, s in snap.items():
        for p in s.predecessors or []:
            if p.get("id") in snap:
                db.add(PmActivityLink(
                    project_id=project_id, predecessor_id=p["id"], successor_id=aid,
                    link_type=p.get("type") or "FS", lag_days=int(p.get("lag") or 0),
                ))
    db.flush()


def revision_action(
    db: Session, project_id: int, action: str, reason: str | None, user_name: str | None
) -> dict:
    require_active_project(db, project_id)
    revs = _revisions(db, project_id)
    published = [r for r in revs if r.status == "published"]
    draft = next((r for r in revs if r.status == "draft"), None)
    reason = (reason or "").strip() or None

    if action == "freeze_baseline":
        if revs:
            raise HTTPException(409, "The baseline is already frozen")
        if not db.query(PmActivity).filter_by(project_id=project_id).first():
            raise HTTPException(422, "Add activities before freezing the baseline")
        rev = PmScheduleRevision(
            project_id=project_id, rev_no=0, status="published",
            reason=reason or "Baseline", created_by=user_name,
            published_at=datetime.utcnow(),
        )
        db.add(rev)
        db.flush()
        _snapshot_into(db, project_id, rev)
    elif action == "start_revision":
        if not published:
            raise HTTPException(409, "Freeze the baseline first")
        if draft:
            raise HTTPException(409, f"Rev {draft.rev_no} is already being revised")
        db.add(PmScheduleRevision(
            project_id=project_id, rev_no=revs[-1].rev_no + 1, status="draft",
            created_by=user_name,
        ))
    elif action == "publish":
        if not draft:
            raise HTTPException(409, "No revision is open")
        if not reason:
            raise HTTPException(422, "Give a reason for this revision")
        draft.reason = reason
        draft.status = "published"
        draft.published_at = datetime.utcnow()
        if user_name:
            draft.created_by = user_name
        db.flush()
        _snapshot_into(db, project_id, draft)
    elif action == "discard":
        if not draft:
            raise HTTPException(409, "No revision is open")
        _restore_from(db, project_id, published[-1])
        db.delete(draft)
        db.flush()
        _recalculate(db, project_id)
    else:
        raise HTTPException(422, "Unknown action")
    db.commit()
    return get_schedule(db, project_id)


def revision_snapshot(db: Session, project_id: int, revision_id: int) -> dict:
    rev = db.query(PmScheduleRevision).filter_by(id=revision_id, project_id=project_id).first()
    if not rev or rev.status != "published":
        raise HTTPException(404, "Revision not found")
    rows = (
        db.query(PmRevisionActivity)
        .filter_by(revision_id=rev.id)
        .order_by(PmRevisionActivity.sort_order, PmRevisionActivity.activity_id)
        .all()
    )
    return {"id": rev.id, "rev_no": rev.rev_no, "rows": rows}


def get_revision(db: Session, project_id: int, revision_id: int) -> dict:
    """A published revision in the same shape as get_schedule, for read-only viewing."""
    proj = get_project(db, project_id)
    snap = revision_snapshot(db, project_id, revision_id)
    codes = {s.activity_id: s.code for s in snap["rows"]}
    rev = db.query(PmScheduleRevision).filter_by(id=revision_id).first()
    acts = []
    for s in snap["rows"]:
        preds = [
            {"id": p["id"], "code": codes.get(p["id"]), "type": p.get("type") or "FS",
             "lag": p.get("lag") or 0}
            for p in (s.predecessors or [])
        ]
        acts.append({
            "id": s.activity_id, "project_id": project_id, "name": s.name, "code": s.code,
            "duration_days": s.duration_days, "start_date": _iso(s.start_date),
            "finish_date": _iso(s.finish_date), "start_mode": s.start_mode,
            "quantity": s.quantity, "unit": s.unit, "sort_order": s.sort_order,
            "predecessors": preds,
            "predecessor_id": preds[0]["id"] if preds else None,
            "lag_days": preds[0]["lag"] if preds else 0,
            "row_type": s.row_type, "parent_id": s.parent_id, "floor_id": s.floor_id,
            "floor_name": None,
        })
    from app.services.schedule_service import _floor_names

    floors = _floor_names(db, project_id)
    for a in acts:
        a["floor_name"] = floors.get(a["floor_id"]) if a["floor_id"] else None
    return {
        "project": {"id": proj.id, "name": proj.name, "code": proj.code, "status": proj.status},
        "activities": acts,
        "state": schedule_state(db, project_id),
        "revision": {
            "id": rev.id, "rev_no": rev.rev_no, "reason": rev.reason,
            "created_by": rev.created_by,
            "published_at": rev.published_at.isoformat() if rev.published_at else None,
        },
    }
