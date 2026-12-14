"""Bar shapes (IS 2502 / SP 34 style) and their cut lengths, for bars of any member.

Dimensions a, b, c are the outer dimensions of the bent bar as drawn (for rings and links the
outer sides of the bar). Deductions per bend and hook allowances come from the conventions."""
from __future__ import annotations

import math

from ..conventions import Conventions

SHAPES = ("straight", "l_bar", "u_bar", "crank", "ring", "link", "hook_180", "spiral", "other")


def cut_length(shape: str, d: int, a: float | None, b: float | None, c: float | None, conv: Conventions,
               bar_length: float | None = None, element: str | None = None) -> tuple[float | None, str]:
    """Cut length in mm and how it was found. None if the shape lacks a dimension it needs.
    element picks the preset's bend deduction for that element (else the general one)."""
    bd = conv.bend_d(element)
    ded = bd * d                                    # per 90-degree bend
    if bar_length and shape in ("straight", "other"):
        return bar_length, "length as dimensioned"
    if shape == "straight":
        return (a, "A") if a else (None, "straight bar without a length")
    if shape == "l_bar":
        if a and b:
            return a + b - ded, f"A + B - {bd:g}d"
        return None, "L-bar needs A and B"
    if shape == "u_bar":
        if a and b:
            leg2 = c if c else a
            return a + b + leg2 - 2 * ded, f"A + B + C - 2 x {bd:g}d"
        return None, "U-bar needs its legs and its length"
    if shape == "crank":
        if a and b:
            n = int(c) if c else 2
            return a + n * 0.42 * b, f"L + {n} x 0.42 H (45-degree cranks)"
        return None, "crank needs the length and the crank height"
    if shape == "ring":
        if a and b:
            hook = conv.column_ring_hook_d * d
            return 2 * (a + b) + 2 * hook - conv.column_ring_bends * ded, "2(A+B) + 2 hooks - bends"
        return None, "ring needs both sides"
    if shape == "link":
        if a:
            return a + 2 * conv.column_link_hook_d * d - conv.column_link_bends * ded, "A + 2 hooks - bends"
        return None, "link needs its length"
    if shape == "hook_180":
        if a:
            return a + 2 * 9 * d, "A + 2 x 9d (180-degree hooks)"
        return None, "hooked bar needs its length"
    if shape == "spiral":
        if a and b and c:       # a = helix dia, b = pitch, c = height
            turns = c / b
            return turns * math.hypot(math.pi * a, b), "turns x sqrt((pi D)^2 + p^2)"
        return None, "spiral needs dia, pitch and height"
    return (bar_length, "length as dimensioned") if bar_length else (None, f"shape '{shape}' without a length")


def bar_count(count: int | None, spacing: float | None, distribution: float | None) -> int | None:
    if count:
        return count
    if spacing and spacing > 0 and distribution and distribution > 0:
        return math.floor(distribution / spacing + 1e-6) + 1
    return None
