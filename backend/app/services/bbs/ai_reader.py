"""Claude reads each drawing sheet into member specs; the engine does all the arithmetic.

For every sheet Claude gets a rendered image plus every text, attribute and dimension on it
(with its CAD handle and position, dimensions already in mm). It answers in the engine's own
vocabulary — member types, geometry keys, bar-group roles — with dimensions *as drawn*, and must
cite the handles each value came from. Code then checks every value: groups that cite no real
handle, use a role the member type doesn't have, or a non-standard dia are rejected.

Claude never subtracts covers, adds laps or works out a length: those are engine rules.
"""
from __future__ import annotations

import json
import logging
import math
import os
import re
import statistics
from dataclasses import dataclass
from pathlib import Path

from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.db.models import BbsDrawing, BbsMember, BbsMemberFact, BbsSheet
from app.services.bbs import llm, service
from app.services.bbs.calc.members import GEOMETRY, ROLE_LABEL, ROLES, RebarGroup
from app.services.bbs.calc.settings import STANDARD_DIAS

log = logging.getLogger(__name__)

PROMPT_VERSION = "read-sheet-6"
MAX_ITEMS = 2500        # texts + dimensions per call; bigger parts are split further
LONG_EDGE_PX = 1568
# a part's long side is at most this many text heights (text ≈ 5 px in the image; the text itself is sent as data)
TEXT_HEIGHTS_PER_PART = 300
MAX_PARTS = int(os.getenv("BBS_LLM_MAX_PARTS", "40"))  # Claude calls per drawing

GEOMETRY_HELP = {
    "beam": "width, depth = section B×D; clear_span = support face to face; support_left/right = support widths. "
            "A CONTINUOUS beam (one mark over several spans, e.g. B-1 A-E, or bars marked 'Cont.' through "
            "columns) is ONE member: member_code = the beam mark without the span letter (B-1), clear_span = "
            "face of the first support to face of the last, support_left/right = the end supports, spans = "
            "number of spans, interior_supports = total width of the supports in between; continuous bars are "
            "top/bottom groups (the engine adds stock-length laps), extras at interior supports are 'bars' "
            "groups with their drawn length_mm",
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
    "slab": "span_x, span_y = clear spans; depth = thickness; support_x/support_y = support widths. For flat / PT "
            "slab plans that show steel by zones (main and distribution mesh strips, 'EXTRA A' top / bottom extras, "
            "capital / drop bottom steel): one slab member per slab mark (or 'SLAB' when unmarked, with "
            "span_x/span_y/depth of the slab) and one 'bars' group per drawn zone — dia, spacing_mm, length_mm = "
            "bar length drawn / dimensioned, distribution_mm = width of the zone across the bars, faces 1",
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
1. Don't calculate bars. Give member sizes and bar data as drawn (mm). Never subtract covers, add laps, \
apply anchorage, or compute cut lengths, numbers of bars from spacing, or weights — a rule engine does \
that. If a value is shown only as a calculation on the drawing (e.g. a table total), you may copy it.
2. Every value read from the sheet cites the handles (h) of the texts / dimensions it came from in \
source_handles, with basis / assumed_basis "".
3. Produce a complete BBS input for every member, the way an experienced Indian site engineer would from \
this sheet. When a value the BBS needs is not written (a clear span not dimensioned, a support width, a \
depth only given on the plan, a link zone, an extra bar's length), estimate it: scale it from the grid / \
dimensions on the sheet, take it from the drawing's typical details, sections or general notes, or use \
IS 456 / SP 34 / IS 13920 practice. Say how in basis (geometry) or assumed_basis (bar group), e.g. "span \
scaled from grids 3–4 (6000) less 2 × 115 half columns" or "extra bars to 0.3 L per SP 34". Cite the \
handles the estimate rests on where there are any. Never assume a bar diameter or a number of bars that \
no callout, schedule, typical detail or note on the sheet gives: put that member's gap in missing, with \
the sheet type that normally carries it.
4. Callouts: '4-16Φ', '4#16', '4T16', '4 nos 16 TOR' = 4 bars of 16 mm. '8Φ@150 c/c', '#8@150' = 8 mm at \
150 mm. '2L-8Φ' = 2-legged. 'EF' / 'each face' = both faces. 'T&B' = top and bottom. 'thru' = continuous. \
'%%c' and 'Ø' mean dia. Bar codes in a table (e.g. A = 16#@200) apply where the plan shows that code.
5. One member per distinct mark (B12, C3, F2, P1…); identical members share one entry with count. Use the \
floor/level written on the sheet, else empty. Normalise marks: 'B-12', 'B 12' → 'B12'.
6. General notes: report concrete and steel grades, clear covers by member type, the lap / Ld table by \
concrete grade (as × dia) and anything else that changes detailing.
7. Chairs and other site practice are added by the engine — do not report them.
8. Bar-group numbers go in "values" as {{field, value}} pairs — include only the fields the sheet gives or \
you estimated under rule 3 (plus_one: 1 or 0). Choices not shown are "none"; grades not stated are "".
9. drawing_context (when given) is what the drawing's title block and general notes say: use it (grades,
covers, laps, floor) but cite only handles from this part's items.
10. confidence: 0.95 when read directly and unambiguously, 0.75 when you had to associate text with geometry \
by position or estimated it from clear evidence, 0.5 or less when unsure.
11. Items with "bar" are reinforcement drawn on the drawing (layer, leg lengths in mm, bends). Use them to see
which callout belongs to which bar and where a bar starts and stops: the drawn extent of an extra, curtailed or
bent bar may be given as length_mm (cite the bar's handle). A continuous bar's drawn length is not its cut \
length — the engine adds anchorage and laps.
12. You see one part of a larger drawing. Report every member whose bars or size appear in this part, even \
if its other details are elsewhere (another part fills them in under the same mark).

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
                 "description", "assumed_basis", "source_handles", "confidence"],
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
        "assumed_basis": {"type": "string"},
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
                    "type": "object", "additionalProperties": False, "required": ["key", "value_mm", "basis"],
                    "properties": {"key": {"type": "string", "enum": GEO_KEYS}, "value_mm": {"type": "number"},
                                   "basis": {"type": "string"}}}},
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
class Part:
    """One Claude call: a window of model space, or a paper layout's own text."""
    sheet: str                                          # model region / layout name shown to Claude
    row: str                                            # BbsSheet layout_name the answer belongs to
    window: tuple[float, float, float, float] | None   # model-space window; None = paper only
    items: list[dict]
    index: int = 1
    of: int = 1


