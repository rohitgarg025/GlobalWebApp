"""BBS calculation engine: MemberSpec + BbsSettings → BarRows with a trace.

Pure and deterministic: no database, no network, no AI. The same input always gives the
same rows, and ENGINE_VERSION is stored on every run so old results can be reproduced.
"""
from __future__ import annotations

from collections import defaultdict

from pydantic import BaseModel, Field

from app.services.bbs.calc.members import MemberSpec, Piece, detail, flag
from app.services.bbs.calc.rules import Trace, lap_length, round2, round_to, stock_laps, unit_weight
from app.services.bbs.calc.settings import BbsSettings
from app.services.bbs.calc.shapes import ShapeError, get_shape

ENGINE_VERSION = "1.1.0"  # 1.1: rows built on estimated values carry an "assumed" flag


class BarRow(BaseModel):
    member_code: str
    member_type: str
    floor_level: str = ""
    bar_mark: str
    role: str
    description: str
    shape_key: str
    shape_code: str
    params: dict[str, float]
    dia_mm: int
    nos_per_member: int
    members: int
    nos: int                     # total bars = nos_per_member × members
    laps: int = 0
    pieces_mm: list[float] = Field(default_factory=list)
    cut_length_mm: float
    total_length_m: float
    unit_weight_kg_m: float
    weight_kg: float
    confidence: float = 1.0
    source_fact_id: int | None = None
    flags: list[dict] = Field(default_factory=list)
    trace: list[dict] = Field(default_factory=list)


def generate(members: list[MemberSpec], settings: BbsSettings) -> list[BarRow]:
    rows: list[BarRow] = []
    for m in members:
        for k, p in enumerate(detail(m, settings), start=1):
            rows.append(finish(m, p, p.mark or f"{m.member_code}-{k}", settings))
    return rows


def finish(m: MemberSpec, p: Piece, mark: str, s: BbsSettings) -> BarRow:
    """Cut length (shape + laps for long bars), rounding, length and weight of one row."""
    t = Trace()
    t.steps = list(p.trace)
    flags = list(p.flags)
    if p.dia not in s.allowed_dias:
        flags.append(flag("dia", f"{p.dia} mm isn't an allowed bar size ({', '.join(map(str, s.allowed_dias))})",
                          "error"))
    if p.confidence < s.confidence_review:
        flags.append(flag("low_confidence", f"Read with low confidence ({p.confidence:.2f}) — verify", "error"))
    elif p.confidence < s.confidence_auto:
        flags.append(flag("check_confidence", f"Confidence {p.confidence:.2f} — check against the drawing"))

    shape = get_shape(p.shape)
    try:
        params = shape.check(p.params)
        raw = shape.cut_length(params, p.dia, s, t)
    except ShapeError as e:
        params, raw = p.params, 0.0
        flags.append(flag("shape", str(e), "error"))

    laps, pieces = 0, [raw]
    if p.forced_laps:
        lap = lap_length(p.dia, s, p.compression_lap, t, m.member_type)
        laps = p.forced_laps
        raw += laps * lap
        t.add("Laps given (construction lifts / closing lap)", "L += n·lap", raw, laps=laps, lap=lap)
        pieces = [raw]
    elif p.forced_laps is None and raw > s.stock_length_mm and shape.key != "link":
        lap = lap_length(p.dia, s, p.compression_lap, t, m.member_type)
        try:
            laps, pieces = stock_laps(raw, s.stock_length_mm, lap)
            raw += laps * lap
            t.add("Laps for bars longer than stock", "n = ⌈(L − S)/(S − lap)⌉; L += n·lap", raw,
                  stock=s.stock_length_mm, lap=lap, laps=laps)
        except ValueError as e:
            flags.append(flag("lap", str(e), "error"))

    cut = round_to(raw, s.rounding_mm) if raw > 0 else 0
    t.add("Rounding", f"to nearest {s.rounding_mm:g} mm", cut, raw=raw)
    total_nos = p.nos_per_member * m.count
    total_m = round(cut * total_nos / 1000, 3)
    uw = unit_weight(p.dia)
    weight = round2(total_m * uw)
    t.add("Total length", "nos × members × cut / 1000", total_m, nos=p.nos_per_member, members=m.count, cut=cut)
    t.add("IS 1786 weight", "W = total length × d²/162", weight, d=p.dia, unit_weight=uw)

    return BarRow(
        member_code=m.member_code, member_type=m.member_type, floor_level=m.floor_level, bar_mark=mark,
        role=p.role, description=p.description, shape_key=shape.key, shape_code=shape.code(s),
        params=params, dia_mm=p.dia, nos_per_member=p.nos_per_member, members=m.count, nos=total_nos,
        laps=laps, pieces_mm=[round(x, 1) for x in pieces], cut_length_mm=cut, total_length_m=total_m,
        unit_weight_kg_m=round(uw, 3), weight_kg=weight, confidence=p.confidence,
        source_fact_id=p.source_fact_id, flags=flags, trace=t.to_list(),
    )


def recompute(row: dict, s: BbsSettings) -> BarRow:
    """Re-run the arithmetic for an engineer-edited row (shape, params, dia, nos)."""
    m = MemberSpec(member_type=row["member_type"], member_code=row["member_code"],
                   floor_level=row.get("floor_level") or "", count=int(row.get("members") or 1))
    t = Trace()
    t.add("Engineer override", "values entered on the BBS", row.get("bar_mark"))
    p = Piece(role=row.get("role") or "custom", description=row.get("description") or "",
              shape=row["shape_key"], params=row["params"], dia=int(row["dia_mm"]),
              nos_per_member=int(row["nos_per_member"]), trace=t.to_list(),
              source_fact_id=row.get("source_fact_id"))
    return finish(m, p, row["bar_mark"], s)


def totals(rows: list[BarRow | dict]) -> dict:
    by_member: dict[str, float] = defaultdict(float)
    by_dia: dict[int, dict] = {}
    by_type: dict[str, float] = defaultdict(float)
    for r in rows:
        r = r if isinstance(r, dict) else r.model_dump()
        key = f"{r.get('floor_level') or ''} {r['member_code']}".strip()
        by_member[key] += r["weight_kg"]
        d = by_dia.setdefault(r["dia_mm"], {"dia_mm": r["dia_mm"], "length_m": 0.0, "weight_kg": 0.0})
        d["length_m"] += r["total_length_m"]
        d["weight_kg"] += r["weight_kg"]
        by_type[r["member_type"]] += r["weight_kg"]
    total = sum(by_member.values())
    return {
        "by_member": {k: round2(v) for k, v in by_member.items()},
        "by_dia": [{"dia_mm": d, "length_m": round(v["length_m"], 3), "weight_kg": round2(v["weight_kg"])}
                   for d, v in sorted(by_dia.items())],
        "by_member_type": {k: round2(v) for k, v in by_type.items()},
        "total_kg": round2(total),
        "total_mt": round(total / 1000, 3),
    }
