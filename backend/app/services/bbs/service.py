"""BBS module: project settings, members and their facts, availability, runs, approval.

The calculation itself is in `calc/` (pure). This module only loads what the engine needs
from the database, stores what it returns, and records every engineer correction.
"""
from __future__ import annotations

import copy
import json
from collections import defaultdict
from datetime import datetime

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.db.models import (
    AuthUser, BbsBar, BbsConsultant, BbsDrawing, BbsConsultantProfile, BbsCorrection, BbsMember, BbsMemberFact,
    BbsProjectSettings, BbsRequirement, BbsRun, Project,
)
from app.services.bbs.calc import (
    ENGINE_VERSION, BarRow, BbsSettings, MemberSpec, RebarGroup, SpecError, generate, get_shape,
    recompute, totals,
)
from app.services.bbs.calc.members import ROLES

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


def _row_to_settings(row: BbsProjectSettings | None) -> BbsSettings:
    if row is None:
        return BbsSettings()
    return BbsSettings(
        concrete_grade=row.concrete_grade, steel_grade=row.steel_grade, cover_mm=row.cover_json,
        lap_rule=row.lap_rule_json, hooks=row.hook_rules_json, bend_deductions_d=row.bend_deductions_json,
        code_edition=row.code_edition, stock_length_mm=row.stock_length_mm, rounding_mm=row.rounding_mm,
        **(row.other_json or {}),
    )


_COLUMNS = {"concrete_grade", "steel_grade", "cover_mm", "lap_rule", "hooks", "bend_deductions_d",
            "code_edition", "stock_length_mm", "rounding_mm"}


def get_settings(db: Session, project_id: int) -> BbsSettings:
    row = db.query(BbsProjectSettings).filter_by(project_id=project_id).first()
    return _row_to_settings(row)


def settings_dict(db: Session, project_id: int) -> dict:
    project(db, project_id)
    row = db.query(BbsProjectSettings).filter_by(project_id=project_id).first()
    consultant = db.get(BbsConsultant, row.consultant_id) if row and row.consultant_id else None
    return {
        "project_id": project_id,
        "settings": _row_to_settings(row).model_dump(),
        "is_default": row is None,
        "consultant": {"id": consultant.id, "name": consultant.name} if consultant else None,
        "updated_at": _iso(row.updated_at) if row else None,
        "updated_by": _user_names(db, [row.updated_by_id]).get(row.updated_by_id) if row else None,
    }


def save_settings(db: Session, project_id: int, data: dict, consultant_id: int | None, user: AuthUser) -> dict:
    project(db, project_id, write=True)
    try:
        s = BbsSettings(**data)
    except ValidationError as e:
        raise HTTPException(422, "; ".join(err["msg"].removeprefix("Value error, ") for err in e.errors()))
    if consultant_id is not None and not db.get(BbsConsultant, consultant_id):
        raise HTTPException(404, "Consultant not found")
    row = db.query(BbsProjectSettings).filter_by(project_id=project_id).first()
    if row is None:
        row = BbsProjectSettings(project_id=project_id)
        db.add(row)
    d = s.model_dump()
    row.consultant_id = consultant_id
    row.concrete_grade, row.steel_grade = d["concrete_grade"], d["steel_grade"]
    row.cover_json, row.lap_rule_json, row.hook_rules_json = d["cover_mm"], d["lap_rule"], d["hooks"]
    row.bend_deductions_json, row.code_edition = d["bend_deductions_d"], d["code_edition"]
    row.stock_length_mm, row.rounding_mm = d["stock_length_mm"], d["rounding_mm"]
    row.other_json = {k: v for k, v in d.items() if k not in _COLUMNS}
    row.updated_by_id = user.id
    row.updated_at = datetime.utcnow()
    db.commit()
    return settings_dict(db, project_id)


def _consultant_id(db: Session, project_id: int) -> int | None:
    row = db.query(BbsProjectSettings).filter_by(project_id=project_id).first()
    return row.consultant_id if row else None


# ─── consultants ───────────────────────────────────────────────────────────


def list_consultants(db: Session) -> list[dict]:
    return [{"id": c.id, "name": c.name, "notes": c.notes}
            for c in db.query(BbsConsultant).order_by(func.lower(BbsConsultant.name))]


def create_consultant(db: Session, name: str, notes: str | None, user: AuthUser) -> dict:
    name = (name or "").strip()
    if not name:
        raise HTTPException(422, "Consultant name is required")
    if db.query(BbsConsultant).filter(func.lower(BbsConsultant.name) == name.lower()).first():
        raise HTTPException(409, f"Consultant '{name}' already exists")
    c = BbsConsultant(name=name, notes=notes, created_by_id=user.id)
    db.add(c)
    db.commit()
    return {"id": c.id, "name": c.name, "notes": c.notes}


