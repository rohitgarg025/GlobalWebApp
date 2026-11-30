"""Project schedule: activities, links (FS/SS/FF/SF with lag), calendar-day dates.

The grid saves in batches through `bulk_save`; the single-row functions further down are
kept for older clients. Progress lives in `schedule_progress`, revisions in `schedule_revisions`.
"""
from __future__ import annotations

import re
from collections import defaultdict, deque
from datetime import date, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.db.models import (
    PmActivity, PmActivityLink, PmCodeCounter, PmHindrance, PmProgressEntry,
    PmScheduleRevision, QsFloor,
)
from app.services.project_service import get_project, require_active_project


def _d(value: date | str) -> date:
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def _iso(d: date | None) -> str | None:
    return d.isoformat() if d else None


def _finish(start: date, duration_days: int) -> date:
    """Calendar-day finish. A 0-day activity is a milestone that finishes on its start."""
    return start + timedelta(days=max(duration_days, 1) - 1)


ROW_TYPES = ("activity", "group")
LINK_TYPES = ("FS", "SS", "FF", "SF")


# ---------------------------------------------------------------------------
# Reading


def _activity_dict(
    a: PmActivity,
    links: list[PmActivityLink],
    codes: dict[int, str],
    floor_name: str | None = None,
) -> dict:
    first = links[0] if links else None
    return {
        "id": a.id,
        "project_id": a.project_id,
        "name": a.name,
        "code": a.code,
        "duration_days": a.duration_days,
        "start_date": _iso(a.start_date),
        "finish_date": _iso(a.finish_date),
        "start_mode": a.start_mode,
        "quantity": a.quantity,
        "unit": a.unit,
        "sort_order": a.sort_order,
        "predecessors": [
            {
                "id": link.predecessor_id,
                "code": codes.get(link.predecessor_id),
                "type": link.link_type or "FS",
                "lag": link.lag_days or 0,
            }
            for link in links
        ],
        # Single-link view kept for older clients and the Hindrance Register.
        "predecessor_id": first.predecessor_id if first else None,
        "lag_days": first.lag_days if first else 0,
        "created_by": a.created_by,
        "row_type": a.row_type or "activity",
        "parent_id": a.parent_id,
        "floor_id": a.floor_id,
        "floor_name": floor_name,
        "actual_start": _iso(a.actual_start),
        "actual_finish": _iso(a.actual_finish),
        "percent_complete": a.percent_complete,
        "qty_done": a.qty_done,
    }


def _floor_names(db: Session, project_id: int) -> dict[int, str]:
    return {f.id: f.name for f in db.query(QsFloor).filter_by(project_id=project_id).all()}


def _links_by_successor(db: Session, project_id: int) -> dict[int, list[PmActivityLink]]:
    rows = (
        db.query(PmActivityLink)
        .filter_by(project_id=project_id)
        .order_by(PmActivityLink.id)
        .all()
    )
    by_succ: dict[int, list[PmActivityLink]] = defaultdict(list)
    for link in rows:
        by_succ[link.successor_id].append(link)
    return by_succ


def _single_dict(db: Session, act: PmActivity) -> dict:
    links = _links_by_successor(db, act.project_id).get(act.id, [])
    codes = {
        a.id: a.code
        for a in db.query(PmActivity).filter_by(project_id=act.project_id).all()
    }
    floor = db.query(QsFloor).filter_by(id=act.floor_id).first() if act.floor_id else None
    return _activity_dict(act, links, codes, floor.name if floor else None)


def _roll_up_progress(rows: list[dict]) -> None:
    """Group % complete = duration-weighted average of the activities under it."""
    children: dict[int, list[dict]] = defaultdict(list)
    by_id = {r["id"]: r for r in rows}
    for r in rows:
        if r["parent_id"] in by_id:
            children[r["parent_id"]].append(r)

    memo: dict[int, tuple[float, float]] = {}  # id -> (weighted done, weight)

    def walk(r: dict, guard: int = 0) -> tuple[float, float]:
        if r["row_type"] != "group":
            w = float(max(r["duration_days"] or 0, 1))
            return (w * (r["percent_complete"] or 0) / 100.0, w)
        if r["id"] in memo:
            return memo[r["id"]]
        if guard > len(rows):
            return (0.0, 0.0)
        done = weight = 0.0
        for k in children.get(r["id"], []):
            d, w = walk(k, guard + 1)
            done += d
            weight += w
        memo[r["id"]] = (done, weight)
        return memo[r["id"]]

    for r in rows:
        if r["row_type"] == "group":
            done, weight = walk(r)
            r["percent_complete"] = round(done / weight * 100, 1) if weight else None


