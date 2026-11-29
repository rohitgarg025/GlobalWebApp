"""The simple BBS screen: what the project's BBS adds up to, and the short list of things a person
must look at before it can be issued ("Needs attention"), each answerable with one action.

Kinds of item:
  estimate   a size or bar group Claude estimated (span scaled from the grid, typical section…)
             → confirm it, or give the right value
  check      an engine check on a row (low-confidence read, inner link width taken as half, …)
             → confirm it (remembered on the member as an accepted_flag fact), or open the member
  missing    members found on the drawings that the BBS can't include yet → upload the drawing
             that normally carries the information
  conflict   two drawings give different values → pick one

Answers are stored as user facts, so they survive re-reading a drawing and every later BBS.
"""
from __future__ import annotations

import hashlib
from collections import defaultdict
from datetime import datetime

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.db.models import AuthUser, BbsBar, BbsDrawing, BbsMember, BbsMemberFact, BbsRun
from app.services.bbs import service
from app.services.bbs.calc import BbsSettings, SpecError, generate
from app.services.bbs.calc.members import ROLE_LABEL

TYPE_PLURAL = {"beam": "beams", "column": "columns", "footing": "footings", "raft": "raft strips",
               "pedestal": "pedestals", "pit": "pits", "slab": "slabs", "wall": "walls",
               "staircase": "staircases", "other": "other members"}
GEO_LABEL = {"clear_span": "clear span", "support_left": "left support width", "support_right": "right support width",
             "width": "width", "depth": "depth", "height": "height", "length": "length", "thickness": "thickness",
             "span_x": "span (x)", "span_y": "span (y)", "beam_depth": "beam depth at top"}
SHEET_LABEL = {"column_schedule": "the column schedule", "column_layout": "the column layout",
               "beam_schedule": "the beam schedule", "beam_elevation": "the beam details",
               "footing_layout": "the foundation layout", "footing_detail": "the foundation details",
               "slab_reinforcement_plan": "the slab reinforcement plan", "staircase_detail": "the staircase details",
               "framing_plan": "the framing plan", "section": "the sections", "general_notes": "the general notes",
               "wall_detail": "the wall details"}
FACT_FLAGS = {"assumed", "low_confidence", "check_confidence"}   # answered by confirming the fact itself


def _key(*parts) -> str:
    return hashlib.sha1("|".join(map(str, parts)).encode()).hexdigest()[:12]


def accepted_flags(facts: list[BbsMemberFact]) -> set[tuple[str, str]]:
    return {((f.value_json or {}).get("code"), (f.value_json or {}).get("message"))
            for f in facts if f.fact_type == "accepted_flag" and f.status == "active"}


def mark_accepted(rows, accepted: set[tuple[str, str]], who: str | None = None) -> None:
    """Engine flags a person already confirmed on this member stay resolved in every new BBS."""
    for r in rows:
        for f in r.flags:
            if (f["code"], f["message"]) in accepted and not f.get("resolved"):
                f["resolved"] = {"by": who, "at": datetime.utcnow().isoformat(), "reason_code": "confirmed",
                                 "note": "confirmed on the BBS screen"}


def _open(flags: list[dict]) -> list[dict]:
    return [f for f in flags if f.get("severity") != "info" and not f.get("resolved")]


