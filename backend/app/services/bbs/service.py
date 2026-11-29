"""BBS module: members and their facts, BBS runs, approval.

The calculation itself is in `calc/` (pure). This module only loads what the engine needs
from the database, stores what it returns, and records every engineer correction.
"""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.db.models import (
    AuthUser, BbsBar, BbsCorrection, BbsDrawing, BbsMember, BbsMemberFact, BbsRequirement, BbsRun, Project,
)
from app.services.bbs.calc import (
    ENGINE_VERSION, BarRow, BbsSettings, MemberSpec, RebarGroup, SpecError, generate, get_shape, totals,
)

REASON_CODES = {
    "misread": "Drawing was read wrongly",
    "missing_on_drawing": "Not shown on the drawing",
    "drawing_revised": "Drawing has been revised",
    "detailing_practice": "Company detailing practice",
    "site_condition": "Site condition",
    "rounding": "Rounding / arithmetic",
    "confirmed": "Checked and confirmed as right",
    "chosen": "Chosen where drawings disagree",
    "other": "Other (explain in the note)",
}

SHEET_TYPES = (
    "framing_plan", "beam_schedule", "beam_elevation", "column_layout", "column_schedule",
    "footing_layout", "footing_detail", "slab_reinforcement_plan", "staircase_detail", "wall_detail",
    "section", "general_notes", "unknown",
)

# reinforcement group role → fact type (matches the seeded bbs_requirements)
ROLE_FACT = {
    ("beam", "top"): "rebar_top", ("beam", "bottom"): "rebar_bottom", ("beam", "stirrup"): "stirrups",
    ("beam", "extra_top_left"): "extra_bars", ("beam", "extra_top_right"): "extra_bars",
    ("beam", "extra_bottom"): "extra_bars", ("beam", "side_face"): "extra_bars",
    ("column", "vertical"): "verticals", ("column", "tie"): "ties",
    ("footing", "bottom_x"): "mesh_bottom", ("footing", "bottom_y"): "mesh_bottom",
    ("footing", "top_x"): "mesh_top", ("footing", "top_y"): "mesh_top",
    ("raft", "bottom_x"): "mesh_bottom", ("raft", "bottom_y"): "mesh_bottom",
    ("raft", "top_x"): "mesh_top", ("raft", "top_y"): "mesh_top",
    ("slab", "bottom_x"): "mesh_bottom", ("slab", "bottom_y"): "mesh_bottom",
    ("slab", "top_x"): "mesh_top", ("slab", "top_y"): "mesh_top",
}
MANUAL_FACT_TYPES = {"geometry", "custom_bars", *ROLE_FACT.values()}
# facts that aren't bar groups: what a drawing says is missing, links to other drawings
NON_GROUP_FACTS = {"footing_link", "missing_info", "geometry_assumed", "accepted_flag"}
# a group's identity for merging and conflicts: its values, not its wording or confidence
_GROUP_NOISE = {"description", "mark", "assumed", "confidence", "source_fact_id"}


def fact_type_for(member_type: str, role: str) -> str:
    return ROLE_FACT.get((member_type, role), "custom_bars")


def _who(u: AuthUser | None) -> str | None:
    return (u.display_name or u.email) if u else None


def _iso(d: datetime | None) -> str | None:
    return d.isoformat() if d else None


def _user_names(db: Session, ids) -> dict[int, str]:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    return {u.id: _who(u) for u in db.query(AuthUser).filter(AuthUser.id.in_(ids))}


# ─── projects & access ────────────────────────────────────────────────────


def project(db: Session, project_id: int, write: bool = False) -> Project:
    """Every BBS record belongs to a project; the role check is done by the router."""
    p = db.get(Project, project_id)
    if not p:
        raise HTTPException(404, "Project not found")
    if write and p.status != "active":
        raise HTTPException(409, "This project is archived; its BBS is read-only.")
    return p


# ─── settings ──────────────────────────────────────────────────────────────


_COLUMNS = {"concrete_grade", "steel_grade", "cover_mm", "lap_rule", "hooks", "bend_deductions_d",
            "code_edition", "stock_length_mm", "rounding_mm"}


# ─── consultants ───────────────────────────────────────────────────────────


# ─── members & facts ───────────────────────────────────────────────────────


def _active_facts(db: Session, member_id: int) -> list[BbsMemberFact]:
    return (db.query(BbsMemberFact).filter(BbsMemberFact.member_id == member_id,
                                           BbsMemberFact.status.in_(("active", "conflict")))
            .order_by(BbsMemberFact.id).all())