def schedule_state(db: Session, project_id: int) -> dict:
    revs = (
        db.query(PmScheduleRevision)
        .filter_by(project_id=project_id)
        .order_by(PmScheduleRevision.rev_no)
        .all()
    )
    published = [r for r in revs if r.status == "published"]
    draft = next((r for r in revs if r.status == "draft"), None)
    return {
        "baselined": bool(published),
        "locked": bool(published) and draft is None,
        "current_rev_no": published[-1].rev_no if published else None,
        "draft_rev_no": draft.rev_no if draft else None,
        "revisions": [
            {
                "id": r.id,
                "rev_no": r.rev_no,
                "status": r.status,
                "reason": r.reason,
                "created_by": r.created_by,
                "created_at": r.created_at.isoformat() if r.created_at else None,
                "published_at": r.published_at.isoformat() if r.published_at else None,
            }
            for r in revs
        ],
    }


def get_schedule(db: Session, project_id: int, compare_rev_id: int | None = None) -> dict:
    proj = get_project(db, project_id)
    activities = (
        db.query(PmActivity)
        .filter_by(project_id=project_id)
        .order_by(PmActivity.sort_order, PmActivity.id)
        .all()
    )
    links = _links_by_successor(db, project_id)
    floors = _floor_names(db, project_id)
    codes = {a.id: a.code for a in activities}
    latest_remarks: dict[int, str | None] = {}
    for e in (
        db.query(PmProgressEntry)
        .filter_by(project_id=project_id)
        .order_by(PmProgressEntry.as_of_date)
    ):
        latest_remarks[e.activity_id] = e.remarks  # later dates overwrite earlier ones
    with_progress = set(latest_remarks)
    rows = []
    for a in activities:
        row = _activity_dict(
            a, links.get(a.id, []), codes,
            floors.get(a.floor_id) if a.floor_id else None,
        )
        row["has_progress"] = a.id in with_progress
        row["progress_remarks"] = latest_remarks.get(a.id)
        rows.append(row)
    _roll_up_progress(rows)

    state = schedule_state(db, project_id)
    compare = None
    published = [r for r in state["revisions"] if r["status"] == "published"]
    if compare_rev_id is None and published:
        compare_rev_id = published[0]["id"]  # Rev 0, the baseline
    if compare_rev_id is not None:
        from app.services.schedule_revisions import revision_snapshot

        snap = revision_snapshot(db, project_id, compare_rev_id)
        compare = {"id": snap["id"], "rev_no": snap["rev_no"]}
        base = {s.activity_id: s for s in snap["rows"]}
        for r in rows:
            b = base.get(r["id"])
            r["baseline_start"] = _iso(b.start_date) if b else None
            r["baseline_finish"] = _iso(b.finish_date) if b else None
            r["baseline_duration"] = b.duration_days if b else None
            r["variance_days"] = (
                (_d(r["finish_date"]) - b.finish_date).days if b else None
            )

    return {
        "project": {
            "id": proj.id,
            "name": proj.name,
            "code": proj.code,
            "status": proj.status,
        },
        "activities": rows,
        "state": state,
        "compare": compare,
    }


# ---------------------------------------------------------------------------
# Scheduling


def _cycle_error(activities: dict[int, PmActivity], remaining: set[int]) -> HTTPException:
    codes = sorted(activities[aid].code for aid in remaining)
    shown = ", ".join(codes[:8]) + ("…" if len(codes) > 8 else "")
    return HTTPException(400, f"Circular dependency between {shown}")