def _collect(db: Session, members: list[BbsMember], settings) -> dict:
    """Engine rows for the members' current specs: totals, per-member weight, and what needs a look.
    `settings` is one BbsSettings, or a function giving each member's (its drawing's specs)."""
    by_dia: dict[int, float] = defaultdict(float)
    by_type: dict[str, float] = defaultdict(float)
    items: list[dict] = []
    rows_out: list[dict] = []
    ready = 0
    for m in service._order(members):
        facts = service._active_facts(db, m.id)
        base = {"member_id": m.id, "member_code": m.member_code, "member_type": m.member_type,
                "floor_level": m.floor_level}
        row = {"id": m.id, "member_code": m.member_code, "member_type": m.member_type,
               "floor_level": m.floor_level, "count": m.count, "status": m.status, "weight_kg": None, "bars": 0}
        rows_out.append(row)
        if m.status == "conflict":
            items += _conflicts(db, m, facts, base)
            continue
        if m.status != "ready":
            continue
        spec = service.member_spec(m, facts)
        try:
            rows = generate([spec], settings(m) if callable(settings) else settings)
        except SpecError as e:
            row["status"], row["problem"] = "partial", str(e)
            continue
        ready += 1
        mark_accepted(rows, accepted_flags(facts))
        row["weight_kg"] = round(sum(r.weight_kg for r in rows), 1)
        row["bars"] = len(rows)
        for r in rows:
            by_dia[r.dia_mm] += r.weight_kg
            by_type[m.member_type] += r.weight_kg
        # estimated sizes: one item per size
        for k, basis in spec.assumptions.items():
            items.append({**base, "id": _key(m.id, "geo", k), "kind": "estimate",
                          "text": f"{m.member_code}: {GEO_LABEL.get(k, k.replace('_', ' '))} taken as "
                                  f"{spec.geometry.get(k, 0):g} mm",
                          "detail": basis, "action": {"kind": "geometry", "key": k, "value": spec.geometry.get(k)},
                          "can_change": True})
        # estimated groups and other checks: one item per (fact or flag) on this member
        seen: set = set()
        for r in rows:
            for f in _open(r.flags):
                if f["code"] == "assumed_geometry":
                    continue   # listed per size above
                if f["code"] in FACT_FLAGS and r.source_fact_id:
                    key = ("fact", r.source_fact_id)   # one item per value, however many checks it has
                    action = {"kind": "fact", "fact_id": r.source_fact_id}
                else:
                    key = ("flag", f["code"], f["message"])
                    action = {"kind": "flag", "code": f["code"], "message": f["message"]}
                if key in seen:
                    continue
                seen.add(key)
                what = r.description or ROLE_LABEL.get(r.role, r.role)
                if f["code"] == "assumed":
                    text = f"{m.member_code}: {what} ({r.dia_mm} mm) was estimated"
                    detail = f["message"].replace("Estimated, not read from the drawing: ", "")
                else:
                    text = f"{m.member_code}: {what} ({r.dia_mm} mm) — {f['message']}"
                    detail = ""
                items.append({**base, "id": _key(m.id, *key), "kind": "estimate" if f["code"] == "assumed" else "check",
                              "severity": f.get("severity"), "text": text, "detail": detail, "action": action,
                              "can_confirm": f.get("severity") != "error", "can_change": False})
    items += _missing(members)
    order = {"conflict": 0, "estimate": 1, "check": 2, "missing": 3}
    items.sort(key=lambda i: order[i["kind"]])
    return {
        "totals": {"weight_kg": round(sum(by_dia.values()), 1),
                   "by_dia": {str(d): round(w, 1) for d, w in sorted(by_dia.items())},
                   "by_type": {t: round(w, 1) for t, w in sorted(by_type.items(), key=lambda x: -x[1])},
                   "members_ready": ready, "members_total": len(members)},
        "attention": items,
        "to_check": sum(1 for i in items if i["kind"] in ("estimate", "check", "conflict")),
        "members": rows_out,
    }


def _issued(db: Session, run: BbsRun | None) -> dict | None:
    if run is None:
        return None
    names = service._user_names(db, [run.approved_by_id])
    return {"run_id": run.id, "revision": run.revision, "approved_by": names.get(run.approved_by_id),
            "approved_at": service._iso(run.approved_at)}


PROJECT_TITLE = "All drawings"