def _fact_dict(f: BbsMemberFact) -> dict:
    return {"id": f.id, "fact_type": f.fact_type, "value": f.value_json, "status": f.status,
            "confidence": f.confidence, "extractor": f.extractor, "extractor_version": f.extractor_version,
            "source_drawing_id": f.source_drawing_id, "source_sheet_id": f.source_sheet_id,
            "source_handles": f.source_handles_json, "created_at": _iso(f.created_at)}


def _gkey(f: BbsMemberFact) -> str:
    return json.dumps({k: v for k, v in (f.value_json or {}).items() if k not in _GROUP_NOISE}, sort_keys=True)


def _is_assumed(f: BbsMemberFact) -> bool:
    return f.fact_type == "geometry_assumed" or bool((f.value_json or {}).get("assumed"))


def _merged_groups(facts: list[BbsMemberFact]) -> list[BbsMemberFact]:
    """The bar groups that make up a member. The same group read from two parts or two drawings
    counts once (as many times as any one source shows it); an estimated group is used only when
    nothing was read for that role; your own entries win over read ones."""
    groups = [f for f in facts if f.status == "active" and f.fact_type not in NON_GROUP_FACTS
              and f.fact_type != "geometry"]
    read_roles = {(f.fact_type, (f.value_json or {}).get("role")) for f in groups if not _is_assumed(f)}
    groups = [f for f in groups if not _is_assumed(f)
              or (f.fact_type, (f.value_json or {}).get("role")) not in read_roles]
    order: dict[str, list[BbsMemberFact]] = {}
    per_source: dict[str, dict] = defaultdict(lambda: defaultdict(int))
    for f in groups:
        k = _gkey(f)
        order.setdefault(k, []).append(f)
        per_source[k][(f.source_drawing_id, f.extractor == "user")] += 1
    out = []
    for k, fs in order.items():
        n = max(per_source[k].values())
        fs = sorted(fs, key=lambda f: (f.extractor != "user", -(f.confidence or 0), f.id))[:n]
        out += sorted(fs, key=lambda f: f.id)
    return sorted(out, key=lambda f: f.id)


def member_spec(m: BbsMember, facts: list[BbsMemberFact]) -> MemberSpec:
    """Canonical engine input from a member's active facts."""
    geometry: dict = {}
    assumptions: dict[str, str] = {}
    for f in facts:   # estimated sizes first; anything read or entered replaces them
        if f.status == "active" and f.fact_type == "geometry_assumed":
            for k, v in ((f.value_json or {}).get("values") or {}).items():
                geometry[k] = v
                assumptions[k] = ((f.value_json or {}).get("basis") or {}).get(k) or "estimated"
    # then what drawings give, then what a person entered or confirmed
    for f in sorted((f for f in facts if f.status == "active" and f.fact_type == "geometry"),
                    key=lambda f: (f.extractor == "user", f.id)):
        geometry.update(f.value_json or {})
        for k in f.value_json or {}:
            assumptions.pop(k, None)
    groups = [RebarGroup(**{**f.value_json, "confidence": f.confidence, "source_fact_id": f.id})
              for f in _merged_groups(facts)]
    return MemberSpec(member_type=m.member_type, member_code=m.member_code, floor_level=m.floor_level,
                      count=m.count, geometry=geometry, groups=groups, assumptions=assumptions)


def _fact_key(f: BbsMemberFact) -> tuple:
    if f.fact_type in ("geometry", "geometry_assumed"):
        return (f.fact_type,)
    return (f.fact_type, (f.value_json or {}).get("role"))


def _conflicts(facts: list[BbsMemberFact]) -> list[BbsMemberFact]:
    """Facts that disagree: a size given two different values, or a bar group that two drawings
    detail differently. Estimates never conflict; parts of one drawing are merged, not compared."""
    out: list[BbsMemberFact] = []
    by_size: dict[str, dict] = defaultdict(dict)
    settled = {k for f in facts if f.fact_type == "geometry" and f.extractor == "user" for k in f.value_json or {}}
    for f in facts:
        if f.fact_type == "geometry" and f.extractor != "user":
            for k, v in (f.value_json or {}).items():
                if k not in settled:   # a person's value wins; drawings no longer compete
                    by_size[k].setdefault(json.dumps(v), []).append(f)
    for vals in by_size.values():
        if len(vals) > 1:
            out += [f for fs in vals.values() for f in fs]
    by_role: dict[tuple, dict] = defaultdict(lambda: defaultdict(list))
    for f in facts:
        if f.fact_type in NON_GROUP_FACTS or f.fact_type == "geometry" or _is_assumed(f):
            continue
        by_role[_fact_key(f)][f.source_drawing_id].append(f)
    for per_drawing in by_role.values():
        shapes = {json.dumps(sorted(_gkey(f) for f in fs)) for fs in per_drawing.values()}
        if len(shapes) > 1:
            out += [f for fs in per_drawing.values() for f in fs]
    return list({f.id: f for f in out}.values())