def _link_start(link: PmActivityLink, pred: PmActivity, duration: int) -> date:
    """Earliest start this link allows for its successor."""
    lag = link.lag_days or 0
    span = max(duration, 1) - 1
    kind = (link.link_type or "FS").upper()
    if kind == "SS":
        return pred.start_date + timedelta(days=lag)
    if kind == "FF":
        return pred.finish_date + timedelta(days=lag) - timedelta(days=span)
    if kind == "SF":
        return pred.start_date + timedelta(days=lag - 1) - timedelta(days=span)
    # FS: a milestone (0 days) lets its successor start the same day.
    gap = 0 if (pred.duration_days or 0) == 0 else 1
    return pred.finish_date + timedelta(days=gap + lag)


def _recalculate(db: Session, project_id: int) -> None:
    activities = {
        a.id: a
        for a in db.query(PmActivity).filter_by(project_id=project_id).all()
    }
    if not activities:
        return
    links = [
        link for link in db.query(PmActivityLink).filter_by(project_id=project_id).all()
        if link.successor_id in activities and link.predecessor_id in activities
    ]
    preds: dict[int, list[PmActivityLink]] = defaultdict(list)
    incoming = {aid: 0 for aid in activities}
    outgoing = defaultdict(list)
    for link in links:
        preds[link.successor_id].append(link)
        incoming[link.successor_id] += 1
        outgoing[link.predecessor_id].append(link.successor_id)

    queue = deque([aid for aid, n in incoming.items() if n == 0])
    order: list[int] = []
    while queue:
        aid = queue.popleft()
        order.append(aid)
        for nxt in outgoing[aid]:
            incoming[nxt] -= 1
            if incoming[nxt] == 0:
                queue.append(nxt)
    if len(order) != len(activities):
        raise _cycle_error(activities, set(activities) - set(order))

    for aid in order:
        act = activities[aid]
        if act.row_type != "group" and act.actual_start:
            # Work has started: the actual dates win over the plan.
            act.start_date = act.actual_start
            if act.actual_finish:
                act.duration_days = max((act.actual_finish - act.actual_start).days + 1, 1)
        elif act.start_mode == "auto" and preds.get(aid):
            act.start_date = max(
                _link_start(link, activities[link.predecessor_id], act.duration_days)
                for link in preds[aid]
            )
        act.finish_date = _finish(act.start_date, act.duration_days)

    _roll_up_groups(activities)


def _depth(activities: dict[int, PmActivity], aid: int) -> int:
    depth = 0
    node = activities[aid]
    while node.parent_id and node.parent_id in activities and depth < len(activities):
        depth += 1
        node = activities[node.parent_id]
    return depth


def _roll_up_groups(activities: dict[int, PmActivity]) -> None:
    """Group start/finish span their children, like MS Project summary tasks."""
    children: dict[int, list[PmActivity]] = defaultdict(list)
    for a in activities.values():
        if a.parent_id in activities:
            children[a.parent_id].append(a)
    groups = [a for a in activities.values() if a.row_type == "group"]
    # Deepest first so nested groups are settled before their parents.
    groups.sort(key=lambda g: _depth(activities, g.id), reverse=True)
    dated: set[int] = set()  # groups that contain at least one activity
    for g in groups:
        # Empty sub-groups only hold placeholder dates; don't let them stretch the parent.
        kids = [
            k for k in children.get(g.id, [])
            if k.row_type != "group" or k.id in dated
        ]
        if not kids:
            continue
        dated.add(g.id)
        g.start_date = min(k.start_date for k in kids)
        g.finish_date = max(k.finish_date for k in kids)
        g.duration_days = (g.finish_date - g.start_date).days + 1


def _would_cycle(db: Session, project_id: int, successor_id: int, predecessor_id: int) -> bool:
    """True if predecessor is reachable from successor (would close a loop)."""
    if successor_id == predecessor_id:
        return True
    outgoing = defaultdict(list)
    for link in db.query(PmActivityLink).filter_by(project_id=project_id).all():
        outgoing[link.predecessor_id].append(link.successor_id)
    seen = set()
    stack = [successor_id]
    while stack:
        node = stack.pop()
        if node == predecessor_id:
            return True
        if node in seen:
            continue
        seen.add(node)
        stack.extend(outgoing.get(node, []))
    return False


# ---------------------------------------------------------------------------
# Shared checks


def require_plan_editable(db: Session, project_id: int) -> None:
    """After the baseline, the plan only changes inside a revision."""
    require_active_project(db, project_id)
    if schedule_state(db, project_id)["locked"]:
        raise HTTPException(
            409, "The schedule is baselined. Click 'Revise schedule' to change the plan."
        )


