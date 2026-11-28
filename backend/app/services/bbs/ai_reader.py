"""Claude reads each drawing sheet into member specs; the engine does all the arithmetic.

For every sheet Claude gets a rendered image plus every text, attribute and dimension on it
(with its CAD handle and position, dimensions already in mm). It answers in the engine's own
vocabulary — member types, geometry keys, bar-group roles — with dimensions *as drawn*, and must
cite the handles each value came from. Code then checks every value: groups that cite no real
handle, use a role the member type doesn't have, or a non-standard dia are rejected.

Claude never subtracts covers, adds laps or works out a length: those are engine rules.
"""
from __future__ import annotations

import io
import json
import logging
import re
from dataclasses import dataclass

from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.db.models import BbsDrawing, BbsMember, BbsMemberFact, BbsSheet
from app.services.bbs import llm, service
from app.services.bbs.calc.members import GEOMETRY, ROLE_LABEL, ROLES, RebarGroup
from app.services.bbs.calc.settings import STANDARD_DIAS, BbsSettings

log = logging.getLogger(__name__)

PROMPT_VERSION = "read-sheet-1"
MAX_ITEMS = 2500        # texts + dimensions per call; bigger sheets are split into tiles
LONG_EDGE_PX = 1568

GEOMETRY_HELP = {
    "beam": "width, depth = section B×D; clear_span = support face to face; support_left/right = support widths",
    "column": "width, depth = section; height = floor to floor; beam_depth = deepest beam at its top; "
              "lap_above = 1 if bars continue to the floor above, 0 at the top storey",
    "footing": "length, width = plan; depth = thickness",
    "raft": "length, width = the strip / panel the bars run over (as drawn); depth = raft thickness; "
            "area_m2 only for chairs over a whole raft",
    "pedestal": "size_x, size_y = pedestal plan at the raft soffit; drop = depth below the raft soffit (0 for a "
                "top pedestal only); slope_run = horizontal run of the sloped side; raft_depth; top_height = top "
                "pedestal above the raft; top_x/top_y = top pedestal plan if not the flat bottom; extra_x/extra_y "
                "= bottom-extra zone if stated; edge_n/s/e/w = 1 where that side is on the raft edge; "
                "edge_projection = raft beyond the pedestal there; edge_leg if a bar up-leg is drawn",
    "pit": "length, width = OUTER plan of the base; wall_thickness; base_thickness; wall_height = from base "
           "bottom to the top of the walls; depth = inside depth (ring zone); top_cover if stated",
    "slab": "span_x, span_y = clear spans; depth = thickness; support_x/support_y = support widths",
    "wall": "length = running length of the wall (from the drawing or its table); height = raft/footing top to "
            "the slab top above; thickness; base_depth = raft thickness it starts in; base_cover/top_cover if stated",
    "staircase": "use bars groups", "other": "use bars groups",
}

ROLE_HELP = (
    "Roles per member type and what Claude reports for each:\n"
    + "\n".join(f"- {t}: {', '.join(r)}" for t, r in ROLES.items())
    + "\n'bars' (any member type) is a bar row as a site BBS states it: length_mm = drawn bar length, run_covers = "
    "covers to deduct from it (0–2), end_leg_mm / end_leg2_mm = legs, spacing_mm over distribution_mm with "
    "distribution_covers deducted, plus_one, faces, laps (only when the drawing fixes them, e.g. construction "
    "lifts), or shape + params for drawn shapes (bent with A,B,C,N90,N45; ring with A; chair with L).\n"
    "Stirrups/ties: dia, legs, spacing_mm (middle) and confinement_spacing_mm (ends) or zones.\n"
    "Wall vertical/horizontal: faces = 2 for 'each face' / 'EF'. Pit ring = horizontal rings; perimeter_mm only "
    "when a cell perimeter differs from the pit outline.\n"
    "Pedestal slope_tie / top_tie: nos is per sloped face (slope_tie) or total (top_tie)."
)