def refresh_status(db: Session, m: BbsMember) -> None:
    """Ready / partial / not detectable / conflict from the facts against the recipe."""
    facts = _active_facts(db, m.id)
    for f in facts:   # re-evaluated from scratch each time
        if f.status == "conflict":
            f.status = "active"
    conflicts = _conflicts(facts)
    for f in conflicts:
        f.status = "conflict"
    present = {f.fact_type for f in facts}
    if "geometry_assumed" in present:
        present.add("geometry")
    reqs = db.query(BbsRequirement).filter_by(member_type=m.member_type, required=True).all()
    if m.source == "manual":
        reqs = [r for r in reqs if r.fact_type in MANUAL_FACT_TYPES]
    missing = [{"fact_type": r.fact_type, "needs": r.description,
                "typical_sheet_types": r.typical_sheet_types_json}
               for r in reqs if r.fact_type not in present]
    # what a drawing said is missing stays open until a later drawing tells more about the member
    for f in facts:
        if f.fact_type != "missing_info":
            continue
        later = any(x.id > f.id and x.fact_type != "missing_info" and x.source_drawing_id != f.source_drawing_id
                    for x in facts)
        if not later:
            missing.append({"fact_type": "missing_info", "needs": f.value_json.get("needs"),
                            "typical_sheet_types": f.value_json.get("typical_sheet_types") or []})
    m.missing_json = missing
    if conflicts:
        m.status = "conflict"
    elif "geometry" not in present and not (present & {"custom_bars"}):
        m.status = "not_detectable"
    elif missing:
        m.status = "partial"
    else:
        try:
            member_spec(m, facts).check()
            m.status = "ready"
        except SpecError:
            m.status = "partial"
    m.updated_at = datetime.utcnow()


def member_dict(db: Session, m: BbsMember, full: bool = False) -> dict:
    d = {"id": m.id, "project_id": m.project_id, "member_type": m.member_type, "member_code": m.member_code,
         "floor_level": m.floor_level, "count": m.count, "source": m.source, "status": m.status,
         "missing": m.missing_json or [], "updated_at": _iso(m.updated_at)}
    if full:
        facts = _active_facts(db, m.id)
        d["facts"] = [_fact_dict(f) for f in facts]
        try:
            d["spec"] = member_spec(m, facts).model_dump(exclude_none=True)
        except ValidationError:
            d["spec"] = None
    return d


def get_member(db: Session, member_id: int) -> BbsMember:
    m = db.get(BbsMember, member_id)
    if not m:
        raise HTTPException(404, "Member not found")
    return m


def _correction(db: Session, project_id: int, user: AuthUser, target_type: str, target_id: int, field: str,
                before, after, reason_code: str, note: str | None, drawing_id: int | None = None) -> None:
    if reason_code not in REASON_CODES:
        raise HTTPException(422, f"Choose a reason: {', '.join(REASON_CODES)}")
    if reason_code == "other" and not (note or "").strip():
        raise HTTPException(422, "Explain the reason in the note.")
    db.add(BbsCorrection(project_id=project_id, target_type=target_type, target_id=target_id, field=field,
                         before_json=before, after_json=after, reason_code=reason_code, note=note,
                         drawing_id=drawing_id, user_id=user.id))


