"""Code formulas (IS 456, IS 2502, SP 34, IS 13920, IS 1786). All lengths in mm.

Each function returns a value and records how it got there on a `Trace`, so every number
on a BBS row can be explained.
"""
from __future__ import annotations

import math
from decimal import ROUND_HALF_UP, Decimal

from app.services.bbs.calc.settings import TAU_BD_PLAIN, BbsSettings


class Trace:
    """Ordered list of calculation steps: which rule, which inputs, which result."""

    def __init__(self) -> None:
        self.steps: list[dict] = []

    def add(self, rule: str, formula: str, value, **inputs) -> None:
        self.steps.append({
            "rule": rule, "formula": formula,
            "inputs": {k: _num(v) for k, v in inputs.items()}, "value": _num(value),
        })

    def to_list(self) -> list[dict]:
        return list(self.steps)


def _num(v):
    if isinstance(v, float):
        return round(v, 3)
    return v


def unit_weight(dia: float) -> float:
    """kg/m of a round bar (IS 1786, density 7850 kg/m³): d² / 162."""
    return dia * dia / 162.0


def tau_bd(s: BbsSettings, compression: bool = False, member_type: str | None = None) -> float:
    t = TAU_BD_PLAIN[s.grade(member_type)]
    if s.deformed_bars:
        t *= 1.6
    if compression:
        t *= 1.25
    return t


def development_length(dia: float, s: BbsSettings, compression: bool = False, trace: Trace | None = None,
                       member_type: str | None = None) -> float:
    """IS 456 cl. 26.2.1: Ld = φ · 0.87 fy / (4 τbd)."""
    t = tau_bd(s, compression, member_type)
    ld = dia * 0.87 * s.fy / (4 * t)
    if trace:
        trace.add("IS 456 cl. 26.2.1 development length", "Ld = φ·0.87·fy / (4·τbd)", ld,
                  phi=dia, fy=s.fy, tau_bd=t, grade=s.grade(member_type),
                  deformed=s.deformed_bars, compression=compression)
    return ld


def lap_length(dia: float, s: BbsSettings, compression: bool = False, trace: Trace | None = None,
               member_type: str | None = None) -> float:
    r = s.lap_rule
    if r.mode == "flat":
        lap = r.flat_factor * dia
        if trace:
            trace.add("Lap length (project flat rule)", "lap = k·φ", lap, k=r.flat_factor, phi=dia)
        return lap
    grade = s.grade(member_type)
    if r.mode == "table" and grade in r.table:
        lap = r.table[grade] * dia
        if trace:
            trace.add("Lap length (drawing lap table)", "lap = k·φ for the concrete grade", lap,
                      k=r.table[grade], grade=grade, phi=dia)
        return lap
    ld = development_length(dia, s, compression, trace, member_type)
    min_d = r.compression_min_d if compression else r.tension_min_d
    lap = max(ld, min_d * dia)
    if trace:
        kind = "compression" if compression else "tension"
        trace.add(f"IS 456 cl. 26.2.5.1 lap ({kind})", f"lap = max(Ld, {min_d:g}φ)", lap, Ld=ld, phi=dia)
    return lap


def bend_deduction(dia: float, angle: int, s: BbsSettings) -> float:
    return float(s.bend_deductions_d.get(str(int(angle)), 0)) * dia


def link_hook(dia: float, s: BbsSettings) -> float:
    """135° stirrup / tie hook extension: k·d, not less than the minimum."""
    return max(s.hooks.link_hook_ext_d * dia, s.hooks.link_hook_min_mm)


def count_by_spacing(length: float, spacing: float) -> int:
    """Bars at a spacing over a length, both ends included: ⌈L / s⌉ + 1."""
    if spacing <= 0:
        raise ValueError("Spacing must be positive")
    if length <= 0:
        return 1
    return math.ceil(round(length / spacing, 9)) + 1


def round_to(value: float, step: float) -> float:
    """Round half up to a multiple of `step` (e.g. 5 mm)."""
    q = (Decimal(str(value)) / Decimal(str(step))).quantize(Decimal(1), rounding=ROUND_HALF_UP)
    out = float(q * Decimal(str(step)))
    return int(out) if out.is_integer() else out


def round2(value: float) -> float:
    return float(Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def stock_laps(length: float, stock: float, lap: float) -> tuple[int, list[float]]:
    """Laps needed to make a bar of `length` from `stock`-long bars.

    n = ⌈(L − S) / (S − lap)⌉ ; pieces are n full stock bars and one remainder."""
    if length <= stock:
        return 0, [length]
    if lap >= stock:
        raise ValueError("Lap length is not shorter than the stock length")
    n = math.ceil(round((length - stock) / (stock - lap), 9))
    total = length + n * lap
    return n, [stock] * n + [round(total - n * stock, 1)]