SYSTEM = f"""You read Indian structural RCC drawings (IS 456 / SP 34 detailing) to prepare a bar bending \
schedule. You receive one drawing sheet: a rendered image and a list of every text, attribute and \
dimension on it, each with a handle (h). Report what the sheet shows, in the JSON schema given.

Rules:
1. Read, don't calculate. Give dimensions exactly as drawn (mm). Never subtract covers, add laps, apply \
anchorage, or compute cut lengths, numbers of bars from spacing, or weights — a rule engine does that. \
If a value is shown only as a calculation on the drawing (e.g. a table total), you may copy it.
2. Every bar group must cite the handles (h) of the texts / dimensions it came from in source_handles. \
Values you cannot trace to the sheet must be null; list what is missing in the member's missing list \
together with the sheet type that normally carries it.
3. Callouts: '4-16Φ', '4#16', '4T16', '4 nos 16 TOR' = 4 bars of 16 mm. '8Φ@150 c/c', '#8@150' = 8 mm at \
150 mm. '2L-8Φ' = 2-legged. 'EF' / 'each face' = both faces. 'T&B' = top and bottom. 'thru' = continuous. \
'%%c' and 'Ø' mean dia. Bar codes in a table (e.g. A = 16#@200) apply where the plan shows that code.
4. One member per distinct mark (B12, C3, F2, P1…); identical members share one entry with count. Use the \
floor/level written on the sheet, else empty. Normalise marks: 'B-12', 'B 12' → 'B12'.
5. General notes: report concrete and steel grades, clear covers by member type, the lap / Ld table by \
concrete grade (as × dia) and anything else that changes detailing.
6. Do not invent site practice (chairs, extra ties) that the sheet does not show.
7. Bar-group numbers go in "values" as {{field, value}} pairs — include only the fields the sheet gives \
(plus_one: 1 or 0). Choices not shown are "none"; grades not stated are "".
8. confidence: 0.95 when read directly and unambiguously, 0.75 when you had to associate text with geometry \
by position, 0.5 or less when unsure.

Member types and geometry keys (mm):
{chr(10).join(f'- {t}: {h}' for t, h in GEOMETRY_HELP.items())}

{ROLE_HELP}
"""

# The API allows only a few nullable / union fields per schema, so the schema has none: optional
# numbers come as a list of {field, value} pairs (only the fields the sheet gives), optional
# choices have an explicit "none", and unknown text is "".
NUMBER_FIELDS = ["nos", "spacing_mm", "confinement_spacing_mm", "legs", "end_leg_mm", "end_leg2_mm", "length_mm",
                 "distribution_mm", "distribution_covers", "plus_one", "faces", "laps", "perimeter_mm", "run_covers",
                 "inner_link_width_mm"]
INT_FIELDS = {"nos", "legs", "distribution_covers", "faces", "laps", "run_covers"}
GEO_KEYS = sorted({k for req, opt in GEOMETRY.values() for k in (*req, *opt)})
ALL_ROLES = sorted({r for rs in ROLES.values() for r in rs})
_PAIRS = lambda keys: {"type": "array", "items": {  # noqa: E731
    "type": "object", "additionalProperties": False, "required": ["field", "value"],
    "properties": {"field": {"type": "string", "enum": keys}, "value": {"type": "number"}}}}