def correct_fact(db: Session, fact_id: int, value, reason_code: str, note: str | None, user: AuthUser) -> dict:
    """Replace a fact's value; the old value is kept (superseded) and the edit logged."""
    f = db.get(BbsMemberFact, fact_id)
    if not f or f.status == "superseded":
        raise HTTPException(404, "Fact not found")
    m = get_member(db, f.member_id)
    project(db, m.project_id, write=True)
    if f.fact_type != "geometry":
        try:
            RebarGroup(**value)
        except (ValidationError, TypeError) as e:
            raise HTTPException(422, f"Invalid bar group: {e}")
    _correction(db, m.project_id, user, "fact", f.id, f.fact_type, f.value_json, value, reason_code, note,
                f.source_drawing_id)
    siblings = [x for x in _active_facts(db, m.id) if _fact_key(x) == _fact_key(f)]
    for x in siblings:
        x.status = "superseded"
    db.add(BbsMemberFact(member_id=m.id, fact_type=f.fact_type, value_json=value, extractor="user",
                         confidence=1.0, source_drawing_id=f.source_drawing_id, source_sheet_id=f.source_sheet_id,
                         source_handles_json=f.source_handles_json, created_by_id=user.id))
    db.flush()
    refresh_status(db, m)
    db.commit()
    return member_dict(db, m, full=True)


def resolve_conflict(db: Session, member_id: int, fact_id: int | None, value, reason_code: str,
                     note: str | None, user: AuthUser) -> dict:
    """Engineer picks one of the conflicting facts (fact_id) or enters the right value."""
    m = get_member(db, member_id)
    project(db, m.project_id, write=True)
    conflicting = [f for f in _active_facts(db, m.id) if f.status == "conflict"]
    if not conflicting:
        raise HTTPException(409, "This member has no conflict to resolve.")
    chosen = next((f for f in conflicting if f.id == fact_id), None) if fact_id else None
    if fact_id and not chosen:
        raise HTTPException(422, "Pick one of the conflicting values.")
    group = [f for f in conflicting if _fact_key(f) == _fact_key(chosen or conflicting[0])]
    new_value = chosen.value_json if chosen else value
    if new_value is None:
        raise HTTPException(422, "Pick a value or enter the correct one.")
    _correction(db, m.project_id, user, "fact", group[0].id, group[0].fact_type,
                [f.value_json for f in group], new_value, reason_code, note, group[0].source_drawing_id)
    for f in group:
        f.status = "superseded"
    src = chosen or group[0]
    db.add(BbsMemberFact(member_id=m.id, fact_type=src.fact_type, value_json=new_value, extractor="user",
                         confidence=1.0, source_drawing_id=src.source_drawing_id,
                         source_sheet_id=src.source_sheet_id, source_handles_json=src.source_handles_json,
                         created_by_id=user.id))
    db.flush()
    refresh_status(db, m)
    db.commit()
    return member_dict(db, m, full=True)


# ─── availability ──────────────────────────────────────────────────────────


# ─── runs ──────────────────────────────────────────────────────────────────


def _bar_from_row(run_id: int, member_id: int | None, k: int, r: BarRow) -> BbsBar:
    return BbsBar(run_id=run_id, member_id=member_id, sort_order=k, bar_mark=r.bar_mark,
                  member_code=r.member_code, member_type=r.member_type, floor_level=r.floor_level, role=r.role,
                  description=r.description, shape_key=r.shape_key, shape_code=r.shape_code, params_json=r.params,
                  dia_mm=r.dia_mm, nos_per_member=r.nos_per_member, members=r.members, nos=r.nos, laps=r.laps,
                  pieces_json=r.pieces_mm, cut_length_mm=r.cut_length_mm, total_length_m=r.total_length_m,
                  weight_kg=r.weight_kg, confidence=r.confidence, source_fact_id=r.source_fact_id,
                  flags_json=r.flags, trace_json=r.trace)


def _bar_plain(b: BbsBar) -> dict:
    return {"member_code": b.member_code, "member_type": b.member_type, "floor_level": b.floor_level,
            "dia_mm": b.dia_mm, "total_length_m": b.total_length_m, "weight_kg": b.weight_kg}


def open_flags(flags: list[dict]) -> list[dict]:
    return [f for f in flags or [] if f.get("severity") != "info" and not f.get("resolved")]


def _update_totals(db: Session, run: BbsRun) -> None:
    bars = db.query(BbsBar).filter_by(run_id=run.id).all()
    run.totals_json = totals([_bar_plain(b) for b in bars])


def _order(members: list[BbsMember]) -> list[BbsMember]:
    return sorted(members, key=lambda m: ({"footing": 0, "raft": 0, "pedestal": 1, "pit": 1, "column": 2, "wall": 2,
                                           "beam": 3, "slab": 4, "staircase": 5}.get(m.member_type, 9),
                                          m.floor_level, m.member_code))