def _validate_floor(db: Session, project_id: int, floor_id: int) -> None:
    if not db.query(QsFloor).filter_by(id=floor_id, project_id=project_id).first():
        raise HTTPException(400, "Floor not found on this project")


def _validate_parent(db: Session, project_id: int, act_id: int | None, parent_id: int) -> None:
    parent = db.query(PmActivity).filter_by(id=parent_id, project_id=project_id).first()
    if not parent:
        raise HTTPException(400, "Parent group not found on this project")
    if parent.row_type != "group":
        raise HTTPException(400, "Rows can only be placed inside a group")
    # Walk up from the new parent: hitting act_id means we'd nest a group inside itself.
    node, seen = parent, set()
    while node is not None and node.id not in seen:
        if node.id == act_id:
            raise HTTPException(400, "A group cannot be placed inside itself")
        seen.add(node.id)
        node = (
            db.query(PmActivity).filter_by(id=node.parent_id).first()
            if node.parent_id else None
        )


CODE_PREFIX = {"activity": "A", "group": "G"}


def _next_code(db: Session, project_id: int, row_type: str) -> str:
    """Next system code for the project: A001, A002… / G001… Never reused.

    The counter starts from the highest existing code with that prefix, so
    projects with older hand-typed codes continue without collisions."""
    prefix = CODE_PREFIX[row_type]
    counter = db.query(PmCodeCounter).filter_by(project_id=project_id, prefix=prefix).first()
    if counter is None:
        highest = 0
        pattern = re.compile(rf"^{prefix}(\d+)$")
        for (code,) in db.query(PmActivity.code).filter_by(project_id=project_id):
            m = pattern.match(code or "")
            if m:
                highest = max(highest, int(m.group(1)))
        counter = PmCodeCounter(project_id=project_id, prefix=prefix, last_number=highest)
        db.add(counter)
    taken = {c for (c,) in db.query(PmActivity.code).filter_by(project_id=project_id)}
    n = counter.last_number
    while True:
        n += 1
        code = f"{prefix}{n:03d}"
        if code not in taken:  # skip any legacy hand-typed code that matches
            break
    counter.last_number = n
    db.flush()
    return code


def _next_sort_order(db: Session, project_id: int) -> int:
    last = (
        db.query(PmActivity)
        .filter_by(project_id=project_id)
        .order_by(PmActivity.sort_order.desc())
        .first()
    )
    return (last.sort_order + 1) if last else 0


def _default_start(db: Session, project_id: int) -> date:
    """Where an activity with no start and no predecessor goes: the project's first date."""
    first = (
        db.query(PmActivity)
        .filter(PmActivity.project_id == project_id, PmActivity.row_type == "activity")
        .order_by(PmActivity.start_date)
        .first()
    )
    return first.start_date if first else date.today()


def _delete_blockers(db: Session, ids: set[int]) -> list[str]:
    problems = []
    for a in db.query(PmActivity).filter(PmActivity.id.in_(ids)).all():
        if db.query(PmHindrance).filter_by(activity_id=a.id).first():
            problems.append(f"{a.code} {a.name}: hindrances are linked to it")
        if db.query(PmProgressEntry).filter_by(activity_id=a.id).first():
            problems.append(f"{a.code} {a.name}: progress has been recorded")
    return problems


def _delete_rows(db: Session, project_id: int, ids: set[int]) -> None:
    """Delete rows; successors that depended on them keep their current start."""
    if not ids:
        return
    for link in db.query(PmActivityLink).filter(PmActivityLink.predecessor_id.in_(ids)).all():
        if link.successor_id not in ids:
            succ = db.query(PmActivity).filter_by(id=link.successor_id).first()
            remaining = (
                db.query(PmActivityLink)
                .filter(PmActivityLink.successor_id == link.successor_id,
                        ~PmActivityLink.predecessor_id.in_(ids))
                .count()
            )
            if succ and remaining == 0:
                succ.start_mode = "manual"
        db.delete(link)
    db.query(PmActivityLink).filter(
        PmActivityLink.successor_id.in_(ids)
    ).delete(synchronize_session=False)
    # Children of deleted groups move up to the deleted group's parent.
    rows = {a.id: a for a in db.query(PmActivity).filter_by(project_id=project_id).all()}
    for a in rows.values():
        if a.id in ids:
            continue
        parent = a.parent_id
        while parent in ids:
            parent = rows[parent].parent_id if parent in rows else None
        a.parent_id = parent
    db.flush()
    for aid in ids:
        if aid in rows:
            rows[aid].parent_id = None
    db.flush()
    for aid in ids:
        if aid in rows:
            db.delete(rows[aid])
    db.flush()