_GROUP = {
    "type": "object", "additionalProperties": False,
    "required": ["role", "dia", "values", "shape", "params", "end_left", "end_right", "alternate_cranked",
                 "description", "source_handles", "confidence"],
    "properties": {
        "role": {"type": "string", "enum": ALL_ROLES}, "dia": {"type": "integer"},
        "values": _PAIRS(NUMBER_FIELDS),
        "shape": {"type": "string", "enum": ["none", "straight", "l_bar", "u_bar", "crank", "link", "bent", "ring",
                                             "chair"]},
        "params": {"type": "array", "items": {"type": "object", "additionalProperties": False,
                                              "required": ["key", "value"],
                                              "properties": {"key": {"type": "string"}, "value": {"type": "number"}}}},
        "end_left": {"type": "string", "enum": ["none", "straight", "bend"]},
        "end_right": {"type": "string", "enum": ["none", "straight", "bend"]},
        "alternate_cranked": {"type": "boolean"},
        "description": {"type": "string"},
        "source_handles": {"type": "array", "items": {"type": "string"}},
        "confidence": {"type": "number"},
    },
}
OUTPUT_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["sheet_type", "sheet_title", "floor_level", "notes", "members", "assumptions"],
    "properties": {
        "sheet_type": {"type": "string", "enum": list(service.SHEET_TYPES)},
        "sheet_title": {"type": "string"},
        "floor_level": {"type": "string"},
        "notes": {
            "type": "object", "additionalProperties": False,
            "required": ["concrete_grade", "concrete_grade_by_member", "steel_grade", "covers", "lap_table",
                         "other", "source_handles"],
            "properties": {
                "concrete_grade": {"type": "string"},
                "concrete_grade_by_member": {"type": "array", "items": {
                    "type": "object", "additionalProperties": False, "required": ["member_type", "grade"],
                    "properties": {"member_type": {"type": "string", "enum": list(ROLES)},
                                   "grade": {"type": "string"}}}},
                "steel_grade": {"type": "string"},
                "covers": {"type": "array", "items": {
                    "type": "object", "additionalProperties": False, "required": ["member_type", "cover_mm"],
                    "properties": {"member_type": {"type": "string", "enum": list(ROLES)},
                                   "cover_mm": {"type": "number"}}}},
                "lap_table": {"type": "array", "items": {
                    "type": "object", "additionalProperties": False, "required": ["grade", "factor_d"],
                    "properties": {"grade": {"type": "string"}, "factor_d": {"type": "number"}}}},
                "other": {"type": "array", "items": {"type": "string"}},
                "source_handles": {"type": "array", "items": {"type": "string"}},
            },
        },
        "members": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["member_type", "member_code", "floor_level", "count", "geometry", "groups", "missing",
                         "source_handles", "confidence"],
            "properties": {
                "member_type": {"type": "string", "enum": list(ROLES)},
                "member_code": {"type": "string"}, "floor_level": {"type": "string"},
                "count": {"type": "integer"},
                "geometry": {"type": "array", "items": {
                    "type": "object", "additionalProperties": False, "required": ["key", "value_mm"],
                    "properties": {"key": {"type": "string", "enum": GEO_KEYS}, "value_mm": {"type": "number"}}}},
                "groups": {"type": "array", "items": _GROUP},
                "missing": {"type": "array", "items": {
                    "type": "object", "additionalProperties": False, "required": ["needs", "typical_sheet_types"],
                    "properties": {"needs": {"type": "string"},
                                   "typical_sheet_types": {"type": "array", "items": {
                                       "type": "string", "enum": list(service.SHEET_TYPES)}}}}},
                "source_handles": {"type": "array", "items": {"type": "string"}},
                "confidence": {"type": "number"},
            },
        }},
        "assumptions": {"type": "array", "items": {"type": "string"}},
    },
}


# ─── sheets and their text ─────────────────────────────────────────────────


@dataclass
class Sheet:
    name: str
    window: tuple[float, float, float, float] | None   # model-space window; None = paper space only
    layout: str | None


def _norm(s: str) -> str:
    s = s.replace("\\P", "\n").replace("%%c", "Φ").replace("%%C", "Φ")
    s = re.sub(r"[Øøφ⌀]", "Φ", s)
    return re.sub(r"[ \t]+", " ", s).strip()


def find_sheets(doc) -> list[Sheet]:
    """Paper-space layouts (their main viewport frames the model space); else the model space."""
    from ezdxf import bbox

    sheets = []
    for lay in doc.layouts:
        if lay.name.lower() == "model" or not len(lay):
            continue
        vps = [v for v in lay.query("VIEWPORT") if v.dxf.get("id", 0) != 1 and v.dxf.get("view_height", 0) > 0]
        win = None
        if vps:
            vp = max(vps, key=lambda v: v.dxf.view_height)
            h = vp.dxf.view_height
            w = h * (vp.dxf.width / vp.dxf.height if vp.dxf.height else 1.0)
            c = vp.dxf.view_center_point
            win = (c.x - w / 2, c.y - h / 2, c.x + w / 2, c.y + h / 2)
        sheets.append(Sheet(lay.name, win, lay.name))
    if not any(s.window for s in sheets):
        ext = bbox.extents(doc.modelspace(), fast=True)
        if ext.has_data:
            sheets.insert(0, Sheet("Model", (ext.extmin.x, ext.extmin.y, ext.extmax.x, ext.extmax.y), None))
    return sheets