def _norm(s: str) -> str:
    if "\\" in s:  # raw MTEXT codes ({\fArial|b0;…}, \P, \H2;) left in TEXT / dimension overrides
        from ezdxf.tools.text import plain_mtext
        s = plain_mtext(s)
    s = s.replace("\\P", "\n").replace("%%c", "Φ").replace("%%C", "Φ").replace("%%d", "°").replace("%%D", "°")
    s = re.sub(r"%%[uUoO]", "", s).replace("%%p", "±").replace("%%P", "±")
    s = re.sub(r"[Øøφ⌀]", "Φ", s)
    return re.sub(r"[ \t]+", " ", s).strip()


def _viewport_windows(doc) -> list[tuple[str, tuple]]:
    """Every paper-space viewport's window into model space: its view centre is relative to the view
    target, so both are added."""
    from ezdxf.math import Vec3

    out = []
    for lay in doc.layouts:
        if lay.name.lower() == "model":
            continue
        for v in lay.query("VIEWPORT"):
            d = v.dxf
            if d.get("id", 0) == 1 or d.get("view_height", 0) <= 0 or not d.get("height") or not d.get("width"):
                continue
            h = d.view_height
            w = h * d.width / d.height
            c = Vec3(d.view_center_point) + Vec3(d.get("view_target_point", (0, 0, 0)))
            out.append((lay.name, (c.x - w / 2, c.y - h / 2, c.x + w / 2, c.y + h / 2)))
    return out


def _area(w) -> float:
    return max(w[2] - w[0], 0) * max(w[3] - w[1], 0)


def _merge(wins: list[tuple]) -> list[tuple]:
    """Windows overlapping by more than half of the smaller one become one (two views of the same plan)."""
    wins = list(wins)
    merged = True
    while merged:
        merged = False
        for i in range(len(wins)):
            for j in range(i + 1, len(wins)):
                a, b = wins[i], wins[j]
                inter = (max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3]))
                if _area(inter) > 0.5 * min(_area(a), _area(b)):
                    wins[i] = (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))
                    del wins[j]
                    merged = True
                    break
            if merged:
                break
    return wins


def _in(i: dict, w) -> bool:
    return w[0] <= i["x"] <= w[2] and w[1] <= i["y"] <= w[3]


def _bbox(items: list[dict], pad: float) -> tuple:
    xs, ys = [i["x"] for i in items], [i["y"] for i in items]
    return (min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad)


def _split(win, items, limit: float | None, depth=0) -> list[tuple[tuple, list[dict]]]:
    """A grid of parts no longer than `limit` per side; a part with more than MAX_ITEMS items is halved
    again. Every item lands in exactly one part."""
    x0, y0, x1, y1 = win
    nx = max(1, math.ceil((x1 - x0) / limit)) if limit else 1
    ny = max(1, math.ceil((y1 - y0) / limit)) if limit else 1
    if nx == ny == 1:
        if len(items) <= MAX_ITEMS or depth >= 4:
            return [(win, items)]
        nx = ny = 2
    dx, dy = (x1 - x0) / nx or 1, (y1 - y0) / ny or 1
    cells: dict[tuple[int, int], list[dict]] = {}
    for i in items:
        gx = min(max(int((i["x"] - x0) / dx), 0), nx - 1)
        gy = min(max(int((i["y"] - y0) / dy), 0), ny - 1)
        cells.setdefault((gx, gy), []).append(i)
    out = []
    for (gx, gy), sub in sorted(cells.items(), key=lambda c: (-c[0][1], c[0][0])):
        cell = (x0 + gx * dx, y0 + gy * dy, x0 + (gx + 1) * dx, y0 + (gy + 1) * dy)
        out += _split(cell, sub, None, depth + 1) if len(sub) > MAX_ITEMS else [(cell, sub)]
    return out