# ---------------------------------------------------------------------------
# Bulk save (the spreadsheet grid)


def _ref(value) -> str:
    return str(value).strip() if value is not None else ""


def bulk_save(
    db: Session,
    project_id: int,
    upserts: list[dict],
    deletes: list[int],
    order: list[str] | None,
    created_by: str | None,
) -> dict:
    """Apply a batch of grid edits in one transaction.

    Each upsert carries the row's full state. `ref` is the row's id, or a client temp id
    ("t…") for a new row; parent and predecessor refs may point at either kind.
    `order` (optional) lists every row's ref top to bottom and sets sort_order.
    """
    require_plan_editable(db, project_id)
    existing = {a.id: a for a in db.query(PmActivity).filter_by(project_id=project_id).all()}
    floors = {f.id for f in db.query(QsFloor).filter_by(project_id=project_id).all()}
    errors: list[dict] = []
    warnings: list[str] = []

    def err(ref: str, field: str, message: str) -> None:
        errors.append({"ref": ref, "field": field, "message": message})

    # 1. Deletes
    delete_ids = {int(i) for i in deletes or [] if int(i) in existing}
    blockers = _delete_blockers(db, delete_ids)
    if blockers:
        raise HTTPException(409, {"errors": [
            {"ref": None, "field": None, "message": f"Cannot delete {b}"} for b in blockers
        ]})
    _delete_rows(db, project_id, delete_ids)
    for i in delete_ids:
        existing.pop(i, None)

    # 2. Create / update the rows themselves (no parents or links yet).
    id_map: dict[str, int] = {str(aid): aid for aid in existing}
    by_ref: dict[str, PmActivity] = {}
    default_start = None
    with_progress = {
        aid for (aid,) in db.query(PmProgressEntry.activity_id)
        .filter_by(project_id=project_id).distinct()
    }
    sort_seed = _next_sort_order(db, project_id)

    for n, u in enumerate(upserts):
        ref = _ref(u.get("ref") or u.get("id"))
        if not ref:
            err("", "ref", "Row reference missing")
            continue
        row_type = (u.get("row_type") or "activity").lower()
        if row_type not in ROW_TYPES:
            err(ref, "row_type", "Type must be Activity or Group")
            continue
        name = (u.get("name") or "").strip()
        if not name:
            err(ref, "name", "Name is required")
            continue
        duration = u.get("duration_days")
        if row_type == "activity":
            if duration is None:
                duration = 1
            try:
                duration = int(duration)
            except (TypeError, ValueError):
                err(ref, "duration_days", "Days must be a whole number")
                continue
            if duration < 0:
                err(ref, "duration_days", "Days cannot be negative")
                continue
        floor_id = u.get("floor_id")
        if floor_id is not None and floor_id not in floors:
            err(ref, "floor_id", "Floor not found on this project")
            continue
        start = u.get("start_date")
        try:
            start = _d(start) if start else None
        except ValueError:
            err(ref, "start_date", "Start is not a valid date")
            continue
        qty = u.get("quantity")
        unit = (u.get("unit") or "").strip().upper() or None

        act = existing.get(int(ref)) if ref.isdigit() else None
        if ref.isdigit() and act is None:
            err(ref, "ref", "Row no longer exists. Reload the schedule.")
            continue
        if act is None:
            if default_start is None:
                default_start = _default_start(db, project_id)
            act = PmActivity(
                project_id=project_id,
                code=_next_code(db, project_id, row_type),
                row_type=row_type,
                name=name,
                duration_days=1,
                start_date=start or default_start,
                finish_date=start or default_start,
                start_mode="manual",
                sort_order=sort_seed + n,
                created_by=created_by,
            )
            db.add(act)
            db.flush()
            id_map[ref] = act.id
        elif act.row_type != row_type:
            if row_type == "group" and act.id in with_progress:
                err(ref, "row_type", "Progress is recorded on this activity; it cannot become a group")
                continue
            # Group -> activity with children left under it is caught after parents are set.
            act.row_type = row_type
            act.code = _next_code(db, project_id, row_type)

        act.name = name
        if row_type == "group":
            act.quantity = act.unit = act.floor_id = None
            if act.start_date is None:
                act.start_date = act.finish_date = date.today()
        else:
            act.duration_days = duration
            act.floor_id = floor_id
            act.quantity = float(qty) if qty not in (None, "") else None
            act.unit = unit
            if start:
                act.start_date = start
        act.updated_at = datetime.utcnow()
        by_ref[ref] = act

    if errors:
        db.rollback()
        raise HTTPException(422, {"errors": errors})

    def resolve(ref) -> int | None:
        r = _ref(ref)
        if not r:
            return None
        return id_map.get(r)

    # 3. Parents
    for u in upserts:
        ref = _ref(u.get("ref") or u.get("id"))
        act = by_ref.get(ref)
        if act is None:
            continue
        pref = u.get("parent_ref")
        if pref in (None, ""):
            act.parent_id = None
            continue
        pid = resolve(pref)
        if pid is None:
            err(ref, "parent_ref", "Parent row not found")
            continue
        act.parent_id = pid
    db.flush()
    all_rows = {a.id: a for a in db.query(PmActivity).filter_by(project_id=project_id).all()}
    for ref, act in by_ref.items():
        if act.parent_id is None:
            continue
        parent = all_rows.get(act.parent_id)
        if parent is None or parent.row_type != "group":
            err(ref, "parent_ref", "Rows can only be placed inside a group")
            continue
        node, seen = parent, set()
        while node is not None and node.id not in seen:
            if node.id == act.id:
                err(ref, "parent_ref", "A group cannot be placed inside itself")
                break
            seen.add(node.id)
            node = all_rows.get(node.parent_id) if node.parent_id else None
    for a in all_rows.values():
        if a.row_type == "activity" and any(k.parent_id == a.id for k in all_rows.values()):
            ref = next((r for r, x in by_ref.items() if x.id == a.id), str(a.id))
            err(ref, "row_type", "This row has rows indented under it, so it must be a group")

    # 4. Predecessors (each upsert replaces the row's whole link set)
    for u in upserts:
        ref = _ref(u.get("ref") or u.get("id"))
        act = by_ref.get(ref)
        if act is None or "predecessors" not in u:
            continue
        db.query(PmActivityLink).filter_by(successor_id=act.id).delete()
        preds = u.get("predecessors") or []
        if act.row_type == "group":
            if preds:
                err(ref, "predecessors", "A group cannot have predecessors")
            act.start_mode = "manual"
            continue
        seen_preds: set[int] = set()
        for p in preds:
            pid = resolve(p.get("ref") if p.get("ref") is not None else p.get("id"))
            if pid is None:
                code = (p.get("code") or "").strip().upper()
                pid = next((a.id for a in all_rows.values() if a.code == code), None) if code else None
            if pid is None:
                err(ref, "predecessors", f"Predecessor {p.get('code') or p.get('ref') or ''} not found".replace("  ", " "))
                continue
            if pid == act.id:
                err(ref, "predecessors", "A row cannot be its own predecessor")
                continue
            if all_rows.get(pid) is not None and all_rows[pid].row_type == "group":
                err(ref, "predecessors", f"{all_rows[pid].code} is a group; link to its activities instead")
                continue
            if pid in seen_preds:
                continue
            seen_preds.add(pid)
            kind = (p.get("type") or "FS").upper()
            if kind not in LINK_TYPES:
                err(ref, "predecessors", f"Link type {kind} is not FS, SS, FF or SF")
                continue
            db.add(PmActivityLink(
                project_id=project_id,
                predecessor_id=pid,
                successor_id=act.id,
                link_type=kind,
                lag_days=int(p.get("lag") or 0),
            ))
        act.start_mode = "auto" if seen_preds else "manual"
    # Rows that became groups lose links pointing at them.
    group_ids = [a.id for a in all_rows.values() if a.row_type == "group"]
    if group_ids:
        db.flush()
        dropped = db.query(PmActivityLink).filter(
            PmActivityLink.project_id == project_id,
            PmActivityLink.predecessor_id.in_(group_ids) | PmActivityLink.successor_id.in_(group_ids),
        ).delete(synchronize_session=False)
        if dropped:
            warnings.append("Links to rows that are now groups were removed.")

    if errors:
        db.rollback()
        raise HTTPException(422, {"errors": errors})

    # 5. Order
    if order:
        pos = 0
        for r in order:
            aid = resolve(r)
            if aid is not None and aid in all_rows:
                all_rows[aid].sort_order = pos
                pos += 1
    db.flush()

    _recalculate(db, project_id)
    db.commit()
    result = get_schedule(db, project_id)
    result["id_map"] = {k: v for k, v in id_map.items() if not k.isdigit()}
    result["warnings"] = warnings
    return result