def _project_specs(db: Session, project_id: int, members: list[BbsMember]):
    """Each member is calculated with the specs of the drawing that describes it (the latest one
    if several do). Returns (settings for a member, the specs list for the combined BBS)."""
    from app.services.bbs.specs import drawing_specs

    drawings_by_id = {d.id: d for d in db.query(BbsDrawing).filter_by(project_id=project_id, status="done")}
    source: dict[int, int] = {}
    for mid, did in db.query(BbsMemberFact.member_id, BbsMemberFact.source_drawing_id).filter(
            BbsMemberFact.member_id.in_([m.id for m in members]),
            BbsMemberFact.status.in_(("active", "conflict")), BbsMemberFact.source_drawing_id.isnot(None)):
        if did in drawings_by_id:
            source[mid] = max(source.get(mid, 0), did)
    per_drawing: dict[int, tuple] = {}
    for did in set(source.values()):
        types = {m.member_type for m in members if source.get(m.id) == did}
        per_drawing[did] = drawing_specs(db, drawings_by_id[did], types)
    default = BbsSettings()

    def settings_for(m: BbsMember) -> BbsSettings:
        did = source.get(m.id)
        return per_drawing[did][0] if did in per_drawing else default

    # one line per distinct spec, naming the drawings it applies to
    merged: dict[tuple, dict] = {}
    for did, (_, specs) in sorted(per_drawing.items()):
        for sp in specs:
            k = (sp["item"], sp["value"], sp["source"])
            row = merged.setdefault(k, {**sp, "drawings": []})
            row["drawings"].append(drawings_by_id[did].filename)
    specs = []
    for row in merged.values():
        if row["source"] != "standard" and len(per_drawing) > 1:
            row["basis"] = (row["basis"] + " — " if row["basis"] else "") + "for " + ", ".join(row["drawings"])
        specs.append({k: v for k, v in row.items() if k != "drawings"})
    return settings_for, specs


def project_result(db: Session, project_id: int) -> dict:
    """All the project's drawings together: one BBS."""
    service.project(db, project_id)
    members = db.query(BbsMember).filter_by(project_id=project_id).all()
    settings_for, specs = _project_specs(db, project_id, members)
    out = _collect(db, members, settings_for)
    issued = (db.query(BbsRun).filter_by(project_id=project_id, title=PROJECT_TITLE, source_drawing_id=None,
                                         status="approved").order_by(BbsRun.id.desc()).first())
    n = db.query(BbsDrawing).filter_by(project_id=project_id, status="done").count()
    busy = db.query(BbsDrawing).filter(BbsDrawing.project_id == project_id,
                                       BbsDrawing.status.notin_(("done", "failed"))).count()
    return {"project_id": project_id, "filename": f"all {n} drawings", "drawings": n, "drawings_busy": busy,
            "specs": specs, **out, "issued": _issued(db, issued)}


def project_bbs(db: Session, project_id: int, user: AuthUser) -> tuple[BbsRun | None, list[dict], list[dict]]:
    """A fresh draft of the combined BBS, the members it can't include, and the specs used."""
    service.project(db, project_id, write=True)
    for old in db.query(BbsRun).filter_by(project_id=project_id, title=PROJECT_TITLE, source_drawing_id=None,
                                          status="draft"):
        db.query(BbsBar).filter_by(run_id=old.id).delete()
        db.delete(old)
    db.flush()
    members = db.query(BbsMember).filter_by(project_id=project_id).all()
    for m in members:
        service.refresh_status(db, m)
    settings_for, specs = _project_specs(db, project_id, members)
    ready = [m for m in members if m.status == "ready"]
    skipped: list[str] = []
    run = service._build_run(db, project_id, ready, PROJECT_TITLE, user.id, None, skipped,
                             settings_for=settings_for) if ready else None
    waiting = _waiting(members, skipped)
    db.commit()
    return run, waiting, specs


def issue_project(db: Session, project_id: int, user: AuthUser) -> dict:
    run, _, _ = project_bbs(db, project_id, user)
    if run is None:
        raise HTTPException(409, "No member is complete yet.")
    _approve(db, run, db.query(BbsRun).filter_by(project_id=project_id, title=PROJECT_TITLE, source_drawing_id=None,
                                                 status="approved").all(), user)
    return project_result(db, project_id)


