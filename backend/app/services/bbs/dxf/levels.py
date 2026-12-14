"""Floor levels from sheet titles and site BBS sheet names (IN5).

A drawing's "SEVENTH FLOOR FRAMING PLAN" (or its beam details) is the slab and beams cast at the top of the
sixth floor: the site calls it "6th floor roof". Floors are matched on one key, the framing level:

    framing / beam / slab drawing of floor N   -> N
    site "Nth floor roof" (slab, beams)        -> N + 1
    basement B-2 / BASEMENT-2                  -> -2 (its framing plan = the roof of basement 3)
    ground floor / GF                          -> 0, lower ground -> "LG", plinth -> "P", terrace -> "T"

A TOC level (TOC +2175, T.O.C. LVL +3.150) is read too, and is the better key where it is given: two sheets of
one level share it. Anything not read returns None and the caller asks (Review Items), never guesses."""
from __future__ import annotations

import collections
import re

_WORDS = {"FIRST": 1, "SECOND": 2, "THIRD": 3, "FOURTH": 4, "FIFTH": 5, "SIXTH": 6, "SEVENTH": 7, "EIGHTH": 8,
          "NINTH": 9, "TENTH": 10, "ELEVENTH": 11, "TWELFTH": 12, "THIRTEENTH": 13, "FOURTEENTH": 14,
          "FIFTEENTH": 15, "SIXTEENTH": 16, "SEVENTEENTH": 17, "EIGHTEENTH": 18, "NINETEENTH": 19, "TWENTIETH": 20}
_ORD = re.compile(r"\b(\d{1,2})\s*(?:ST|ND|RD|TH)\b")
_TOC = re.compile(r"T\.?\s*O\.?\s*C\.?\s*(?:LVL\.?|LEVEL)?\s*[:=]?\s*([+-]?\s*\d+(?:\.\d+)?)", re.I)


def toc(title: str) -> float | None:
    """TOC level in mm: 'TOC +2175' -> 2175, 'T.O.C. LVL +3.150' -> 3150."""
    m = _TOC.search(title or "")
    if not m:
        return None
    v = float(m.group(1).replace(" ", ""))
    return v * 1000 if "." in m.group(1) and abs(v) < 200 else v


def _floor_number(t: str):
    t = t.upper()
    m = re.search(r"\b(?:BASEMENT|BSMT)\s*[-#]?\s*(\d)\b|\bB\s*-\s*(\d)\b", t)
    if m:
        return -int(m.group(1) or m.group(2))
    if re.search(r"\bBASEMENT\b", t):
        return -1
    if re.search(r"\bPLINTH\b", t):
        return "P"
    if re.search(r"\b(TERRACE|MUMTY|ROOF\s+TOP)\b", t):
        return "T"
    if re.search(r"\bLOWER\s+GROUND\b|\bL\.?\s*G\.?\s+(?:FLOOR|ROOF)\b", t):
        return "LG"
    if re.search(r"\bGROUND\b|\bG\.\s*F\.?|\bGF\b", t):
        return 0
    for w, n in _WORDS.items():
        if re.search(rf"\b{w}\b", t):
            return n
    m = _ORD.search(t)
    if m:
        return int(m.group(1))
    return None


def framing_level(title: str):
    """Framing level of a drawing sheet (framing plan, beam or slab details): the floor named in the title.
    'SEVENTH FLOOR FRAMING PLAN' -> 7, 'BASEMENT-1 FLOOR FRAMING PLAN' -> -1. A title that names a roof
    ('6TH FLOOR ROOF') is the next floor's framing. None when no floor is named."""
    t = (title or "").upper()
    n = _floor_number(t)
    if re.search(r"\bROOF\b", t) and not re.search(r"\bFRAMING\b", t):
        if isinstance(n, int):
            return n + 1
        if n == "LG":
            return 0
    return n


def site_level(name: str):
    """Framing level of a site BBS sheet or heading: '6th Floor Roof Slab' -> 7, 'GF Roof' -> 1,
    'Basement-1 Roof' -> 0. A name with a floor but no 'roof' is ambiguous (slab ON floor N, or the
    floor N framing?) and returns None so the caller asks."""
    t = (name or "").upper()
    n = _floor_number(t)
    if n is None or not re.search(r"\bROOF\b", t):
        return "T" if n == "T" else None
    if isinstance(n, int):
        return n + 1
    return 0 if n == "LG" else n