def _items(entities, scale_mm: float, space: str) -> list[dict]:
    out = []
    for e in entities:
        t = e.dxftype()
        try:
            if t in ("TEXT", "MTEXT"):
                s = _norm(e.dxf.text if t == "TEXT" else e.plain_text())
                if s:
                    p = e.dxf.insert
                    out.append({"h": e.dxf.handle, "t": s, "x": round(p.x, 1), "y": round(p.y, 1), "sp": space,
                                "ht": round(e.dxf.get("height", 0) or e.dxf.get("char_height", 0) or 0, 1)})
            elif t == "DIMENSION":
                meas = e.get_measurement()
                val = round(float(meas) * scale_mm) if isinstance(meas, (int, float)) else None
                txt = _norm(e.dxf.get("text") or "")
                p = e.dxf.get("text_midpoint") or e.dxf.defpoint
                out.append({"h": e.dxf.handle, "dim_mm": val, "t": txt if txt not in ("", "<>") else "",
                            "x": round(p.x, 1), "y": round(p.y, 1), "sp": space})
            elif t == "INSERT":
                for a in e.attribs:
                    s = _norm(a.dxf.text)
                    if s:
                        out.append({"h": e.dxf.handle, "t": s, "tag": a.dxf.tag, "x": round(a.dxf.insert.x, 1),
                                    "y": round(a.dxf.insert.y, 1), "sp": space})
                for v in e.virtual_entities():
                    if v.dxftype() in ("TEXT", "MTEXT"):
                        s = _norm(v.dxf.text if v.dxftype() == "TEXT" else v.plain_text())
                        if s:
                            out.append({"h": e.dxf.handle, "t": s, "x": round(v.dxf.insert.x, 1),
                                        "y": round(v.dxf.insert.y, 1), "sp": space, "in_block": e.dxf.name})
            elif t in ("MULTILEADER", "MLEADER"):
                for v in e.virtual_entities():
                    if v.dxftype() == "MTEXT":
                        s = _norm(v.plain_text())
                        if s:
                            out.append({"h": e.dxf.handle, "t": s, "x": round(v.dxf.insert.x, 1),
                                        "y": round(v.dxf.insert.y, 1), "sp": space, "leader": True})
        except Exception:  # one odd entity must not stop the sheet
            continue
    return out


def _inside(e, win) -> bool:
    from app.services.takeoff.drawing import _anchor

    p = _anchor(e)
    if p is None and e.dxftype() == "DIMENSION":
        d = e.dxf.defpoint
        p = (d.x, d.y)
    return p is not None and win[0] <= p[0] <= win[2] and win[1] <= p[1] <= win[3]


def _tiles(win, items, depth=0) -> list[tuple]:
    if len(items) <= MAX_ITEMS or depth >= 2:
        return [win]
    x0, y0, x1, y1 = win
    xm, ym = (x0 + x1) / 2, (y0 + y1) / 2
    out = []
    for w in ((x0, y0, xm, ym), (xm, y0, x1, ym), (x0, ym, xm, y1), (xm, ym, x1, y1)):
        sub = [i for i in items if w[0] <= i["x"] <= w[2] and w[1] <= i["y"] <= w[3]]
        if sub:
            out.extend(_tiles(w, sub, depth + 1))
    return out


def _render(doc, entities, win) -> bytes | None:
    import tempfile

    from app.services.takeoff.drawing import render_window_png

    try:
        with tempfile.NamedTemporaryFile(suffix=".png") as f:
            render_window_png(doc, entities, win, f.name, LONG_EDGE_PX)
            return open(f.name, "rb").read()
    except Exception:
        log.exception("bbs sheet render failed")
        return None


# ─── reading and linking ───────────────────────────────────────────────────


def read_drawing(db: Session, d: BbsDrawing, doc, sheets_by_layout: dict[str, BbsSheet], floor: str) -> dict:
    """Claude reads every sheet; returns {"members": n, "notes": {...}, "warnings": [...]}.
    Raises llm.LlmError when Claude reading isn't available (the caller falls back to rules)."""
    from app.services.takeoff.drawing import units_to_m

    scale_mm = units_to_m(doc) * 1000
    msp = list(doc.modelspace())
    warnings: list[str] = []
    notes: dict = {}
    found: list[tuple[dict, BbsSheet | None]] = []
    for sh in find_sheets(doc):
        model_items = []
        if sh.window:
            in_win = [e for e in msp if _inside(e, sh.window)]
            model_items = _items(in_win, scale_mm, "model")
        paper = _items(doc.layouts.get(sh.layout), scale_mm, "paper") if sh.layout else []
        if not model_items and not paper:
            continue
        windows = _tiles(sh.window, model_items) if sh.window else [None]
        for k, win in enumerate(windows):
            items = [i for i in model_items if win is None or (win[0] <= i["x"] <= win[2] and win[1] <= i["y"] <= win[3])]
            items += paper if k == 0 else []
            image = _render(doc, [e for e in msp if _inside(e, win)], win) if win else None
            text = json.dumps({"sheet": sh.name, "part": f"{k + 1} of {len(windows)}", "units_to_mm": scale_mm,
                               "floor_given_at_upload": floor, "items": items}, ensure_ascii=False)
            answer = llm.read_json(db, purpose="read_sheet", prompt_version=PROMPT_VERSION, system=SYSTEM, text=text,
                                   image_png=image, schema=OUTPUT_SCHEMA, project_id=d.project_id, drawing_id=d.id)
            known = {i["h"] for i in items}
            row = sheets_by_layout.get(sh.layout or "Model")
            if row is not None and k == 0:
                row.sheet_type = answer.get("sheet_type") or row.sheet_type
                row.title = answer.get("sheet_title") or row.title
                row.floor_level = answer.get("floor_level") or row.floor_level or floor or None
                row.confidence = max(row.confidence or 0, 0.85)
            _merge_notes(notes, answer.get("notes") or {})
            for m in answer.get("members") or []:
                found.append((m, row, known))
            warnings += [f"{sh.name}: {a}" for a in (answer.get("assumptions") or [])][:20]
    n = link(db, d, found, floor, warnings)
    return {"members": n, "notes": notes, "warnings": warnings}


