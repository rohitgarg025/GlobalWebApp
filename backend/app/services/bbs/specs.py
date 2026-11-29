"""A drawing's BBS specs, read from the drawing itself.

There are no project-level BBS settings in the app: each drawing's BBS uses
  1. what its own general notes say (concrete / steel grade, covers, lap table), then
  2. for anything it doesn't say, the general notes of another drawing of the same project
     (a beam detail sheet usually refers to the notes on the GA sheet), then
  3. IS defaults (IS 456 / IS 2502 / IS 13920 / SP 34),
and every value says which of the three it came from, so the BBS lists its assumptions.
"""
from __future__ import annotations

from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.db.models import BbsDrawing
from app.services.bbs.calc.settings import BbsSettings

TYPE_LABEL = {"beam": "beams", "column": "columns", "footing": "footings", "raft": "raft", "pedestal": "pedestals",
              "pit": "pits", "slab": "slabs", "wall": "walls", "staircase": "staircases", "other": "other members"}


def _grade(g) -> str | None:
    g = (g or "").upper().replace("-", "").replace(" ", "")
    return g if g.startswith("M") and g[1:].isdigit() else None


def _steel(st) -> str | None:
    st = (st or "").replace(" ", "")
    if not st.lower().startswith("fe"):
        return None
    return "Fe" + st[2:].upper()


def drawing_specs(db: Session, d: BbsDrawing, member_types: set[str] | None = None) -> tuple[BbsSettings, list[dict]]:
    """The settings a drawing's BBS is calculated with, and the list of specs with their source."""
    base = BbsSettings()
    own = d.notes_json or {}
    others = (db.query(BbsDrawing).filter(BbsDrawing.project_id == d.project_id, BbsDrawing.id != d.id,
                                         BbsDrawing.status == "done", BbsDrawing.notes_json.isnot(None))
              .order_by(BbsDrawing.id.desc()).all())
    specs: list[dict] = []
    data = base.model_dump()

    def pick(getter):
        """(value, source, from) from this drawing, another drawing, or None."""
        v = getter(own)
        if v:
            return v, "drawing", "this drawing's general notes"
        for o in others:
            v = getter(o.notes_json or {})
            if v:
                return v, "project", f"general notes on {o.filename}"
        return None, "default", ""

    def add(item, value, source, frm, default_basis):
        specs.append({"item": item, "value": value, "source": source,
                      "basis": frm if source != "default" else default_basis})

    g, src, frm = pick(lambda n: _grade(n.get("concrete_grade")))
    if g:
        data["concrete_grade"] = g
    add("Concrete grade", data["concrete_grade"], src, frm, "not stated on the drawings — IS default assumed")

    st, src, frm = pick(lambda n: _steel(n.get("steel_grade")))
    if st:
        data["steel_grade"] = st
    add("Steel grade", data["steel_grade"], src, frm, "not stated on the drawings — IS default assumed")

    by_type, src, frm = pick(lambda n: {x["member_type"]: _grade(x.get("grade"))
                                        for x in n.get("concrete_grade_by_member") or [] if _grade(x.get("grade"))})
    if by_type:
        data["concrete_grade_by_type"] = by_type
        for t, gr in sorted(by_type.items()):
            add(f"Concrete grade, {TYPE_LABEL.get(t, t)}", gr, src, frm, "")

    types = sorted(member_types or set()) or ["beam", "column", "slab"]
    covers = dict(data["cover_mm"])
    for t in types:
        c, src, frm = pick(lambda n, t=t: next((x["cover_mm"] for x in n.get("covers") or []
                                                if x.get("member_type") == t and x.get("cover_mm")), None))
        if c:
            covers[t] = c
        add(f"Clear cover, {TYPE_LABEL.get(t, t)}", f"{covers.get(t, 0):g} mm", src, frm,
            "not stated — IS 456 Table 16, moderate exposure")
    data["cover_mm"] = covers

    laps, src, frm = pick(lambda n: {_grade(x.get("grade")): x["factor_d"] for x in n.get("lap_table") or []
                                     if _grade(x.get("grade")) and x.get("factor_d")})
    if laps:
        data["lap_rule"] = {**data["lap_rule"], "mode": "table", "table": laps}
        add("Lap length", ", ".join(f"{k}: {v:g}d" for k, v in sorted(laps.items())), src, frm, "")
    else:
        add("Lap length", "max(Ld, 30φ) tension, Ld from IS 456 cl. 26.2.1", "default", "",
            "no lap table on the drawings — IS 456 cl. 26.2.5 assumed")

    try:
        settings = BbsSettings(**data)
    except ValidationError:
        settings = base
        specs = [{**s, "source": "default", "basis": "value on the drawing not understood — IS default used"}
                 for s in specs]

    for item, value, basis in [
        ("Bend deductions", "1d per 45°, 2d per 90°, 3d per 135°, 4d per 180°", "IS 2502 / SP 34 practice"),
        ("Hooks on links and ties", "135°, extension 6d but not less than 65 mm", "IS 13920:2016"),
        ("Beam end anchorage", "Ld + 10φ beyond the support face, at least an 8φ leg", "IS 13920 cl. 6.2.5"),
        ("Stock bar length", f"{settings.stock_length_mm / 1000:g} m; longer bars get laps", "site practice"),
        ("Cut lengths", f"rounded to the nearest {settings.rounding_mm:g} mm", "site practice"),
        ("Unit weight", "d² / 162 kg per m", "IS 1786"),
    ]:
        specs.append({"item": item, "value": value, "source": "standard", "basis": basis})
    return settings, specs