def _profile_dict(p: BbsConsultantProfile) -> dict:
    return {"id": p.id, "consultant_id": p.consultant_id, "version": p.version, "status": p.status,
            "layer_map": p.layer_map_json, "id_patterns": p.id_patterns_json,
            "abbreviations": p.abbreviations_json, "callout_rules": p.callout_rules_json, "note": p.note,
            "created_at": _iso(p.created_at), "approved_at": _iso(p.approved_at)}


def get_profile(db: Session, consultant_id: int) -> dict:
    c = db.get(BbsConsultant, consultant_id)
    if not c:
        raise HTTPException(404, "Consultant not found")
    rows = (db.query(BbsConsultantProfile).filter_by(consultant_id=consultant_id)
            .order_by(BbsConsultantProfile.version.desc()).all())
    active = next((r for r in rows if r.status == "active"), None)
    return {"consultant": {"id": c.id, "name": c.name},
            "active": _profile_dict(active) if active else None,
            "proposed": [_profile_dict(r) for r in rows if r.status == "proposed"],
            "history": [_profile_dict(r) for r in rows if r.status in ("retired", "rejected")]}


def save_profile(db: Session, consultant_id: int, body: dict, user: AuthUser) -> dict:
    """Admin approves a profile: it becomes a new active version (old one retired)."""
    if not db.get(BbsConsultant, consultant_id):
        raise HTTPException(404, "Consultant not found")
    last = (db.query(func.max(BbsConsultantProfile.version))
            .filter_by(consultant_id=consultant_id).scalar()) or 0
    for r in db.query(BbsConsultantProfile).filter_by(consultant_id=consultant_id, status="active"):
        r.status = "retired"
    db.add(BbsConsultantProfile(
        consultant_id=consultant_id, version=last + 1, status="active",
        layer_map_json=body.get("layer_map") or {}, id_patterns_json=body.get("id_patterns") or [],
        abbreviations_json=body.get("abbreviations") or {}, callout_rules_json=body.get("callout_rules") or {},
        note=body.get("note"), approved_by_id=user.id, approved_at=datetime.utcnow(),
    ))
    db.commit()
    return get_profile(db, consultant_id)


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


def list_members(db: Session, project_id: int, member_type: str | None = None) -> list[dict]:
    project(db, project_id)
    q = db.query(BbsMember).filter_by(project_id=project_id)
    if member_type:
        q = q.filter_by(member_type=member_type)
    q = q.order_by(BbsMember.floor_level, BbsMember.member_type, BbsMember.member_code)
    return [member_dict(db, m) for m in q]


def get_member(db: Session, member_id: int) -> BbsMember:
    m = db.get(BbsMember, member_id)
    if not m:
        raise HTTPException(404, "Member not found")
    return m


def _validate_spec(spec: MemberSpec) -> None:
    try:
        spec.check()
    except SpecError as e:
        raise HTTPException(422, str(e))
    for g in spec.groups:
        if g.role == "custom":
            if not g.shape or g.params is None:
                raise HTTPException(422, f"{spec.member_code}: a custom bar needs a shape and its dimensions")
            try:
                get_shape(g.shape).check(g.params)
            except ValueError as e:
                raise HTTPException(422, f"{spec.member_code}: {e}")


def _write_manual_facts(db: Session, m: BbsMember, spec: MemberSpec, user: AuthUser) -> None:
    for f in db.query(BbsMemberFact).filter(BbsMemberFact.member_id == m.id,
                                            BbsMemberFact.extractor == "user",
                                            BbsMemberFact.status.in_(("active", "conflict"))):
        f.status = "superseded"
    if spec.geometry:
        db.add(BbsMemberFact(member_id=m.id, fact_type="geometry", value_json=spec.geometry,
                             extractor="user", confidence=1.0, created_by_id=user.id))
    for g in spec.groups:
        value = g.model_dump(exclude_none=True, exclude={"confidence", "source_fact_id"})
        db.add(BbsMemberFact(member_id=m.id, fact_type=fact_type_for(m.member_type, g.role),
                             value_json=value, extractor="user", confidence=1.0, created_by_id=user.id))
    db.flush()