def run_specs(db: Session, run: BbsRun) -> list[dict]:
    """The specs a stored BBS was calculated with (for its Excel file)."""
    from app.services.bbs.specs import drawing_specs

    if run.source_drawing_id:
        d = db.get(BbsDrawing, run.source_drawing_id)
        return drawing_specs(db, d, {m.get("member_type") for m in run.member_specs_json or []})[1] if d else []
    members = db.query(BbsMember).filter(BbsMember.id.in_(run.member_ids_json or [])).all()
    return _project_specs(db, run.project_id, members)[1]


def _waiting(members: list[BbsMember], skipped: list[str]) -> list[dict]:
    failed = {x.split(":")[0] for x in skipped}
    return [{"member_code": m.member_code, "member_type": m.member_type, "floor_level": m.floor_level,
             "status": m.status if m.member_code not in failed else "partial",
             "missing": m.missing_json or [{"needs": x.split(":", 1)[1].strip(), "typical_sheet_types": []}
                                           for x in skipped if x.split(":")[0] == m.member_code]}
            for m in service._order([m for m in members if m.status != "ready" or m.member_code in failed])]


def _approve(db: Session, run: BbsRun, previous: list[BbsRun], user: AuthUser) -> None:
    """Lock a fresh draft as the next issued revision; the earlier issued one is superseded."""
    run.revision = max([r.revision for r in previous] + [0]) + 1
    for r in previous:
        r.status = "superseded"
    db.flush()
    try:
        service.approve_run(db, run.id, user)
    except HTTPException:
        db.rollback()
        raise HTTPException(409, "Some rows still need checking — answer the assumptions first.")


def drawing_result(db: Session, drawing_id: int) -> dict:
    """What one drawing gives: its specs (read, from another drawing, or IS default), its BBS totals,
    the members, the assumptions made and the details missing."""
    from app.services.bbs.specs import drawing_specs

    d = db.get(BbsDrawing, drawing_id)
    if d is None:
        raise HTTPException(404, "Drawing not found")
    service.project(db, d.project_id)
    ids = service.drawing_member_ids(db, d.id)
    members = db.query(BbsMember).filter(BbsMember.id.in_(set(ids))).all() if ids else []
    settings, specs = drawing_specs(db, d, {m.member_type for m in members})
    out = _collect(db, members, settings)
    issued = (db.query(BbsRun).filter_by(source_drawing_id=d.id, status="approved")
              .order_by(BbsRun.id.desc()).first())
    return {"drawing_id": d.id, "filename": d.filename, "status": d.status, "specs": specs, **out,
            "issued": _issued(db, issued)}


def drawing_bbs(db: Session, drawing_id: int, user: AuthUser) -> tuple[BbsRun | None, list[dict], list[dict]]:
    """A fresh draft of the drawing's BBS (its members, its specs), the members it can't include,
    and the specs used."""
    from app.services.bbs.specs import drawing_specs

    d = db.get(BbsDrawing, drawing_id)
    if d is None:
        raise HTTPException(404, "Drawing not found")
    service.project(db, d.project_id, write=True)
    ids = service.drawing_member_ids(db, d.id)
    members = db.query(BbsMember).filter(BbsMember.id.in_(set(ids))).all() if ids else []
    for m in members:
        service.refresh_status(db, m)
    res = service.auto_run(db, d.id, d.project_id, d.filename, ids, user.id)
    _, specs = drawing_specs(db, d, {m.member_type for m in members})
    waiting = _waiting(members, res["skipped"])
    db.commit()
    run = db.get(BbsRun, res["run_id"]) if res["run_id"] else None
    return run, waiting, specs


def issue_drawing(db: Session, drawing_id: int, user: AuthUser) -> dict:
    """Approve the drawing's BBS as it stands: locked as the drawing's next issued revision."""
    run, _, _ = drawing_bbs(db, drawing_id, user)
    if run is None:
        raise HTTPException(409, "No member on this drawing is complete yet.")
    _approve(db, run, db.query(BbsRun).filter_by(source_drawing_id=drawing_id, status="approved").all(), user)
    return drawing_result(db, drawing_id)