def drawing_scale_mm(doc) -> tuple[float, str | None]:
    """mm per drawing unit. The header's $INSUNITS is often wrong (an mm drawing saved as inches),
    which would scale every size 25.4×; the drawing's own dimensions and text sizes decide."""
    import statistics

    from app.services.takeoff.drawing import units_to_m

    header = units_to_m(doc) * 1000
    msp = doc.modelspace()
    dims = []
    for e in msp.query("DIMENSION"):
        try:
            m = e.get_measurement()
            if isinstance(m, (int, float)) and m > 0:
                dims.append(float(m))
        except Exception:
            continue
        if len(dims) >= 400:
            break
    heights = [e.dxf.height for e in msp.query("TEXT") if e.dxf.get("height", 0) > 0][:2000]
    if len(dims) < 10 or not heights:
        return header, None
    d, h = statistics.median(dims), statistics.median(heights)
    if 150 <= d <= 60000 and 20 <= h <= 2000:
        guess = 1.0          # building drawn in mm: spans in thousands, text ~100–500
    elif 0.15 <= d <= 60 and 0.02 <= h <= 2:
        guess = 1000.0       # drawn in metres
    else:
        return header, None
    if abs(guess - header) / guess < 0.01:
        return header, None
    unit = "mm" if guess == 1.0 else "metres"
    return guess, (f"The drawing's units setting says {header:g} mm per unit, but its dimensions (typical "
                   f"{d:,.0f}) and text sizes show it is drawn in {unit}; read as {unit}.")


# ─── reading method: "cluster" (parts = drawing details) or "standard" (viewport regions on a grid) ───

METHODS = ("cluster", "standard")
PACK_ITEMS = int(os.getenv("BBS_PART_ITEMS", "900"))   # items per call when small details share a call
MAX_BARS_PER_PART = 200
REBAR_LAYER = re.compile(r"STEEL|REBAR|REINF|(?<![A-Z])BARS?(?![A-Z])|MAIN|STIRR|RING|LINK|(?<![A-Z])TIES?(?![A-Z])"
                         r"|EXTRA|DIST|(?<![A-Z])ROD", re.I)


def default_method() -> str:
    m = os.getenv("BBS_READER_DEFAULT", "cluster")
    return m if m in METHODS else "cluster"


def _poly_legs(pts, scale: float) -> tuple[list[float], list[int]]:
    """Legs (mm) and bend angles of a drawn bar, merging collinear segments and dropping
    chamfer noise under 40 mm at the ends."""
    segs: list[list[float]] = []
    for a, b in zip(pts, pts[1:]):
        length = math.dist(a, b) * scale
        if length < 1:
            continue
        ang = math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))
        if segs and abs(((ang - segs[-1][1] + 180) % 360) - 180) < 8:
            segs[-1][0] += length
        else:
            segs.append([length, ang])
    legs = [round(x[0]) for x in segs]
    bends = []
    for s1, s2 in zip(segs, segs[1:]):
        turn = abs(((s2[1] - s1[1] + 180) % 360) - 180)
        bends.append(45 if turn < 67 else 90 if turn < 112 else 135 if turn < 157 else 180)
    while len(legs) > 1 and legs[0] < 40:
        legs.pop(0)
        bends.pop(0)
    while len(legs) > 1 and legs[-1] < 40:
        legs.pop()
        bends.pop()
    return legs, bends


def _bar_items(entities, scale_mm: float) -> list[dict]:
    """Drawn reinforcement (polylines / lines on rebar-like layers) as evidence for Claude: which bar
    a callout belongs to, and the drawn extent of extra, curtailed and bent bars."""
    out = []
    for e in entities:
        t = e.dxftype()
        if t not in ("LWPOLYLINE", "POLYLINE", "LINE") or not REBAR_LAYER.search(e.dxf.layer or ""):
            continue
        try:
            if t == "LINE":
                pts = [(e.dxf.start.x, e.dxf.start.y), (e.dxf.end.x, e.dxf.end.y)]
            elif t == "LWPOLYLINE":
                pts = [(p[0], p[1]) for p in e.get_points("xy")]
            else:
                pts = [(v.dxf.location.x, v.dxf.location.y) for v in e.vertices]
        except Exception:
            continue
        if len(pts) < 2 or len(pts) > 12:
            continue
        legs, bends = _poly_legs(pts, scale_mm)
        if not legs or sum(legs) < 100:
            continue
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        out.append({"h": e.dxf.handle, "bar": {"layer": e.dxf.layer, "len_mm": sum(legs), "segs_mm": legs,
                                               "bends": bends},
                    "x": round((min(xs) + max(xs)) / 2, 1), "y": round((min(ys) + max(ys)) / 2, 1),
                    "pts": [(round(xs[0], 1), round(ys[0], 1)), (round(xs[-1], 1), round(ys[-1], 1))],
                    "sp": "model"})
    return out