def create_member(db: Session, project_id: int, spec: MemberSpec, user: AuthUser) -> dict:
    project(db, project_id, write=True)
    _validate_spec(spec)
    dup = db.query(BbsMember).filter_by(project_id=project_id, member_type=spec.member_type,
                                         member_code=spec.member_code, floor_level=spec.floor_level).first()
    if dup:
        floor = f" on {spec.floor_level}" if spec.floor_level else ""
        raise HTTPException(409, f"{spec.member_type.title()} {spec.member_code}{floor} already exists")
    m = BbsMember(project_id=project_id, member_type=spec.member_type, member_code=spec.member_code,
                  floor_level=spec.floor_level, count=spec.count, source="manual", created_by_id=user.id)
    db.add(m)
    db.flush()
    _write_manual_facts(db, m, spec, user)
    refresh_status(db, m)
    db.commit()
    return member_dict(db, m, full=True)


def update_member(db: Session, member_id: int, spec: MemberSpec, user: AuthUser) -> dict:
    m = get_member(db, member_id)
    project(db, m.project_id, write=True)
    if m.source != "manual":
        raise HTTPException(409, "This member was read from a drawing; correct its facts one by one so the "
                                 "corrections are recorded.")
    if spec.member_type != m.member_type:
        raise HTTPException(422, "The member type can't be changed; delete it and add it again.")
    _validate_spec(spec)
    clash = db.query(BbsMember).filter(BbsMember.id != m.id, BbsMember.project_id == m.project_id,
                                       BbsMember.member_type == m.member_type,
                                       BbsMember.member_code == spec.member_code,
                                       BbsMember.floor_level == spec.floor_level).first()
    if clash:
        raise HTTPException(409, f"{spec.member_code} already exists on that floor")
    m.member_code, m.floor_level, m.count = spec.member_code, spec.floor_level, spec.count
    _write_manual_facts(db, m, spec, user)
    refresh_status(db, m)
    db.commit()
    return member_dict(db, m, full=True)


def delete_member(db: Session, member_id: int) -> None:
    m = get_member(db, member_id)
    project(db, m.project_id, write=True)
    if db.query(BbsBar.id).filter_by(member_id=m.id).first():
        raise HTTPException(409, f"{m.member_code} is in a BBS run and can't be deleted.")
    db.query(BbsMemberFact).filter_by(member_id=m.id).delete()
    db.delete(m)
    db.commit()


def _correction(db: Session, project_id: int, user: AuthUser, target_type: str, target_id: int, field: str,
                before, after, reason_code: str, note: str | None, drawing_id: int | None = None) -> None:
    if reason_code not in REASON_CODES:
        raise HTTPException(422, f"Choose a reason: {', '.join(REASON_CODES)}")
    if reason_code == "other" and not (note or "").strip():
        raise HTTPException(422, "Explain the reason in the note.")
    db.add(BbsCorrection(project_id=project_id, target_type=target_type, target_id=target_id, field=field,
                         before_json=before, after_json=after, reason_code=reason_code, note=note,
                         consultant_id=_consultant_id(db, project_id), drawing_id=drawing_id, user_id=user.id))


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

STATUSES = ("ready", "partial", "not_detectable", "conflict")


def availability(db: Session, project_id: int) -> dict:
    project(db, project_id)
    members = db.query(BbsMember).filter_by(project_id=project_id).all()
    cells: dict[tuple, dict] = {}
    for m in members:
        c = cells.setdefault((m.member_type, m.floor_level), {
            "member_type": m.member_type, "floor_level": m.floor_level, "count": 0,
            **{s: 0 for s in STATUSES}, "missing": defaultdict(list)})
        c["count"] += 1
        c[m.status] += 1
        for miss in m.missing_json or []:
            c["missing"][miss["fact_type"]].append(m.member_code)
    rows = []
    for (_, _), c in sorted(cells.items()):
        status = ("conflict" if c["conflict"] else "ready" if c["ready"] == c["count"]
                  else "not_detectable" if c["not_detectable"] == c["count"] else "partial")
        reqs = {r.fact_type: r for r in db.query(BbsRequirement).filter_by(member_type=c["member_type"])}
        missing = []
        for ft, codes in c["missing"].items():
            r = reqs.get(ft)
            missing.append({"fact_type": ft, "members": sorted(codes),
                            "needs": r.description if r else ft,
                            "typical_sheet_types": r.typical_sheet_types_json if r else []})
        rows.append({**{k: v for k, v in c.items() if k != "missing"}, "status": status, "missing": missing})
    return {"project_id": project_id, "rows": rows,
            "totals": {s: sum(r[s] for r in rows) for s in STATUSES} | {"count": len(members)}}