def _missing(members: list[BbsMember]) -> list[dict]:
    """Members that can't be scheduled yet, grouped by what they wait for."""
    groups: dict[tuple, list[BbsMember]] = defaultdict(list)
    sheets: dict[tuple, set] = defaultdict(set)
    for m in members:
        if m.status not in ("partial", "not_detectable"):
            continue
        # what the drawing reading said is missing reads better than the generic requirement
        miss = sorted(m.missing_json or [], key=lambda x: x.get("fact_type") != "missing_info")
        needs = (miss[0].get("needs") if miss else None) or "sizes and bars"
        k = (m.member_type, needs)
        groups[k].append(m)
        for x in miss:
            sheets[k] |= set(x.get("typical_sheet_types") or [])
    out = []
    for (mtype, needs), ms in sorted(groups.items(), key=lambda g: -len(g[1])):
        codes = sorted(m.member_code for m in ms)
        where = [SHEET_LABEL.get(s, s.replace("_", " ")) for s in sorted(sheets[(mtype, needs)])]
        n = len(ms)
        out.append({"id": _key("missing", mtype, needs), "kind": "missing", "member_type": mtype,
                    "member_ids": [m.id for m in ms], "member_codes": codes,
                    "text": f"{n} {TYPE_PLURAL.get(mtype, mtype) if n != 1 else mtype} not in the BBS yet: {needs}",
                    "detail": ", ".join(codes[:30]) + (" …" if n > 30 else ""),
                    "where": ("Usually on " + " or ".join(where[:3])) if where else "",
                    "action": {"kind": "upload"}})
    return out


def _conflicts(db: Session, m: BbsMember, facts: list[BbsMemberFact], base: dict) -> list[dict]:
    names = {d.id: d.filename for d in db.query(BbsDrawing).filter(
        BbsDrawing.id.in_({f.source_drawing_id for f in facts if f.source_drawing_id}))}
    out = []
    per_key: dict[str, dict] = defaultdict(dict)
    for f in facts:
        if f.status == "conflict" and f.fact_type == "geometry":
            for k, v in (f.value_json or {}).items():
                per_key[k].setdefault(v, names.get(f.source_drawing_id, "a drawing"))
    for k, vals in per_key.items():
        if len(vals) > 1:
            out.append({**base, "id": _key(m.id, "conflict", k), "kind": "conflict",
                        "text": f"{m.member_code}: drawings give different {GEO_LABEL.get(k, k.replace('_', ' '))}",
                        "detail": "", "options": [{"label": f"{v:g} mm ({src})",
                                                   "choice": {"kind": "geometry", "key": k, "value": v}}
                                                  for v, src in vals.items()]})
    per_role: dict[tuple, dict] = defaultdict(lambda: defaultdict(list))
    for f in facts:
        if f.status == "conflict" and f.fact_type != "geometry" and f.fact_type not in service.NON_GROUP_FACTS:
            per_role[(f.fact_type, (f.value_json or {}).get("role"))][f.source_drawing_id].append(f)
    for (ft, role), per_d in per_role.items():
        if len(per_d) > 1:
            opts = []
            for did, fs in per_d.items():
                desc = " + ".join(_group_text(f.value_json) for f in fs)
                opts.append({"label": f"{desc} ({names.get(did, 'entered by hand')})",
                             "choice": {"kind": "group", "fact_type": ft, "role": role, "drawing_id": did}})
            out.append({**base, "id": _key(m.id, "conflict", ft, role), "kind": "conflict",
                        "text": f"{m.member_code}: drawings detail the {ROLE_LABEL.get(role, role)} bars differently",
                        "detail": "", "options": opts})
    if not out:
        out.append({**base, "id": _key(m.id, "conflict"), "kind": "conflict",
                    "text": f"{m.member_code}: drawings disagree", "detail": "Open the member to choose.",
                    "options": []})
    return out