def _merge_notes(acc: dict, n: dict) -> None:
    for k in ("concrete_grade", "steel_grade"):
        if n.get(k) and not acc.get(k):
            acc[k] = n[k]
    for k in ("concrete_grade_by_member", "covers", "lap_table", "other"):
        acc.setdefault(k, [])
        for v in n.get(k) or []:
            if v not in acc[k]:
                acc[k].append(v)


def suggested_settings(notes: dict, current: BbsSettings) -> dict:
    """Project settings changes the drawing's general notes call for (validated; unknown values dropped)."""
    out: dict = {}
    def grade(g):
        g = (g or "").upper().replace("-", "").replace(" ", "")
        return g if g.startswith("M") else None
    if (g := grade(notes.get("concrete_grade"))) and g != current.concrete_grade:
        out["concrete_grade"] = g
    st = (notes.get("steel_grade") or "").replace(" ", "")
    if st:
        st = st[:2].capitalize() + st[2:].upper() if st.lower().startswith("fe") else st
        if st != current.steel_grade:
            out["steel_grade"] = st
    by = {x["member_type"]: grade(x["grade"]) for x in notes.get("concrete_grade_by_member") or [] if grade(x["grade"])}
    if by:
        out["concrete_grade_by_type"] = {**current.concrete_grade_by_type, **by}
    covers = {x["member_type"]: x["cover_mm"] for x in notes.get("covers") or [] if x.get("cover_mm")}
    if covers:
        out["cover_mm"] = {**current.cover_mm, **covers}
    laps = {grade(x["grade"]): x["factor_d"] for x in notes.get("lap_table") or [] if grade(x["grade"])}
    if laps:
        out["lap_rule"] = {**current.lap_rule.model_dump(), "mode": "table", "table": laps}
    try:
        BbsSettings(**{**current.model_dump(), **out})
    except ValidationError:
        return {k: v for k, v in out.items() if k in ("cover_mm", "lap_rule")}
    return out


def _group(raw: dict, member_type: str, known: set[str], code: str, warnings: list[str]) -> tuple[dict, list] | None:
    handles = [h for h in raw.get("source_handles") or [] if h in known]
    if not handles:
        warnings.append(f"{code}: '{raw.get('description') or raw.get('role')}' not used — Claude cited nothing "
                        "on the sheet for it")
        return None
    if raw.get("role") not in ROLES[member_type]:
        warnings.append(f"{code}: '{raw.get('role')}' isn't a {member_type} bar group — not used")
        return None
    if raw.get("dia") not in STANDARD_DIAS:
        warnings.append(f"{code}: {raw.get('dia')} mm isn't a standard bar size — not used")
        return None
    v = {"role": raw["role"], "dia": raw["dia"], "description": raw.get("description") or None}
    for pair in raw.get("values") or []:
        f, x = pair.get("field"), pair.get("value")
        if f in NUMBER_FIELDS and x is not None:
            v[f] = bool(x) if f == "plus_one" else int(round(x)) if f in INT_FIELDS else x
    if raw.get("shape") not in (None, "none"):
        v["shape"] = raw["shape"]
    for side in ("end_left", "end_right"):
        if raw.get(side) not in (None, "none"):
            v[side] = raw[side]
    if raw.get("params"):
        v["params"] = {p["key"]: p["value"] for p in raw["params"]}
    if raw.get("alternate_cranked"):
        v["alternate_cranked"] = True
    v = {k: x for k, x in v.items() if x is not None}
    try:
        g = RebarGroup(**v)
    except ValidationError as e:
        warnings.append(f"{code}: a {ROLE_LABEL.get(raw.get('role'), 'bar')} group was not usable ({e.errors()[0]['msg']})")
        return None
    return g.model_dump(exclude_none=True, exclude={"confidence", "source_fact_id"}), handles