def _build_run(db: Session, project_id: int, members: list[BbsMember], title: str | None, user_id: int | None,
               source_drawing_id: int | None = None, skip_errors: list[str] | None = None,
               settings: BbsSettings | None = None, settings_for=None) -> BbsRun | None:
    """Engine rows for the members, saved as a draft run. With skip_errors, a member the engine
    can't detail is left out (and named there) instead of failing the whole run."""
    settings = settings or BbsSettings()   # settings_for(member) overrides it per member
    done: list[tuple[BbsMember, MemberSpec, list]] = []
    from app.services.bbs.attention import accepted_flags, mark_accepted

    who = _user_names(db, [user_id]).get(user_id) if user_id else None
    for m in _order(members):
        facts = _active_facts(db, m.id)
        spec = member_spec(m, facts)
        try:
            rows = generate([spec], settings_for(m) if settings_for else settings)
            mark_accepted(rows, accepted_flags(facts), who)
            done.append((m, spec, rows))
        except SpecError as e:
            if skip_errors is None:
                raise HTTPException(422, str(e))
            skip_errors.append(f"{m.member_code}: {e}")
    if not done:
        return None
    run = BbsRun(project_id=project_id, title=(title or "").strip() or None,
                 member_ids_json=[m.id for m, _, _ in done], member_specs_json=[s.model_dump() for _, s, _ in done],
                 engine_version=ENGINE_VERSION, settings_snapshot_json=settings.model_dump(), status="draft",
                 revision=1, created_by_id=user_id, source_drawing_id=source_drawing_id)
    db.add(run)
    db.flush()
    k = 0
    for m, _, rows in done:
        for r in rows:
            k += 1
            db.add(_bar_from_row(run.id, m.id, k, r))
    db.flush()
    _update_totals(db, run)
    return run


def drawing_member_ids(db: Session, drawing_id: int) -> list[int]:
    """The members a drawing describes (anything it read about them that is still current)."""
    return [r[0] for r in db.query(BbsMemberFact.member_id).filter(
        BbsMemberFact.source_drawing_id == drawing_id,
        BbsMemberFact.status.in_(("active", "conflict"))).distinct()]


def auto_run(db: Session, drawing_id: int, project_id: int, filename: str, member_ids: list[int] | None,
             user_id: int | None) -> dict:
    """The drawing's draft BBS: every Ready member it describes, calculated with the drawing's own
    specs. Made again whenever the drawing is read or an answer changes it; an approved BBS is
    never touched."""
    from app.services.bbs.specs import drawing_specs

    d = db.get(BbsDrawing, drawing_id)
    for old in db.query(BbsRun).filter_by(source_drawing_id=drawing_id, status="draft"):
        db.query(BbsBar).filter_by(run_id=old.id).delete()
        db.delete(old)
    db.flush()
    ids = member_ids if member_ids is not None else drawing_member_ids(db, drawing_id)
    members = db.query(BbsMember).filter(BbsMember.id.in_(set(ids))).all() if ids else []
    settings, _ = drawing_specs(db, d, {m.member_type for m in members})
    ready = [m for m in members if m.status == "ready"]
    skipped: list[str] = []
    run = _build_run(db, project_id, ready, f"BBS – {filename}", user_id, drawing_id, skipped,
                     settings) if ready else None
    waiting = sorted(f"{m.member_code} ({m.status.replace('_', ' ')})" for m in members if m.status != "ready")
    return {"run_id": run.id if run else None, "members": len(ready) - len(skipped), "waiting": waiting,
            "skipped": skipped}




def drawing_run_summary(db: Session, drawing_id: int) -> dict | None:
    run = (db.query(BbsRun).filter_by(source_drawing_id=drawing_id).order_by(BbsRun.id.desc()).first())
    if run is None:
        return None
    bars = db.query(BbsBar).filter_by(run_id=run.id).all()
    flagged = [b for b in bars if open_flags(b.flags_json)]
    assumed = [b for b in bars if any(f["code"] in ("assumed", "assumed_geometry") and not f.get("resolved")
                                      for f in b.flags_json or [])]
    return {"run_id": run.id, "status": run.status, "revision": run.revision, "members": len(run.member_ids_json),
            "bars": len(bars), "weight_kg": round(sum(b.weight_kg or 0 for b in bars), 1),
            "flagged_rows": len(flagged), "assumed_rows": len(assumed)}


def get_run(db: Session, run_id: int) -> BbsRun:
    r = db.get(BbsRun, run_id)
    if not r:
        raise HTTPException(404, "BBS run not found")
    return r