def _group_text(v: dict) -> str:
    v = v or {}
    if v.get("nos"):
        return f"{v['nos']}-{v.get('dia')}Φ"
    if v.get("spacing_mm"):
        return f"{v.get('dia')}Φ@{v['spacing_mm']:g}"
    return f"{v.get('dia')}Φ"


# ─── answers ───────────────────────────────────────────────────────────────


def _user_fact(db: Session, m: BbsMember, fact_type: str, value, user: AuthUser, src: BbsMemberFact | None = None):
    db.add(BbsMemberFact(member_id=m.id, fact_type=fact_type, value_json=value, extractor="user", confidence=1.0,
                         source_drawing_id=src.source_drawing_id if src else None,
                         source_sheet_id=src.source_sheet_id if src else None,
                         source_handles_json=src.source_handles_json if src else None, created_by_id=user.id))


def confirm(db: Session, member_id: int, body: dict, user: AuthUser) -> dict:
    """Confirm an estimate or check as right, or give the right value."""
    m = service.get_member(db, member_id)
    service.project(db, m.project_id, write=True)
    kind = body.get("kind")
    if kind == "geometry":
        key = body.get("key")
        value = body.get("value")
        if not isinstance(key, str) or not isinstance(value, (int, float)) or value < 0:
            raise HTTPException(422, "Give the size in mm.")
        old = service.member_spec(m, service._active_facts(db, m.id)).geometry.get(key)
        _user_fact(db, m, "geometry", {key: value}, user)
        service._correction(db, m.project_id, user, "fact", m.id, key, old, value,
                            "confirmed" if value == old else "missing_on_drawing", body.get("note"), None)
    elif kind == "fact":
        f = db.get(BbsMemberFact, body.get("fact_id"))
        if f is None or f.member_id != m.id or f.status == "superseded":
            raise HTTPException(404, "That value has changed since the list was loaded — reload it.")
        value = {k: v for k, v in (f.value_json or {}).items() if k != "assumed"}
        value.update(body.get("changes") or {})
        f.status = "superseded"
        _user_fact(db, m, f.fact_type, value, user, f)
        service._correction(db, m.project_id, user, "fact", f.id, f.fact_type, f.value_json, value, "confirmed",
                            body.get("note"), f.source_drawing_id)
    elif kind == "flag":
        code, message = body.get("code"), body.get("message")
        if not code or not message:
            raise HTTPException(422, "Which check is being confirmed?")
        _user_fact(db, m, "accepted_flag", {"code": code, "message": message}, user)
        service._correction(db, m.project_id, user, "flag", m.id, code, message, "accepted", "confirmed",
                            body.get("note"), None)
    else:
        raise HTTPException(422, "Unknown answer.")
    db.flush()
    service.refresh_status(db, m)
    db.commit()
    return {"ok": True}


def choose(db: Session, member_id: int, body: dict, user: AuthUser) -> dict:
    """Pick which drawing is right where two disagree."""
    m = service.get_member(db, member_id)
    service.project(db, m.project_id, write=True)
    if body.get("kind") == "geometry":
        return confirm(db, member_id, {"kind": "geometry", "key": body.get("key"), "value": body.get("value"),
                                       "note": "chosen between drawings"}, user)
    if body.get("kind") != "group":
        raise HTTPException(422, "Unknown choice.")
    keep = body.get("drawing_id")
    for f in service._active_facts(db, m.id):
        if (f.fact_type, (f.value_json or {}).get("role")) == (body.get("fact_type"), body.get("role")) \
                and f.source_drawing_id != keep and f.extractor != "user":
            f.status = "superseded"
    service._correction(db, m.project_id, user, "fact", m.id, body.get("role") or "", None, keep, "chosen",
                        "kept the drawing chosen on the BBS screen", None)
    db.flush()
    service.refresh_status(db, m)
    db.commit()
    return {"ok": True}