def link(db: Session, d: BbsDrawing, found: list, floor: str, warnings: list[str]) -> int:
    touched: dict[int, BbsMember] = {}
    version = f"{llm.model()}/{PROMPT_VERSION}"
    for raw, sheet, known in found:
        mtype = raw.get("member_type")
        code = re.sub(r"[\s\-_]", "", (raw.get("member_code") or "").upper())
        if mtype not in ROLES or not code:
            continue
        fl = (raw.get("floor_level") or floor or "").strip().upper()
        m = db.query(BbsMember).filter_by(project_id=d.project_id, member_type=mtype, member_code=code,
                                          floor_level=fl).first()
        if m is None:
            m = BbsMember(project_id=d.project_id, member_type=mtype, member_code=code, floor_level=fl,
                          count=max(int(raw.get("count") or 1), 1), source="drawing", created_by_id=d.uploaded_by_id)
            db.add(m)
            db.flush()
        if m.id not in touched:  # re-reading a drawing replaces its own earlier facts
            for f in db.query(BbsMemberFact).filter_by(member_id=m.id, source_drawing_id=d.id):
                f.status = "superseded"
        conf = min(max(float(raw.get("confidence") or 0.75), 0), 1)

        def fact(ft, value, handles, c):
            db.add(BbsMemberFact(member_id=m.id, fact_type=ft, value_json=value, source_drawing_id=d.id,
                                 source_sheet_id=sheet.id if sheet else None, source_handles_json=handles,
                                 confidence=c, extractor="llm", extractor_version=version))

        geo = {g["key"]: g["value_mm"] for g in raw.get("geometry") or [] if g.get("value_mm") is not None}
        geo_handles = [h for h in raw.get("source_handles") or [] if h in known]
        if geo:
            fact("geometry", geo, geo_handles, conf if geo_handles else min(conf, 0.5))
        for g in raw.get("groups") or []:
            res = _group(g, mtype, known, code, warnings)
            if res:
                value, handles = res
                fact(service.fact_type_for(mtype, value["role"]), value, handles,
                     min(max(float(g.get("confidence") or conf), 0), 1))
        for miss in raw.get("missing") or []:
            fact("missing_info", {"needs": miss["needs"], "typical_sheet_types": miss["typical_sheet_types"]}, [], conf)
        touched[m.id] = m
    db.flush()
    for m in touched.values():
        service.refresh_status(db, m)
    return len(touched)


def main(argv: list[str]) -> int:
    """Smoke test on a server with ANTHROPIC_API_KEY set:
        python -m app.services.bbs.ai_reader drawing.dxf   (or .dwg)
    Reads the drawing with Claude into a throwaway database and prints members, notes and cost."""
    import tempfile
    from pathlib import Path

    from ezdxf import recover
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.db.database import Base
    from app.db.models import BbsLlmCall, Project
    from app.services.bbs import convert

    src = Path(argv[0])
    with tempfile.TemporaryDirectory() as tmp:
        dxf, _, _ = convert.to_dxf(src, Path(tmp))
        doc, _ = recover.readfile(str(dxf))
    eng = create_engine("sqlite://")
    Base.metadata.create_all(eng)
    db = sessionmaker(bind=eng)()
    db.add(Project(id=1, name="smoke test"))
    d = BbsDrawing(project_id=1, filename=src.name, sha256="smoke")
    db.add(d)
    db.commit()
    res = read_drawing(db, d, doc, {}, "")
    for m in db.query(BbsMember).order_by(BbsMember.member_type, BbsMember.member_code):
        spec = service.member_spec(m, service._active_facts(db, m.id))
        print(f"{m.member_type:9} {m.floor_level} {m.member_code} ×{m.count} [{m.status}] {spec.geometry}")
        for g in spec.groups:
            print("    ", g.model_dump(exclude_none=True, exclude={"confidence", "source_fact_id"}))
    print("notes:", json.dumps(res["notes"], ensure_ascii=False))
    print("warnings:", *res["warnings"], sep="\n  ")
    print("cost USD:", sum(c.cost_usd for c in db.query(BbsLlmCall)))
    return 0


if __name__ == "__main__":
    import sys
    raise SystemExit(main(sys.argv[1:]))
