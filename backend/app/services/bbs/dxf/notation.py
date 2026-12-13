"""Bar notation shared by the code readers (NT1, NT4, NT6 of the change list; grows in phase 3).

    bar_runs("2-25+2-20# Thru.")  -> [Run(count=2, dia=25), Run(count=2, dia=20)], thru
    stirrup("[4-L] 10#As per Sch.") -> dict(legs=4, dia=10, spacing=None)

Only diameters in DIAS count as bars; '#' alone ('BASEMENT #2') is never a bar."""
from __future__ import annotations

import re
from dataclasses import dataclass

DIAS = {6, 8, 10, 12, 16, 20, 25, 28, 32, 36, 40}

# n-d with an optional '#': "2-16#", "2-20", "1-12#"; several joined by '+': "2-25+2-20#", "4-25#+4-20#"
_RUN = re.compile(r"(?<![\d.])(\d{1,2})\s*-\s*(\d{1,2})\s*#?(?!\s*@)(?![\d])")
_RUN_HASH = re.compile(r"(?<![\d.])(\d{1,2})\s*#\s*(\d{1,2})(?![\d@])")            # 5#10
_STIRRUP = re.compile(r"[\[\(]?\s*(\d)\s*-?\s*L\s*[\]\)]?\s*-?\s*(?:#\s*)?(\d{1,2})\s*(?:#|mm|Ø)?\s*(?:@\s*(\d{2,3}))?", re.I)


@dataclass
class Run:
    count: int
    dia: int


@dataclass
class Callout:
    text: str
    runs: list[Run]
    thru: bool = False        # THRU / CONT.: runs the whole beam
    extra: bool = False
    side: bool = False        # side-face bars


def bar_runs(text: str) -> Callout | None:
    """A longitudinal bar callout, or None when the text holds no n-d bar."""
    u = (text or "").upper().replace("%%U", "").replace("Ø", "#").replace("Φ", "#")
    if re.search(r"\b\d\s*-?\s*L\b|@", u):              # stirrup / spacing specs are not bar runs
        return None
    runs = [Run(int(n), int(d)) for n, d in _RUN.findall(u) if int(d) in DIAS and int(n) > 0]
    if not runs:
        runs = [Run(int(n), int(d)) for n, d in _RUN_HASH.findall(u) if int(d) in DIAS and int(n) > 0]
    if not runs:
        return None
    return Callout(text=text.strip(), runs=runs, thru=bool(re.search(r"THRU|THROUGH|\bCONT", u)),
                   extra=bool(re.search(r"EXTRA|\bEXT\b", u)), side=bool(re.search(r"SIDE\s*FACE|S\.?\s*F\.?\s*[BR]\b", u)))


def stirrup(text: str) -> dict | None:
    """'[2-L] 8#As per Sch.' -> {legs 2, dia 8, spacing None}; '[4-L] 10#@150' -> spacing 150."""
    u = (text or "").upper()
    m = _STIRRUP.search(u)
    if not m or int(m.group(2)) not in DIAS:
        return None
    return dict(legs=int(m.group(1)), dia=int(m.group(2)), spacing=int(m.group(3)) if m.group(3) else None,
                per_schedule=bool(re.search(r"AS\s*PER\s*SCH", u)))