def describe(title: str) -> str:
    """'7th floor framing (site: 6th floor roof), TOC +2175' - for Review Items and the sheets list."""
    lv, tc = framing_level(title), toc(title)
    parts = []
    if isinstance(lv, int):
        below = lv - 1
        if lv == 0:
            name = "the roof of the level below (basement-1 or lower ground)"
        elif below < 0:
            name = f"basement-{-below} roof, or the slab on grade if none is below"
        else:
            name = f"{'ground floor' if below == 0 else _ordinal(below) + ' floor'} roof"
        parts.append(f"{_label(lv)} framing (site: {name})")
    elif lv == "P":
        parts.append("plinth")
    elif lv == "LG":
        parts.append("lower ground")
    elif lv == "T":
        parts.append("terrace")
    if tc is not None:
        parts.append(f"TOC {tc:+.0f}")
    return ", ".join(parts)


def _ordinal(n: int) -> str:
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def _label(n: int) -> str:
    return "ground floor" if n == 0 else (f"basement-{-n}" if n < 0 else f"{_ordinal(n)} floor")


def same_level(a: str, b: str) -> bool | None:
    """Do two sheet titles name the same level? TOC first, then the floor; None when neither can tell."""
    ta, tb = toc(a), toc(b)
    if ta is not None and tb is not None:
        return abs(ta - tb) < 1
    fa, fb = framing_level(a), framing_level(b)
    if fa is not None and fb is not None:
        return fa == fb
    return None


# CL5: floor levels written on the drawings ('Seventh FL. Level FFL +29200mm') so storey heights come from
# the drawing, not a preset constant. A storey's height is the level of the floor above less its own.
LEVEL_RX = re.compile(r"^\s*(.*?)\s*FL(?:OOR)?\b\.?\s*(?:LEVEL|LVL)\.?\s*(?:FFL|SFL|TOS|TOC)?\.?\s*[:=]?\s*"
                      r"([+-])?\s*(\d{1,3}[.,]\d{3}|\d{3,6})\s*(MM|M)?\s*$", re.I)
TAIL = re.compile(r"(FLOOR|FLR|FL)$")


_ORDW = ["GROUND", "FIRST", "SECOND", "THIRD", "FOURTH", "FIFTH", "SIXTH", "SEVENTH", "EIGHTH", "NINTH", "TENTH",
       "ELEVENTH", "TWELFTH", "THIRTEENTH", "FOURTEENTH", "FIFTEENTH", "SIXTEENTH", "SEVENTEENTH", "EIGHTEENTH",
       "NINETEENTH", "TWENTIETH"]


def floor_key(name: str) -> str:
    """'SEVENTH FLOOR' = 'Seventh FL.' = '7th floor' = 'SEVENTH'; 'BASEMENT-1' = 'BASEMENT 1'."""
    u = re.sub(r"\b(\d{1,2})\s*(?:ST|ND|RD|TH)\b", lambda m: _ORDW[int(m.group(1))] if int(m.group(1)) < len(_ORDW) else m.group(0),
               name.upper())
    k = re.sub(r"[^A-Z0-9]", "", u)
    return TAIL.sub("", k) or k


def _mm(sign: str | None, num: str, unit: str | None) -> float:
    v = float(num.replace(",", ".")) * 1000 if re.search(r"[.,]", num) or (unit or "").upper() == "M" else float(num)
    return -v if sign == "-" else v


def floor_levels(texts) -> tuple[dict[str, float], list[str]]:
    """{floor key: level mm} from every 'X FL. Level FFL +nnnn' text; a floor given two levels keeps the
    commoner one and says so."""
    seen: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    for t in texts:
        m = LEVEL_RX.match(getattr(t, "text", t))
        if m and m.group(1).strip():
            seen[floor_key(m.group(1))][_mm(m.group(2), m.group(3), m.group(4))] += 1
    out, notes = {}, []
    for k, c in seen.items():
        out[k] = c.most_common(1)[0][0]
        if len(c) > 1:
            notes.append(f"floor {k} is given levels {sorted(c)}; {out[k]:.0f} taken (written most often)")
    return out, notes


def storey_height(levels: dict[str, float], frm: str, to: str | None = None) -> tuple[float | None, str]:
    """Height from floor `frm` to floor `to`, or to the next level above `frm` when `to` is not given."""
    a = levels.get(floor_key(frm))
    if a is None:
        return None, f"no level written for {frm}"
    if to:
        b = levels.get(floor_key(to))
        if b is None:
            return None, f"no level written for {to}"
        return b - a, f"levels {frm} {a:+.0f}, {to} {b:+.0f}"
    above = [(v, k) for k, v in levels.items() if v > a]
    if not above:
        return None, f"no level above {frm} ({a:+.0f})"
    b, k = min(above)
    return b - a, f"levels {frm} {a:+.0f}, next floor up {k} {b:+.0f}"
