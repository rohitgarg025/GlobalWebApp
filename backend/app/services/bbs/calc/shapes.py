"""Bar shapes (IS 2502 schedule shapes; codes configurable, BS 8666-style by default).

Each shape knows its parameters, its cut length and a small SVG sketch for the grid and
exports. Parameters are outer dimensions of the bent bar except for links, whose `A`/`B`
are the centreline sides a = B − 2c − φ, b = D − 2c − φ.
"""
from __future__ import annotations

import math

from app.services.bbs.calc.rules import Trace, bend_deduction, link_hook
from app.services.bbs.calc.settings import BbsSettings


class ShapeError(ValueError):
    pass


class Shape:
    key = ""
    name = ""
    params: tuple[str, ...] = ()
    optional: tuple[str, ...] = ()

    def code(self, s: BbsSettings) -> str:
        return s.shape_codes.get(self.key, self.key)

    def check(self, p: dict) -> dict:
        out = {}
        for k in self.params:
            if p.get(k) is None:
                raise ShapeError(f"{self.name}: dimension {k} is missing")
            out[k] = float(p[k])
            if out[k] < 0:
                raise ShapeError(f"{self.name}: dimension {k} can't be negative")
        for k in self.optional:
            if p.get(k) is not None:
                out[k] = float(p[k])
        return out

    def cut_length(self, p: dict, dia: float, s: BbsSettings, trace: Trace) -> float:
        raise NotImplementedError

    def svg(self, p: dict) -> str:
        raise NotImplementedError


def _svg(body: str) -> str:
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 60" width="120" height="60" '
            'fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" '
            'stroke-linejoin="round" font-family="sans-serif" font-size="10">' + body + "</svg>")


def _label(x, y, text, anchor="middle") -> str:
    return f'<text x="{x}" y="{y}" fill="currentColor" stroke="none" text-anchor="{anchor}">{text}</text>'


def _fmt(v) -> str:
    return f"{v:g}" if isinstance(v, (int, float)) else str(v)


class Straight(Shape):
    key, name = "straight", "Straight"
    params = ("A",)
    optional = ("hooks",)   # number of 180° end hooks (0–2)

    def cut_length(self, p, dia, s, trace):
        hooks = int(p.get("hooks") or 0)
        L = p["A"] + hooks * s.hooks.hook_180_d * dia
        trace.add("Shape straight", "L = A + n·hook180", L, A=p["A"], n=hooks,
                  hook180=s.hooks.hook_180_d * dia)
        return L

    def svg(self, p):
        return _svg('<path d="M10 32 H110"/>' + _label(60, 24, f"A={_fmt(p['A'])}"))


class LBar(Shape):
    key, name = "l_bar", "L-bar"
    params = ("A", "B")

    def cut_length(self, p, dia, s, trace):
        bd = bend_deduction(dia, 90, s)
        L = p["A"] + p["B"] - bd
        trace.add("Shape L-bar (IS 2502)", "L = A + B − 1×(90° deduction)", L, A=p["A"], B=p["B"], bd90=bd)
        return L

    def svg(self, p):
        return _svg('<path d="M14 10 V48 H110"/>' + _label(22, 26, f"A={_fmt(p['A'])}", "start")
                    + _label(62, 42, f"B={_fmt(p['B'])}"))


class UBar(Shape):
    key, name = "u_bar", "U-bar"
    params = ("A", "B", "C")

    def cut_length(self, p, dia, s, trace):
        bd = bend_deduction(dia, 90, s)
        L = p["A"] + p["B"] + p["C"] - 2 * bd
        trace.add("Shape U-bar (IS 2502)", "L = A + B + C − 2×(90° deduction)", L,
                  A=p["A"], B=p["B"], C=p["C"], bd90=bd)
        return L

    def svg(self, p):
        return _svg('<path d="M12 12 V46 H108 V12"/>' + _label(20, 30, _fmt(p['A']), "start")
                    + _label(60, 40, f"B={_fmt(p['B'])}") + _label(100, 30, _fmt(p['C']), "end"))


class Crank(Shape):
    """Bent-up (cranked) bar: horizontal length A, crank height H, n 45° cranks, and
    optional 90° end legs B at both ends."""
    key, name = "crank", "Crank bar"
    params = ("A", "H")
    optional = ("n", "B")

    def cut_length(self, p, dia, s, trace):
        n = int(p.get("n") or 2)
        legs = p.get("B") or 0
        L = p["A"] + n * 0.42 * p["H"]
        if legs:
            L += 2 * legs - 2 * bend_deduction(dia, 90, s)
        trace.add("Shape crank (SP 34)", "L = A + n·0.42·H (+ 2B − 2×90° deduction)", L,
                  A=p["A"], H=p["H"], n=n, B=legs)
        return L

    def svg(self, p):
        return _svg('<path d="M8 44 H34 L50 18 H70 L86 44 H112"/>'
                    + _label(60, 12, f"A={_fmt(p['A'])}") + _label(60, 56, f"H={_fmt(p['H'])}"))


class Link(Shape):
    """Closed rectangular stirrup / tie with two 135° hooks."""
    key, name = "link", "Closed link"
    params = ("A", "B")

    def cut_length(self, p, dia, s, trace):
        a, b = p["A"], p["B"]
        hook = link_hook(dia, s)
        if s.link_formula == "full":
            R = s.bend_radius_d * dia + dia / 2
            L = 2 * (a + b) - 8 * R + 3 * math.pi * R + 2 * hook
            trace.add("Closed link (centreline, full form)", "L = 2(a+b) − 8R + 3πR + 2·hook", L,
                      a=a, b=b, R=R, hook=hook)
        else:
            L = 2 * (a + b) + 2 * hook - 3 * bend_deduction(dia, 90, s) - 2 * bend_deduction(dia, 135, s)
            trace.add("Closed link (simplified)", "L = 2(a+b) + 2·hook − 3×2d − 2×3d", L,
                      a=a, b=b, hook=hook, d=dia)
        trace.add("IS 13920 hook", f"hook = max({s.hooks.link_hook_ext_d:g}d, "
                  f"{s.hooks.link_hook_min_mm:g} mm) at 135°", hook, d=dia, edition=s.code_edition)
        return L

    def svg(self, p):
        return _svg('<rect x="34" y="6" width="52" height="48" rx="3"/><path d="M40 6 L50 16 M34 12 L44 22"/>'
                    + _label(60, 34, f"{_fmt(p['A'])}×{_fmt(p['B'])}"))


SHAPES: dict[str, Shape] = {sh.key: sh for sh in (Straight(), LBar(), UBar(), Crank(), Link())}


def get_shape(key: str) -> Shape:
    try:
        return SHAPES[key]
    except KeyError:
        raise ShapeError(f"Unknown shape '{key}'. Use one of: {', '.join(SHAPES)}") from None