# ─── runs ──────────────────────────────────────────────────────────────────


def _bar_from_row(run_id: int, member_id: int | None, k: int, r: BarRow) -> BbsBar:
    return BbsBar(run_id=run_id, member_id=member_id, sort_order=k, bar_mark=r.bar_mark,
                  member_code=r.member_code, member_type=r.member_type, floor_level=r.floor_level, role=r.role,
                  description=r.description, shape_key=r.shape_key, shape_code=r.shape_code, params_json=r.params,
                  dia_mm=r.dia_mm, nos_per_member=r.nos_per_member, members=r.members, nos=r.nos, laps=r.laps,
                  pieces_json=r.pieces_mm, cut_length_mm=r.cut_length_mm, total_length_m=r.total_length_m,
                  weight_kg=r.weight_kg, confidence=r.confidence, source_fact_id=r.source_fact_id,
                  flags_json=r.flags, trace_json=r.trace)


def _apply_row(b: BbsBar, r: BarRow) -> None:
    b.shape_key, b.shape_code, b.params_json = r.shape_key, r.shape_code, r.params
    b.dia_mm, b.nos_per_member, b.members, b.nos, b.laps = r.dia_mm, r.nos_per_member, r.members, r.nos, r.laps
    b.pieces_json, b.cut_length_mm, b.total_length_m = r.pieces_mm, r.cut_length_mm, r.total_length_m
    b.weight_kg, b.flags_json, b.trace_json = r.weight_kg, r.flags, r.trace
    b.bar_mark, b.description = r.bar_mark, r.description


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
               settings: BbsSettings | None = None) -> BbsRun | None:
    """Engine rows for the members, saved as a draft run. With skip_errors, a member the engine
    can't detail is left out (and named there) instead of failing the whole run."""
    settings = settings or get_settings(db, project_id)
    done: list[tuple[BbsMember, MemberSpec, list]] = []
    from app.services.bbs.attention import accepted_flags, mark_accepted

    who = _user_names(db, [user_id]).get(user_id) if user_id else None
    for m in _order(members):
        facts = _active_facts(db, m.id)
        spec = member_spec(m, facts)
        try:
            rows = generate([spec], settings)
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


def create_run(db: Session, project_id: int, member_ids: list[int], title: str | None, user: AuthUser) -> dict:
    project(db, project_id, write=True)
    if not member_ids:
        raise HTTPException(422, "Select at least one member.")
    members = db.query(BbsMember).filter(BbsMember.id.in_(set(member_ids)),
                                         BbsMember.project_id == project_id).all()
    if len(members) != len(set(member_ids)):
        raise HTTPException(404, "Some selected members aren't in this project.")
    not_ready = [m.member_code for m in members if m.status != "ready"]
    if not_ready:
        raise HTTPException(409, f"Only Ready members can be scheduled. Not ready: {', '.join(sorted(not_ready))}")
    run = _build_run(db, project_id, members, title, user.id)
    db.commit()
    return run_dict(db, run)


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


PROJECT_DRAFT_TITLE = "All drawings"


def project_draft(db: Session, project_id: int, user: AuthUser) -> tuple[BbsRun | None, list[dict]]:
    """One draft BBS of every complete member from all the project's drawings (made fresh each
    time, replacing the previous one), and the members it couldn't include with what each needs."""
    project(db, project_id, write=True)
    for old in db.query(BbsRun).filter_by(project_id=project_id, status="draft", source_drawing_id=None,
                                          title=PROJECT_DRAFT_TITLE):
        db.query(BbsBar).filter_by(run_id=old.id).delete()
        db.delete(old)
    db.flush()
    members = db.query(BbsMember).filter_by(project_id=project_id).all()
    for m in members:
        refresh_status(db, m)
    ready = [m for m in members if m.status == "ready"]
    skipped: list[str] = []
    run = _build_run(db, project_id, ready, PROJECT_DRAFT_TITLE, user.id, None, skipped) if ready else None
    failed = {x.split(":")[0] for x in skipped}
    waiting = [{"member_code": m.member_code, "member_type": m.member_type, "floor_level": m.floor_level,
                "status": m.status, "missing": m.missing_json or []}
               for m in _order([m for m in members if m.status != "ready" or m.member_code in failed])]
    for w in waiting:
        if w["member_code"] in failed:
            w["status"] = "partial"
            w["missing"] = [{"needs": x.split(":", 1)[1].strip(), "typical_sheet_types": []}
                            for x in skipped if x.split(":")[0] == w["member_code"]]
    db.commit()
    return run, waiting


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