# ---------------------------------------------------------------------------
# Single-row API (older clients)


def _validate_complete(
    row_type: str,
    name: str,
    duration_days: int | None,
    start_date,
    floor_id: int | None,
    predecessor_id: int | None,
) -> None:
    errors = []
    if row_type not in ROW_TYPES:
        errors.append("Type must be activity or group")
    if not (name or "").strip():
        errors.append("Name is required")
    if row_type == "activity":
        if duration_days is not None and duration_days < 0:
            errors.append("Days cannot be negative")
    elif predecessor_id:
        errors.append("A group cannot have a predecessor")
    if errors:
        raise HTTPException(status_code=422, detail={"errors": errors})


def create_activity(
    db: Session,
    project_id: int,
    name: str,
    duration_days: int | None,
    start_date: date | str | None,
    predecessor_id: int | None,
    lag_days: int,
    quantity: float | None,
    unit: str | None,
    created_by: str | None,
    row_type: str = "activity",
    parent_id: int | None = None,
    floor_id: int | None = None,
) -> dict:
    require_plan_editable(db, project_id)
    name = (name or "").strip()
    _validate_complete(row_type, name, duration_days, start_date, floor_id, predecessor_id)
    if parent_id:
        _validate_parent(db, project_id, None, parent_id)
    is_group = row_type == "group"
    if floor_id and not is_group:
        _validate_floor(db, project_id, floor_id)

    # Groups get placeholder dates until children roll up into them.
    start = _d(start_date) if start_date else _default_start(db, project_id)
    if duration_days is None:
        duration_days = 1
    if is_group:
        duration_days = 1
        quantity = unit = floor_id = None
    start_mode = "auto" if predecessor_id else "manual"
    act = PmActivity(
        project_id=project_id,
        name=name,
        code=_next_code(db, project_id, row_type),
        duration_days=duration_days,
        start_date=start,
        finish_date=_finish(start, duration_days),
        start_mode=start_mode,
        quantity=quantity,
        unit=(unit or "").strip() or None,
        sort_order=_next_sort_order(db, project_id),
        created_by=created_by,
        row_type=row_type,
        parent_id=parent_id,
        floor_id=floor_id,
    )
    db.add(act)
    db.flush()
    if predecessor_id:
        _set_predecessor(db, project_id, act.id, predecessor_id, lag_days)
    _recalculate(db, project_id)
    db.commit()
    db.refresh(act)
    return _single_dict(db, act)


