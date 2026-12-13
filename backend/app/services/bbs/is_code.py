"""Indian Standard values used when the drawing does not give them (IS 456:2000, SP 34:1987).

Order of precedence for every value in the BBS: the drawing, then these, then an assumption.
Each function returns (value, basis text) so the row can say where its number came from.
"""
from __future__ import annotations

import math
import re

# IS 456 Table 26.2.1.1: design bond stress for plain bars in tension (N/mm2) by concrete grade
_TBD = {15: 1.0, 20: 1.2, 25: 1.4, 30: 1.5, 35: 1.7, 40: 1.9}


def grade_from_text(text: str, default: int | None = None) -> int | None:
    """'M25' / 'M 30' in a note -> 25 / 30 (the largest one found for slabs/beams if several)."""
    found = [int(g) for g in re.findall(r"\bM\s?(\d{2})\b", text or "")]
    return max(found) if found else default


def steel_from_text(text: str, default: int | None = None) -> int | None:
    """'Fe 550D' / 'Fe500' -> 550 / 500."""
    m = re.search(r"Fe\s?(\d{3})", text or "", re.I)
    return int(m.group(1)) if m else default


def ld_d(fck: int, fy: int, rounding: str = "up") -> tuple[float, str]:
    """Development length in bar diameters, IS 456 cl 26.2.1: Ld = phi*sigma_s / (4*tau_bd),
    sigma_s = 0.87 fy, tau_bd from Table 26.2.1.1 increased 60 % for deformed bars (cl 26.2.1.1)."""
    tbd = _TBD.get(fck, _TBD[min(_TBD, key=lambda g: abs(g - fck))]) * 1.6
    n = 0.87 * fy / (4 * tbd)
    n = round(n) if rounding == "nearest" else math.ceil(n)      # consultants differ: JAG rounds up, JWC to nearest
    return n, f"IS 456 cl 26.2.1: Ld = 0.87fy/(4x1.6tbd) = {n}d (M{fck}, Fe{fy}, rounded {rounding})"


def lap_d(fck: int, fy: int, rounding: str = "up") -> tuple[float, str]:
    """Tension lap, IS 456 cl 26.2.5.1(c): the larger of Ld and 30 phi."""
    ld, _ = ld_d(fck, fy, rounding)
    n = max(ld, 30)
    return n, f"IS 456 cl 26.2.5.1: lap = max(Ld, 30d) = {n:g}d"


def slab_cover(exposure: str = "mild") -> tuple[float, str]:
    """Nominal cover, IS 456 Table 16 (cl 26.4.2.2 allows 5 mm less for bars up to 12 mm in mild
    exposure; the table value is used)."""
    c = {"mild": 20, "moderate": 30, "severe": 45, "very severe": 50, "extreme": 75}.get(exposure, 20)
    return c, f"IS 456 Table 16: nominal cover {c} mm ({exposure} exposure)"


def min_steel_spacing(dia: int, thickness: float, fy: int = 500) -> tuple[int, str]:
    """Spacing of `dia` bars giving the IS 456 cl 26.5.2.1 minimum steel (0.12 % of bD for HYSD,
    0.15 % for mild steel), capped by cl 26.3.3(b)(2): 5D or 450 mm. Rounded down to 25 mm."""
    pct = 0.12 if fy >= 415 else 0.15
    area = math.pi * dia * dia / 4
    s = 1000 * area / (pct / 100 * 1000 * thickness)
    s = min(s, 5 * thickness, 450)
    s = int(s // 25 * 25)
    return s, f"IS 456 cl 26.5.2.1: min steel {pct}% of bD at D={thickness:g} -> {dia}@{s} (max 5D / 450, cl 26.3.3)"


def bend_deduction(angle: float) -> tuple[float, str]:
    """Bend deduction in bar diameters, SP 34 practice: 45 deg 1d, 90 deg 2d, 135 deg 3d."""
    d = {45: 1.0, 90: 2.0, 135: 3.0}.get(round(angle), 2.0)
    return d, f"SP 34: {round(angle)} deg bend deduction {d:g}d"


CRANK_FACTOR = 0.42      # SP 34: extra length of a 45 deg crank = 0.42 x crank height


def beam_stirrup_rule(depth: float, min_long_dia: int = 12, cover: float = 25) -> tuple[float, int, int, str]:
    """IS 13920:2016 cl 6.3.5 when the drawing gives no stirrup spacing: over 2d from each support
    face, spacing <= min(d/4, 8 x smallest longitudinal bar, 100); elsewhere <= d/2.
    d taken as D - cover - 25. Returns (end zone length mm, end spacing, middle spacing, basis)."""
    d = depth - cover - 25
    s_end = int(min(d / 4, 8 * min_long_dia, 100) // 25 * 25) or 75
    s_mid = int(min(d / 2, 300) // 25 * 25)
    return 2 * d, s_end, s_mid, (f"IS 13920 cl 6.3.5: @{s_end} over 2d = {2 * d:.0f} from each support, "
                                 f"@{s_mid} elsewhere (d = {d:.0f})")