def list_runs(db: Session, project_id: int) -> list[dict]:
    project(db, project_id)
    runs = db.query(BbsRun).filter_by(project_id=project_id).order_by(BbsRun.id.desc()).all()
    names = _user_names(db, [i for r in runs for i in (r.created_by_id, r.approved_by_id)])
    return [_run_summary(r, names) for r in runs]


def _draft_bar(db: Session, bar_id: int) -> tuple[BbsBar, BbsRun]:
    b = db.get(BbsBar, bar_id)
    if not b:
        raise HTTPException(404, "Bar not found")
    run = get_run(db, b.run_id)
    project(db, run.project_id, write=True)
    if run.status != "draft":
        raise HTTPException(409, f"Revision {run.revision} is {run.status} and locked. "
                                 "Start a new revision to change it.")
    return b, run


EDITABLE = ("bar_mark", "description", "shape_key", "params", "dia_mm", "nos_per_member")


def override_bar(db: Session, bar_id: int, changes: dict, reason_code: str, note: str | None,
                 user: AuthUser) -> dict:
    b, run = _draft_bar(db, bar_id)
    changes = {k: v for k, v in changes.items() if k in EDITABLE and v is not None}
    if not changes:
        raise HTTPException(422, f"Nothing to change. Editable: {', '.join(EDITABLE)}")
    before = {k: (b.params_json if k == "params" else getattr(b, k)) for k in changes}
    row = bar_dict(b) | changes
    row["params"] = changes.get("params", b.params_json)
    try:
        get_shape(row["shape_key"])
        new = recompute(row, BbsSettings(**run.settings_snapshot_json))
    except (ValueError, KeyError, TypeError) as e:
        raise HTTPException(422, str(e))
    _correction(db, run.project_id, user, "bar", b.id, ",".join(sorted(changes)), before, changes,
                reason_code, note)
    _apply_row(b, new)
    b.overridden = True
    _update_totals(db, run)
    db.commit()
    return run_dict(db, run)


def resolve_flag(db: Session, bar_id: int, code: str, reason_code: str, note: str | None, user: AuthUser) -> dict:
    """Engineer accepts a 'review' flag. 'error' flags need the value fixed instead."""
    b, run = _draft_bar(db, bar_id)
    flags = copy.deepcopy(b.flags_json or [])
    f = next((x for x in flags if x["code"] == code and not x.get("resolved")), None)
    if not f:
        raise HTTPException(404, "No open flag with that code on this bar")
    if f.get("severity") == "error":
        raise HTTPException(409, "This needs a corrected value — edit the bar instead.")
    _correction(db, run.project_id, user, "flag", b.id, code, f, "accepted", reason_code, note)
    f["resolved"] = {"by": _who(user), "at": datetime.utcnow().isoformat(), "reason_code": reason_code,
                     "note": note}
    b.flags_json = flags
    db.commit()
    return run_dict(db, run)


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


def revise_run(db: Session, run_id: int, user: AuthUser) -> dict:
    """New draft revision copied from an approved (locked) run."""
    run = get_run(db, run_id)
    project(db, run.project_id, write=True)
    if run.status == "draft":
        raise HTTPException(409, "This revision is still a draft; edit it directly.")
    chain = _revision_chain(db, run)
    if any(r.status == "draft" for r in chain):
        raise HTTPException(409, "A draft revision already exists for this BBS.")
    new = BbsRun(project_id=run.project_id, title=run.title, member_ids_json=run.member_ids_json,
                 member_specs_json=run.member_specs_json, engine_version=ENGINE_VERSION,
                 settings_snapshot_json=run.settings_snapshot_json, status="draft",
                 revision=max(r.revision for r in chain) + 1, parent_run_id=run.id,
                 totals_json=run.totals_json, created_by_id=user.id)
    db.add(new)
    db.flush()
    for b in db.query(BbsBar).filter_by(run_id=run.id).order_by(BbsBar.sort_order):
        cols = {c.name: getattr(b, c.name) for c in BbsBar.__table__.columns if c.name not in ("id", "run_id")}
        db.add(BbsBar(run_id=new.id, **copy.deepcopy(cols)))
    db.commit()
    return run_dict(db, new)


def delete_run(db: Session, run_id: int) -> None:
    run = get_run(db, run_id)
    project(db, run.project_id, write=True)
    if run.status != "draft":
        raise HTTPException(409, "Approved BBS revisions are kept for the record and can't be deleted.")
    db.query(BbsBar).filter_by(run_id=run.id).delete()
    db.delete(run)
    db.commit()