def _set_predecessor(
    db: Session,
    project_id: int,
    successor_id: int,
    predecessor_id: int | None,
    lag_days: int,
) -> None:
    db.query(PmActivityLink).filter_by(successor_id=successor_id).delete()
    if not predecessor_id:
        return
    pred = db.query(PmActivity).filter_by(id=predecessor_id, project_id=project_id).first()
    if not pred:
        raise HTTPException(400, "Predecessor activity not found on this project")
    if _would_cycle(db, project_id, successor_id, predecessor_id):
        raise HTTPException(400, "That dependency would create a cycle")
    db.add(PmActivityLink(
        project_id=project_id,
        predecessor_id=predecessor_id,
        successor_id=successor_id,
        link_type="FS",
        lag_days=lag_days or 0,
    ))
    db.flush()  # session has autoflush off; _recalculate must see this link


def update_activity(
    db: Session,
    activity_id: int,
    name: str | None = None,
    duration_days: int | None = None,
    start_date: date | str | None = None,
    start_mode: str | None = None,
    predecessor_id: int | None = None,
    lag_days: int | None = None,
    quantity: float | None = None,
    unit: str | None = None,
    clear_predecessor: bool = False,
    clear_quantity: bool = False,
    parent_id: int | None = None,
    clear_parent: bool = False,
    floor_id: int | None = None,
) -> dict:
    act = db.query(PmActivity).filter_by(id=activity_id).first()
    if not act:
        raise HTTPException(404, "Activity not found")
    require_plan_editable(db, act.project_id)
    is_group = act.row_type == "group"
    if clear_parent:
        act.parent_id = None
    elif parent_id is not None:
        _validate_parent(db, act.project_id, act.id, parent_id)
        act.parent_id = parent_id
    if floor_id is not None and not is_group:
        _validate_floor(db, act.project_id, floor_id)
        act.floor_id = floor_id
    if is_group and predecessor_id is not None:
        raise HTTPException(422, "A group cannot have a predecessor")
    if name is not None:
        if not name.strip():
            raise HTTPException(422, "Activity name is required")
        act.name = name.strip()
    if duration_days is not None:
        if duration_days < 0:
            raise HTTPException(422, "Days cannot be negative")
        act.duration_days = duration_days
    if start_date is not None:
        act.start_date = _d(start_date)
        act.start_mode = "manual"
    if start_mode is not None:
        if start_mode not in ("auto", "manual"):
            raise HTTPException(422, "start_mode must be auto or manual")
        act.start_mode = start_mode
    if quantity is not None:
        act.quantity = quantity
    elif clear_quantity:
        act.quantity = None
    if unit is not None:
        act.unit = unit.strip() or None
    if clear_predecessor:
        _set_predecessor(db, act.project_id, act.id, None, 0)
        act.start_mode = "manual"
    elif predecessor_id is not None:
        _set_predecessor(db, act.project_id, act.id, predecessor_id, lag_days or 0)
        act.start_mode = "auto"
    elif lag_days is not None:
        link = db.query(PmActivityLink).filter_by(successor_id=act.id).first()
        if link:
            link.lag_days = lag_days
    act.updated_at = datetime.utcnow()
    db.flush()
    _recalculate(db, act.project_id)
    db.commit()
    db.refresh(act)
    return _single_dict(db, act)