def _sketch(b: BbsBar) -> str | None:
    try:
        return get_shape(b.shape_key).svg(b.params_json)
    except (ValueError, KeyError):
        return None


def bar_dict(b: BbsBar) -> dict:
    return {"id": b.id, "member_id": b.member_id, "sort_order": b.sort_order, "bar_mark": b.bar_mark,
            "member_code": b.member_code, "member_type": b.member_type, "floor_level": b.floor_level,
            "role": b.role, "description": b.description, "shape_key": b.shape_key, "shape_code": b.shape_code,
            "params": b.params_json, "sketch_svg": _sketch(b), "dia_mm": b.dia_mm,
            "nos_per_member": b.nos_per_member, "members": b.members, "nos": b.nos, "laps": b.laps,
            "pieces_mm": b.pieces_json, "cut_length_mm": b.cut_length_mm, "total_length_m": b.total_length_m,
            "weight_kg": b.weight_kg, "confidence": b.confidence, "source_fact_id": b.source_fact_id,
            "flags": b.flags_json or [], "open_flags": len(open_flags(b.flags_json)),
            "trace": b.trace_json or [], "overridden": b.overridden}


def _run_summary(run: BbsRun, names: dict) -> dict:
    return {"id": run.id, "project_id": run.project_id, "title": run.title, "status": run.status,
            "revision": run.revision, "parent_run_id": run.parent_run_id, "engine_version": run.engine_version,
            "member_count": len(run.member_ids_json or []), "total_kg": (run.totals_json or {}).get("total_kg"),
            "created_by": names.get(run.created_by_id), "created_at": _iso(run.created_at),
            "approved_by": names.get(run.approved_by_id), "approved_at": _iso(run.approved_at)}


def run_dict(db: Session, run: BbsRun) -> dict:
    bars = db.query(BbsBar).filter_by(run_id=run.id).order_by(BbsBar.sort_order, BbsBar.id).all()
    names = _user_names(db, [run.created_by_id, run.approved_by_id])
    d = _run_summary(run, names)
    d["settings"] = run.settings_snapshot_json
    d["totals"] = run.totals_json or {}
    d["bars"] = [bar_dict(b) for b in bars]
    d["open_flags"] = sum(x["open_flags"] for x in d["bars"])
    d["revisions"] = [_run_summary(r, _user_names(db, [r.created_by_id, r.approved_by_id]))
                      for r in _revision_chain(db, run)]
    return d


def _revision_chain(db: Session, run: BbsRun) -> list[BbsRun]:
    root = run
    while root.parent_run_id:
        root = db.get(BbsRun, root.parent_run_id)
    chain, todo = [], [root]
    while todo:
        r = todo.pop()
        chain.append(r)
        todo.extend(db.query(BbsRun).filter_by(parent_run_id=r.id).all())
    return sorted(chain, key=lambda r: r.revision)


def run_drawings(db: Session, run: BbsRun) -> list[str]:
    """File names of the drawings the run's members were read from."""
    from app.db.models import BbsDrawing

    ids = {f.source_drawing_id for f in db.query(BbsMemberFact)
           .filter(BbsMemberFact.member_id.in_(run.member_ids_json or [0]),
                   BbsMemberFact.source_drawing_id.isnot(None))}
    if not ids:
        return []
    return [d.filename for d in db.query(BbsDrawing).filter(BbsDrawing.id.in_(ids)).order_by(BbsDrawing.filename)]


EDITABLE = ("bar_mark", "description", "shape_key", "params", "dia_mm", "nos_per_member")


def approve_run(db: Session, run_id: int, user: AuthUser) -> dict:
    run = get_run(db, run_id)
    project(db, run.project_id, write=True)
    if run.status != "draft":
        raise HTTPException(409, f"Revision {run.revision} is already {run.status}.")
    bars = db.query(BbsBar).filter_by(run_id=run.id).all()
    if not bars:
        raise HTTPException(409, "This BBS has no bars.")
    still_open = sum(len(open_flags(b.flags_json)) for b in bars)
    if still_open:
        raise HTTPException(409, f"Resolve the {still_open} flagged value(s) before approving.")
    for older in _revision_chain(db, run):
        if older.id != run.id and older.status == "approved":
            older.status = "superseded"
    run.status = "approved"
    run.approved_by_id = user.id
    run.approved_at = datetime.utcnow()
    db.commit()
    return run_dict(db, run)