def _clusters(items: list[dict], eps: float) -> list[list[dict]]:
    """Single-linkage groups: items closer than `eps` (a bar links through both of its ends and its
    middle) belong to the same drawing detail. Grid hash + union-find; no item is lost or repeated."""
    pts: list[tuple[float, float, int]] = []
    for k, i in enumerate(items):
        pts.append((i["x"], i["y"], k))
        for x, y in i.get("pts") or []:
            pts.append((x, y, k))
    parent = list(range(len(items)))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    grid: dict[tuple[int, int], list[tuple[float, float, int]]] = {}
    for p in pts:
        grid.setdefault((int(p[0] // eps), int(p[1] // eps)), []).append(p)
    for (gx, gy), cell in grid.items():
        near = [q for dx in (-1, 0, 1) for dy in (-1, 0, 1) for q in grid.get((gx + dx, gy + dy), [])]
        for x, y, k in cell:
            rk = find(k)
            for qx, qy, j in near:
                if j != k and abs(qx - x) <= eps and abs(qy - y) <= eps and math.hypot(qx - x, qy - y) <= eps:
                    rj = find(j)
                    if rj != rk:
                        parent[rj] = rk
    groups: dict[int, list[dict]] = {}
    for k, i in enumerate(items):
        groups.setdefault(find(k), []).append(i)
    return list(groups.values())


def _box(items: list[dict], pad: float) -> tuple:
    xs = [x for i in items for x in [i["x"], *[p[0] for p in i.get("pts") or []]]]
    ys = [y for i in items for y in [i["y"], *[p[1] for p in i.get("pts") or []]]]
    return (min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad)


def _union(a, b) -> tuple:
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


def _cluster_parts(items: list[dict], ht: float | None) -> list[tuple[tuple, list[dict]]]:
    """Model space as drawing details: each detail (a beam elevation, a section, a schedule, a slab
    zone) stays whole in one call; small neighbouring details share a call; a detail too big for one
    call is split like the standard method."""
    h = ht or 100.0
    limit = TEXT_HEIGHTS_PER_PART * h
    groups = [(_box(g, 2 * h), g) for g in _clusters(items, 25 * h)]
    # details whose boxes overlap are one detail
    merged = True
    while merged:
        merged = False
        for a in range(len(groups)):
            for b in range(a + 1, len(groups)):
                wa, wb = groups[a][0], groups[b][0]
                if wa[0] <= wb[2] and wb[0] <= wa[2] and wa[1] <= wb[3] and wb[1] <= wa[3]:
                    groups[a] = (_union(wa, wb), groups[a][1] + groups[b][1])
                    del groups[b]
                    merged = True
                    break
            if merged:
                break
    big, small = [], []
    for w, g in groups:
        long_side = max(w[2] - w[0], w[3] - w[1])
        (big if len(g) > PACK_ITEMS or long_side > limit else small).append((w, g))
    parts: list[tuple[tuple, list[dict]]] = []
    for w, g in big:
        parts += _split(w, g, limit)
    # pack small details, nearest first, while the call stays focused and legible
    small.sort(key=lambda x: (-x[0][3], x[0][0]))
    while small:
        w, g = small.pop(0)
        while small:
            k = min(range(len(small)), key=lambda j: _area(_union(w, small[j][0])) - _area(w))
            u = _union(w, small[k][0])
            if len(g) + len(small[k][1]) > PACK_ITEMS or max(u[2] - u[0], u[3] - u[1]) > limit:
                break
            w, g = u, g + small.pop(k)[1]
        parts.append((w, g))
    return parts


def plan_parts(doc, scale_mm: float, method: str = "standard") -> tuple[list[Part], list[str]]:
    """What Claude is sent: model space in legible parts, and each paper layout's own text (title
    block, notes, tables). "cluster": parts are drawing details (with the drawn bars as evidence);
    "standard": the regions paper-space viewports show, plus anything outside them, on a grid."""
    msp = list(doc.modelspace())
    model_items = _items(msp, scale_mm, "model")
    notes: list[str] = []
    parts: list[Part] = []
    if model_items and method == "cluster":
        heights = [i["ht"] for i in model_items if i.get("ht")]
        ht = statistics.median(heights) if heights else None
        model_items += _bar_items(msp, scale_mm)
        model_parts = [("Model", w, g) for w, g in _cluster_parts(model_items, ht)]
        model_parts = [p for p in model_parts if any(i.get("t") or "dim_mm" in i for i in p[2])]
        if len(model_parts) > MAX_PARTS:
            model_parts.sort(key=lambda p: -len(p[2]))
            dropped = model_parts[MAX_PARTS:]
            model_parts = model_parts[:MAX_PARTS]
            notes.append(f"Only the {MAX_PARTS} fullest details of the model space were read; "
                         f"{len(dropped)} with {sum(len(p[2]) for p in dropped)} items were left out.")
        model_parts.sort(key=lambda p: (-p[1][3], p[1][0]))
        for k, (name, w, items) in enumerate(model_parts):
            parts.append(Part(name, "Model", w, items, k + 1, len(model_parts)))
    elif model_items:
        heights = [i["ht"] for i in model_items if i.get("ht")]
        ht = statistics.median(heights) if heights else None
        limit = ht * TEXT_HEIGHTS_PER_PART if ht else None
        regions = _merge([w for _, w in _viewport_windows(doc)])
        left = list(model_items)
        groups = []
        for w in regions:
            mine = [i for i in left if _in(i, w)]
            if mine:
                groups.append(("Model", w, mine))
                ids = {id(i) for i in mine}
                left = [i for i in left if id(i) not in ids]
        if left:
            groups.append(("Model", _bbox(left, (ht or 1) * 5), left))
        model_parts = []
        for name, w, items in groups:
            model_parts += [(name, cell, sub) for cell, sub in _split(w, items, limit)]
        if len(model_parts) > MAX_PARTS:
            model_parts.sort(key=lambda p: -len(p[2]))
            dropped = model_parts[MAX_PARTS:]
            model_parts = model_parts[:MAX_PARTS]
            notes.append(f"Only the {MAX_PARTS} fullest parts of the model space were read; "
                         f"{len(dropped)} parts with {sum(len(p[2]) for p in dropped)} texts were left out.")
            model_parts.sort(key=lambda p: (-p[1][3], p[1][0]))  # top-left first, as a sheet is read
        for k, (name, w, items) in enumerate(model_parts):
            parts.append(Part(name, "Model", w, items, k + 1, len(model_parts)))
    for lay in doc.layouts:
        if lay.name.lower() == "model" or not len(lay):
            continue
        items = _items(lay, scale_mm, "paper")
        if items:
            parts.append(Part(lay.name, lay.name, None, items))
    if parts:
        model_n = sum(1 for p in parts if p.window)
        desc = []
        if model_n:
            bars = sum(1 for p in parts if p.window for i in p.items if "bar" in i)
            desc.append(f"model space in {model_n} {'detail' if method == 'cluster' else 'part'}"
                        f"{'s' * (model_n != 1)} ({sum(len(p.items) for p in parts if p.window) - bars} "
                        f"texts/dimensions{f', {bars} drawn bars' if bars else ''})")
        desc += [f"{p.sheet} (paper, {len(p.items)} texts)" for p in parts if not p.window]
        notes.insert(0, "Drawing split for reading: " + "; ".join(desc) + ".")
    return parts, notes


def _items(entities, scale_mm: float, space: str) -> list[dict]:
    out = []
    for e in entities:
        t = e.dxftype()
        try:
            if t in ("TEXT", "MTEXT"):
                s = _norm(e.dxf.text if t == "TEXT" else e.plain_text())
                if s:
                    p = e.dxf.insert
                    # TEXT has "height", MTEXT "char_height"; asking an entity for the other one raises
                    ht = e.dxf.get("height", 0) if t == "TEXT" else e.dxf.get("char_height", 0)
                    out.append({"h": e.dxf.handle, "t": s, "x": round(p.x, 1), "y": round(p.y, 1), "sp": space,
                                "ht": round(ht or 0, 1)})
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


def _render(doc, entities, win) -> bytes | None:
    import tempfile

    from app.services.takeoff.drawing import render_window_png

    try:
        with tempfile.NamedTemporaryFile(suffix=".png") as f:
            render_window_png(doc, entities, win, f.name, LONG_EDGE_PX)
            return Path(f.name).read_bytes()
    except Exception:
        log.exception("bbs sheet render failed")
        return None


# ─── reading and linking ───────────────────────────────────────────────────


# texts that carry BBS information: bar callouts, spacings, sizes, thicknesses, notes, schedules
_USEFUL = re.compile(
    r"\d\s*(?:nos\.?\s*)?[-#Φ]\s*\d|[#Φ]\s*\d+\s*@|@\s*\d{2,3}|c\s*/\s*c|\d{2,4}\s*[xX×]\s*\d{2,4}|"
    r"\b(?:thk|thick|depth|lap|ld|cover|schedule|notes?|typical|section|detail|extra|cont|top|bottom|bot|"
    r"stirrups?|links?|ties?|ring|chair|dowel|mesh|fe\s?\d{3}|m\s?\d{2})\b", re.I)


def relevance(part: Part) -> int:
    return sum(1 for i in part.items if _USEFUL.search(i.get("t") or ""))


def drawing_budget() -> float:
    try:
        return float(os.getenv("BBS_LLM_DRAWING_BUDGET_USD", "5"))
    except ValueError:
        return 5.0


def parallel_calls() -> int:
    try:
        return max(1, int(os.getenv("BBS_LLM_PARALLEL", "4")))
    except ValueError:
        return 4


def _context(notes: dict, titles: list[str], floor: str) -> dict:
    """What the rest of the drawing says, given to every part so Claude reads it as one sheet."""
    keep = {k: notes[k] for k in ("concrete_grade", "steel_grade", "concrete_grade_by_member", "covers",
                                  "lap_table") if notes.get(k)}
    return {"sheet_titles": titles[:5], "floor": floor, "general_notes": keep}


def _doubtful(answer: dict) -> bool:
    """A part worth a second read by the stronger model: low confidence, or members mostly missing."""
    members = answer.get("members") or []
    if not members:
        return False
    conf = sum(float(m.get("confidence") or 0) for m in members) / len(members)
    gaps = sum(1 for m in members if len(m.get("missing") or []) >= 2 or not m.get("groups"))
    return conf < 0.75 or gaps > len(members) / 2


def read_drawing(db: Session, d: BbsDrawing, doc, sheets_by_layout: dict[str, BbsSheet], floor: str,
                 progress=None, method: str = "standard") -> dict:
    """Claude reads the drawing: first its title block and general notes (paper layouts), then the
    model-space parts — several at once, busiest first, each told what the notes and title say —
    until the per-drawing budget is reached.
    Returns {"members": n, "member_ids": [...], "notes": {...}, "warnings": [...], "info": [...]}.
    Raises llm.LlmError when Claude can't be used at all."""
    from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

    from sqlalchemy import func

    from app.db.models import BbsLlmCall

    scale_mm, units_note = drawing_scale_mm(doc)
    msp = list(doc.modelspace())
    parts, info = plan_parts(doc, scale_mm, method)
    if units_note:
        info.append(units_note)
    useful = [p for p in parts if not p.window or relevance(p) > 0]
    # "cluster": the faster model reads first and doubtful parts go to the stronger one
    first_model = llm.fast_model() if method == "cluster" else None
    escalated = 0
    skipped = len(parts) - len(useful)
    if skipped:
        info.append(f"{skipped} part{'s' * (skipped != 1)} with no bar callouts, sizes or notes "
                    "(e.g. plain grid or column-location plans) were not sent to Claude.")
    useful.sort(key=lambda p: (p.window is not None, -relevance(p)))   # paper notes first, then busiest
    budget = drawing_budget()
    first_call = db.query(func.coalesce(func.max(BbsLlmCall.id), 0)).scalar() or 0
    total = len(useful)

    def spent() -> float:
        return float(db.query(func.coalesce(func.sum(BbsLlmCall.cost_usd), 0))
                     .filter(BbsLlmCall.drawing_id == d.id, BbsLlmCall.id > first_call).scalar() or 0)

    def request(part: Part, context: dict | None) -> tuple[str, bytes | None, set]:
        items = [{k: v for k, v in i.items() if k != "ht"} for i in part.items]
        image = _render(doc, [e for e in msp if _inside(e, part.window)], part.window) if part.window else None
        bars = sorted((i for i in items if "bar" in i), key=lambda i: -i["bar"]["len_mm"])[:MAX_BARS_PER_PART]
        items = [{k: v for k, v in i.items() if k != "pts"} for i in items if "bar" not in i] + [
            {"h": b["h"], "bar": b["bar"], "x": b["x"], "y": b["y"]} for b in bars]
        payload = {"sheet": part.sheet, "space": "model" if part.window else "paper",
                   "part": f"{part.index} of {part.of}", "units_to_mm": scale_mm,
                   "floor_given_at_upload": floor, "items": items}
        if context:
            payload["drawing_context"] = context
        return json.dumps(payload, ensure_ascii=False), image, {i["h"] for i in items}

    def prepare(text: str, image: bytes | None, model_id: str | None = first_model) -> llm.Request:
        return llm.prepare(db, purpose="read_sheet", prompt_version=PROMPT_VERSION, system=SYSTEM, text=text,
                           image_png=image, schema=OUTPUT_SCHEMA, project_id=d.project_id, drawing_id=d.id,
                           model_id=model_id)

    answers: dict[int, tuple[dict, set]] = {}
    errors: list[str] = []
    # 1. title block and general notes first, so every model part knows the grades, covers and title
    paper = [k for k, p in enumerate(useful) if not p.window]
    for k in paper:
        text, image, known = request(useful[k], None)
        req = prepare(text, image)
        answers[k] = (llm.record(db, req, req.send()), known)
        if progress:
            progress(len(answers), total)
    notes: dict = {}
    for a, _ in answers.values():
        _merge_notes(notes, a.get("notes") or {})
    titles = [a.get("sheet_title") for a, _ in answers.values() if a.get("sheet_title")]
    context = _context(notes, titles, floor)

    # 2. the model-space parts, several Claude calls at once. Only the API call runs in the worker
    # threads; images are rendered (the renderer isn't thread-safe), and the cache, budget and cost
    # log handled, here.
    model = [k for k, p in enumerate(useful) if p.window]
    stopped_at = None
    with ThreadPoolExecutor(max_workers=parallel_calls()) as pool:
        pending: dict = {}
        queue = list(model)
        while queue or pending:
            while queue and len(pending) < parallel_calls():
                if budget > 0 and spent() >= budget:
                    stopped_at = len(queue)
                    queue = []
                    break
                k = queue.pop(0)
                text, image, known = request(useful[k], context)
                req = prepare(text, image)
                pending[pool.submit(req.send)] = (k, req, known, text, image)
            if not pending:
                break
            done, _ = wait(list(pending), return_when=FIRST_COMPLETED)
            for f in done:
                k, req, known, text, image = pending.pop(f)
                try:
                    answer = llm.record(db, req, f.result())
                except llm.LlmError as e:
                    if first_model and req.model == first_model:   # the stronger model gets a go
                        answer = {"members": [{"confidence": 0}]}
                    else:
                        errors.append(str(e))
                        continue
                if first_model and req.model == first_model and _doubtful(answer):
                    strong = prepare(text, image, llm.model())
                    pending[pool.submit(strong.send)] = (k, strong, known, text, image)
                    escalated += 1
                    continue
                answers[k] = (answer, known)
                if progress:
                    progress(len(answers) + len(errors), total)
    if method == "cluster":
        info.append(f"Read by drawing detail with {first_model}"
                    + (f"; {escalated} detail(s) read again with {llm.model()} for a surer answer."
                       if escalated else "."))
    if errors and not any(useful[k].window for k in answers):
        raise llm.LlmError(errors[0])
    if errors:
        info.append(f"{len(errors)} part(s) couldn't be read ({errors[0]}); press Read again to retry them.")
    if stopped_at:
        info.append(f"Stopped at USD {spent():.2f} (limit USD {budget:g} per drawing): {stopped_at} less busy "
                    f"part{'s' * (stopped_at != 1)} not read. Raise BBS_LLM_DRAWING_BUDGET_USD to read them.")

    warnings: list[str] = []
    found: list[tuple] = []
    titled: set[str] = set()
    for k in sorted(answers):
        part, (answer, known) = useful[k], answers[k]
        row = sheets_by_layout.get(part.row)
        if row is not None and part.row not in titled and (answer.get("members") or not part.window):
            titled.add(part.row)
            row.sheet_type = answer.get("sheet_type") or row.sheet_type
            row.title = answer.get("sheet_title") or row.title
            row.floor_level = answer.get("floor_level") or row.floor_level or floor or None
            row.confidence = max(row.confidence or 0, 0.85)
        _merge_notes(notes, answer.get("notes") or {})
        for m in answer.get("members") or []:
            found.append((m, row, known, k))
        label = part.sheet if part.of == 1 else f"{part.sheet} part {part.index}"
        warnings += [f"{label}: {a}" for a in (answer.get("assumptions") or [])][:20]
    ids = link(db, d, found, floor, warnings)
    return {"members": len(ids), "member_ids": ids, "notes": notes, "warnings": warnings, "info": info}


def _merge_notes(acc: dict, n: dict) -> None:
    for k in ("concrete_grade", "steel_grade"):
        if n.get(k) and not acc.get(k):
            acc[k] = n[k]
    for k in ("concrete_grade_by_member", "covers", "lap_table", "other"):
        acc.setdefault(k, [])
        for v in n.get(k) or []:
            if v not in acc[k]:
                acc[k].append(v)


def _group(raw: dict, member_type: str, known: set[str], code: str, warnings: list[str]) -> tuple[dict, list] | None:
    handles = [h for h in raw.get("source_handles") or [] if h in known]
    basis = (raw.get("assumed_basis") or "").strip()
    if not handles and not basis:
        warnings.append(f"{code}: '{raw.get('description') or raw.get('role')}' not used — Claude neither cited "
                        "the drawing nor said how it was estimated")
        return None
    if raw.get("role") not in ROLES[member_type]:
        warnings.append(f"{code}: '{raw.get('role')}' isn't a {member_type} bar group — not used")
        return None
    if raw.get("dia") not in STANDARD_DIAS:
        warnings.append(f"{code}: {raw.get('dia')} mm isn't a standard bar size — not used")
        return None
    v = {"role": raw["role"], "dia": raw["dia"], "description": raw.get("description") or None,
         "assumed": basis or None}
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


def link(db: Session, d: BbsDrawing, found: list, floor: str, warnings: list[str]) -> list[int]:
    """Claude's answers for every part become facts on members. Parts of one drawing are merged first:
    a member seen in several parts gets one size and each bar group once (as often as any one part
    shows it). Returns the ids of the members this drawing describes."""
    version = f"{llm.model()}/{PROMPT_VERSION}"
    merged: dict[tuple, dict] = {}
    for raw, sheet, known, part in found:
        mtype = raw.get("member_type")
        code = re.sub(r"[\s\-_]", "", (raw.get("member_code") or "").upper())
        if mtype not in ROLES or not code:
            continue
        fl = (raw.get("floor_level") or floor or "").strip().upper()
        acc = merged.setdefault((mtype, code, fl), {"count": 1, "sheet": sheet, "geo": {}, "geo_assumed": {},
                                                     "groups": {}, "missing": {}, "conf": []})
        conf = min(max(float(raw.get("confidence") or 0.75), 0), 1)
        acc["conf"].append(conf)
        acc["count"] = max(acc["count"], int(raw.get("count") or 1))
        cited = [h for h in raw.get("source_handles") or [] if h in known]
        for g in raw.get("geometry") or []:
            k, val, basis = g.get("key"), g.get("value_mm"), (g.get("basis") or "").strip()
            if k not in GEO_KEYS or val is None:
                continue
            if basis:
                acc["geo_assumed"].setdefault(k, (val, basis))
            elif k not in acc["geo"] or conf > acc["geo"][k][1]:
                acc["geo"][k] = (val, conf if cited else min(conf, 0.5), cited)
        per_part: dict[str, list] = {}
        for g in raw.get("groups") or []:
            res = _group(g, mtype, known, code, warnings)
            if res:
                value, handles = res
                c = min(max(float(g.get("confidence") or conf), 0), 1)
                if value.get("assumed"):
                    c = min(max(c, 0.6), 0.85)  # flagged for review anyway; don't block it as unreadable
                key = json.dumps({k: x for k, x in value.items() if k not in ("description", "assumed")},
                                 sort_keys=True)
                per_part.setdefault(key, []).append((value, handles, c))
        for key, items in per_part.items():
            if len(items) > len(acc["groups"].get(key, [])):
                acc["groups"][key] = items
        for miss in raw.get("missing") or []:
            acc["missing"].setdefault(miss["needs"], miss)

    touched: list[BbsMember] = []
    for (mtype, code, fl), acc in merged.items():
        m = db.query(BbsMember).filter_by(project_id=d.project_id, member_type=mtype, member_code=code,
                                          floor_level=fl).first()
        if m is None:
            m = BbsMember(project_id=d.project_id, member_type=mtype, member_code=code, floor_level=fl,
                          count=max(acc["count"], 1), source="drawing", created_by_id=d.uploaded_by_id)
            db.add(m)
            db.flush()
        for f in db.query(BbsMemberFact).filter_by(member_id=m.id, source_drawing_id=d.id):
            if f.extractor != "user":   # re-reading a drawing replaces its own earlier facts
                f.status = "superseded"
        sheet = acc["sheet"]
        conf = max(acc["conf"]) if acc["conf"] else 0.75

        def fact(ft, value, handles, c, extractor="llm"):
            db.add(BbsMemberFact(member_id=m.id, fact_type=ft, value_json=value, source_drawing_id=d.id,
                                 source_sheet_id=sheet.id if sheet else None, source_handles_json=handles,
                                 confidence=c, extractor=extractor, extractor_version=version))

        if acc["geo"]:
            handles = sorted({h for _, _, hs in acc["geo"].values() for h in hs})
            fact("geometry", {k: v for k, (v, _, _) in acc["geo"].items()}, handles,
                 min(c for _, c, _ in acc["geo"].values()))
        est = {k: vb for k, vb in acc["geo_assumed"].items() if k not in acc["geo"]}
        if est:
            fact("geometry_assumed", {"values": {k: v for k, (v, _) in est.items()},
                                      "basis": {k: b for k, (_, b) in est.items()}}, [], min(conf, 0.75))
        for items in acc["groups"].values():
            for value, handles, c in items:
                fact(service.fact_type_for(mtype, value["role"]), value, handles, c)
        for miss in acc["missing"].values():
            fact("missing_info", {"needs": miss["needs"], "typical_sheet_types": miss["typical_sheet_types"]}, [], conf)
        touched.append(m)
    db.flush()
    for m in touched:
        service.refresh_status(db, m)
    return [m.id for m in touched]


def main(argv: list[str]) -> int:
    """Smoke test on a server with ANTHROPIC_API_KEY set:
        python -m app.services.bbs.ai_reader drawing.dxf   (or .dwg)
    Reads the drawing with Claude into a throwaway database and prints members, notes and cost."""
    import tempfile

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