def delete_activity(db: Session, activity_id: int) -> None:
    act = db.query(PmActivity).filter_by(id=activity_id).first()
    if not act:
        raise HTTPException(404, "Activity not found")
    require_plan_editable(db, act.project_id)
    if db.query(PmActivity).filter_by(parent_id=activity_id).first():
        raise HTTPException(409, "Move or delete the rows inside this group first.")
    if db.query(PmActivityLink).filter_by(predecessor_id=activity_id).first():
        raise HTTPException(409, "Other activities depend on this one. Remove those links first.")
    blockers = _delete_blockers(db, {activity_id})
    if blockers:
        raise HTTPException(409, f"Cannot delete {blockers[0]}.")
    db.query(PmActivityLink).filter_by(successor_id=activity_id).delete()
    project_id = act.project_id
    db.delete(act)
    db.flush()
    _recalculate(db, project_id)
    db.commit()


def reorder_activities(db: Session, project_id: int, activity_ids: list[int]) -> dict:
    """Set the order of rows that share one parent (the tree orders siblings only)."""
    require_plan_editable(db, project_id)
    rows = (
        db.query(PmActivity)
        .filter(PmActivity.project_id == project_id, PmActivity.id.in_(activity_ids))
        .all()
    )
    if len({r.parent_id for r in rows}) > 1:
        raise HTTPException(400, "Rows can only be reordered within the same group")
    by_id = {r.id: r for r in rows}
    for order, aid in enumerate(activity_ids):
        if aid in by_id:
            by_id[aid].sort_order = order
    db.commit()
    return get_schedule(db, project_id)


def activity_options(db: Session, project_id: int) -> list[dict]:
    get_project(db, project_id)
    rows = (
        db.query(PmActivity)
        .filter_by(project_id=project_id)
        .order_by(PmActivity.sort_order, PmActivity.id)
        .all()
    )
    return [{"id": a.id, "name": a.name, "code": a.code} for a in rows]
