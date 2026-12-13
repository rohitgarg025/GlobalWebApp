"""Bar notation: one tokenizer for every reader (phase 3: NT1-NT8 of the change list).

    parse("32#@200+25#@200c/c Bottom Extra.").specs
        -> [Spec(dia=32, spacing=200, role='extra', face='bottom'), Spec(dia=25, spacing=200, ...)]
    parse("[6-L] 10# As per Sch.").specs  -> [Spec(dia=10, legs=6, per_schedule=True, role='ring')]
    parse("2X4-10# S.F.R").specs          -> [Spec(dia=10, count=4, faces=2, role='side_face')]
    parse("3-21# Cont.").issues           -> ['3-21#: 21 is not a bar diameter']

A spec has a diameter from DIAS (NT3) and at least one of: a count, a spacing, legs, a schedule
reference or bar words around it ("SHEAR PIN", "SPACER BAR"). A '#' with nothing else ('BASEMENT #2',
NT8) and sizes ('600X750X20 MM THICK') are never bars. A diameter outside DIAS written with bar
notation goes to `issues`, so the reader can put it on Review Items instead of dropping it.

Font glyph codes are mapped before anything else (NT2): BITS writes '16%%127@150%%128' where %%127 /
\\x7f is the diameter glyph and %%128 / \\x80 is 'c/c'. Dimension text overrides come in with MTEXT
codes and a '[measured n]' suffix; both are removed (NT5).

`bar_runs` and `stirrup` are the beam reader's views of the same tokenizer."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

DIAS = {6, 8, 10, 12, 16, 20, 25, 28, 32, 36, 40}

_MTEXT = re.compile(r"\\[A-Za-z][^;\\]*;|\\[PNnX~]|[{}]")
_GLYPH_DIA = re.compile(r"%%127|\x7f|%%[cC]|[ØΦφϕ⌀]")
_GLYPH_CC = re.compile(r"%%128|\x80")
_JUNK = re.compile(r"%%[UuOoDd]|[✳*]{1,2}(?=\s|$)")
_MEASURED = re.compile(r"\[\s*measured[^\]]*\]", re.I)
# '12mm#', '10mm Dia.', '8 MM DIA' -> '12#'; '8mm@150' -> '8#@150'; '#10mm' -> '#10'
_MM_DIA = re.compile(r"(\d)\s*MM\.?\s*(?:DIA\.?|#)", re.I)
_MM_AT = re.compile(r"(\d)\s*MM\s*(?=@)", re.I)
_HASH_MM = re.compile(r"#\s*(\d{1,2})\s*MM\b", re.I)
# 'FOR 24# BAR' (ring detail titles: a number of bars, not a diameter)
_FOR_N_BARS = re.compile(r"\bFOR\s*-?\s*\d+\s*#\s*BARS?\b", re.I)

_LEGS = r"(?:\[?\s*(?P<legs>\d)\s*-?\s*L(?:EGGED|EG)?\s*\]?\s*-?\s*)?"
# spacing: '#12@150', '12#@150', '12@150', 'T12@150', '16T@150', '4#8@100', '6L-#10@100', '8# RINGS @100'
_SPACED = re.compile(
    _LEGS + r"(?:(?<![\d.])(?P<cnt>\d{1,2})\s*#\s*(?=\d{1,2}\s*@))?"
    r"(?:(?<![A-KM-Z\d.])[#TY]\s*)?(?<![\d.])(?P<dia>\d{1,3})\s*(?:#|T\b|Y\b|T(?=\s*@)|Y(?=\s*@))?"
    r"\s*(?:(?:RINGS?|TIES?|LINKS?|STIRRUPS?)\s*)?@\s*(?P<sp>\d{2,3})(?![\d.])")
# counts: '2-16#', '2-20', '+1-12 #', '2X4-10# S.F.R'
_DASH = re.compile(r"(?:(?<![\d.])(?P<faces>\d)\s*X\s*|(?<![\d.\-/A-Z]))(?P<n>\d{1,3})\s*-\s*(?P<dia>\d{1,2})(?P<hash>\s*#)?(?![\d\-/.@])")
# '5#10', '+4#16', '20#20'
_HASHN = re.compile(r"(?<![\d.#])(?P<n>\d{1,3})\s*#\s*(?P<dia>\d{1,2})(?![\d@#])")
# "2 No'S 12mm#", '3 NO. 16mm'
_NOS = re.compile(r"(?<![\d.])(?P<n>\d{1,3})\s*NO'?S?\.?\s*(?:OF\s*)?(?P<dia>\d{1,2})\s*(?:#|MM)", re.I)
# legs and a diameter, no spacing: '[2-L] 8# As per Sch.', '4L-#10'
_LEGGED = re.compile(r"\[?\s*(?P<legs>\d)\s*-?\s*L(?:EGGED|EG)?\s*\]?\s*-?\s*#?\s*(?P<dia>\d{1,2})\s*#?(?!\s*@)(?![\d])")
# a diameter alone: '#10', '25#', '8 #' (a spec only with bar words around it)
_DIA_ONLY = re.compile(r"(?<![\d.])(?:#\s*(?P<a>\d{1,2})(?![\d@])|(?P<b>\d{1,2})\s*#(?!\s*\d)(?!\s*@))")

_BAR_WORDS = re.compile(r"\b(BARS?|RINGS?|STIRRUPS?|TIES?|LINKS?|PINS?|SPACERS?|CHAIRS?|DOWELS?|U-?FORKS?|"
                        r"REINF(?:ORCEMENT)?\.?|EXTRA|EXT\.?|THRU\.?|CONT\.?|MESH|B/W)(?![A-Z])", re.I)
_LAYER = re.compile(r"\(?\b(?P<n>[1-4])\s*(?:ST|ND|RD|TH)\b\)?\s*LAYER|LAYER\s*[-:]?\s*(?P<r>IV|I{1,3}|[1-4])\b", re.I)
_NOT_RUN = re.compile(r"\bSEC(?:TION)?\b|\bSEC\.|DETAIL|\bGRID|\bAXIS|\bLVL|\bLEVEL|\bDATE|\bDWG|\bDRG|\bREV", re.I)
_ROMAN = {"I": 1, "II": 2, "III": 3, "IV": 4}


@dataclass
class Spec:
    dia: int
    count: int | None = None          # bars of a run: '2-16#'
    spacing: int | None = None        # '@150'
    legs: int | None = None           # rings: '6L', '[4-L]'
    faces: int = 1                    # '2X4-10#': 4 bars on each of 2 faces
    per_schedule: bool = False        # 'As per Sch.': spacing in a schedule
    layer: int | None = None          # '(2ND) LAYER', 'Layer II'
    role: str = ""                    # thru, extra, main, side_face, ring, pin, spacer, distribution, dowel, tie, u_fork, chair
    face: str | None = None           # top, bottom, both
    both_ways: bool = False           # 'B/W'
    text: str = ""                    # the piece of text this spec came from
    start: int = 0
    end: int = 0


@dataclass
class Notation:
    text: str
    norm: str
    specs: list[Spec] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)
    role: str = ""
    face: str | None = None
    both_ways: bool = False

    def __bool__(self) -> bool:
        return bool(self.specs)


def normalise(text: str) -> str:
    """Upper-case text with glyphs, MTEXT codes, '[measured]' and mm/Dia. spellings reduced to '#'."""
    t = _GLYPH_CC.sub(" C/C", _GLYPH_DIA.sub("#", text or ""))
    t = _MEASURED.sub(" ", _MTEXT.sub(" ", t))
    t = _JUNK.sub("", t).upper()
    t = _HASH_MM.sub(r"#\1", _MM_AT.sub(r"\1#", _MM_DIA.sub(r"\1#", t)))
    t = _FOR_N_BARS.sub(" ", t)
    return re.sub(r"\s+", " ", t).strip()


def _role(u: str, legs: bool) -> str:
    for rx, r in ((r"SIDE\s*FACE|\bS\.?\s*F\.?\s*R\b|\bSFR\b|\bS\.?F\.?B\b", "side_face"), (r"\bPINS?\b", "pin"),
                  (r"SPACER", "spacer"), (r"DISTRIBUTION|\bDIST\.", "distribution"), (r"DOWEL", "dowel"),
                  (r"U-?\s*FORK", "u_fork"), (r"\bTIE\s*BARS?\b", "tie"), (r"\bCHAIRS?\b", "chair"),
                  (r"\bRINGS?\b|STIRRUP|\bLINKS?\b|LEGGED", "ring"), (r"EXTRA|\bEXT\b\.?", "extra"),
                  (r"THRU|THROUGH|\bCONT\b|CONTINUOUS", "thru"), (r"\bMAIN\b", "main")):
        if re.search(rx, u):
            return r
    return "ring" if legs else ""


def _face(u: str) -> str | None:
    if re.search(r"\bT\s*[&/]\s*B\b", u) or (re.search(r"\bTOP\b", u) and re.search(r"\bBOTT?(?:OM)?\b|\bBOT\.|\bBTM\b", u)):
        return "both"
    if re.search(r"\bTOP\b", u):
        return "top"
    if re.search(r"\bBOTT?(?:OM)?\b|\bBOT\.|\bBTM\b", u):
        return "bottom"
    return None


def parse(text: str) -> Notation:
    """Every bar spec in a text, in reading order, with the callout's role, face and both-ways flag."""
    u = normalise(text)
    out = Notation(text=text or "", norm=u)
    if not u:
        return out
    out.role = _role(u, bool(re.search(r"\b\d\s*-?\s*L(?:EGGED)?\b", u)))
    out.face = _face(u)
    out.both_ways = bool(re.search(r"\bB\s*/\s*W\b|BOTH\s*WAYS?", u))
    taken: list[tuple[int, int]] = []
    found: list[Spec] = []

    def free(a, b):
        return all(b <= x or a >= y for x, y in taken)

    def add(m, dia, explicit: bool, **kw):
        a, b = m.span()
        if not free(a, b):
            return
        taken.append((a, b))
        if dia not in DIAS:
            if explicit:
                out.issues.append(f"{m.group(0).strip()}: {dia} is not a bar diameter")
            return
        found.append(Spec(dia=dia, text=m.group(0).strip(), start=a, end=b, **kw))

    for m in _SPACED.finditer(u):
        legs = int(m.group("legs")) if m.group("legs") else None
        add(m, int(m.group("dia")), True, spacing=int(m.group("sp")), legs=legs,
            count=int(m.group("cnt")) if m.group("cnt") else None)
    for m in _LEGGED.finditer(u):
        add(m, int(m.group("dia")), True, legs=int(m.group("legs")), per_schedule=bool(re.search(r"AS\s*PER\s*SCH", u)))
    for m in _NOS.finditer(u):
        add(m, int(m.group("dia")), True, count=int(m.group("n")))
    for m in _DASH.finditer(u):
        n = int(m.group("n"))
        if n == 0:
            continue
        explicit = bool(m.group("hash")) or bool(_BAR_WORDS.search(u))
        # a bare 'n-d' is a bar run ('2-20' on RAD elevations) unless the text names a section, grid or date
        if not explicit and (int(m.group("dia")) not in DIAS or _NOT_RUN.search(u)):
            continue
        add(m, int(m.group("dia")), explicit, count=n, faces=int(m.group("faces") or 1))
    for m in _HASHN.finditer(u):
        add(m, int(m.group("dia")), True, count=int(m.group("n")))
    if not found and _BAR_WORDS.search(u):
        for m in _DIA_ONLY.finditer(u):
            add(m, int(m.group("a") or m.group("b")), True)
    found.sort(key=lambda s: s.start)
    # layer words belong to the spec they follow: '32#@200c/c Layer I+25#@200c/c Layer II'
    for i, s in enumerate(found):
        stop = found[i + 1].start if i + 1 < len(found) else len(u)
        lm = _LAYER.search(u, s.end, stop) or (_LAYER.search(u, 0, s.start) if i == 0 else None)
        if lm:
            s.layer = int(lm.group("n")) if lm.group("n") else _ROMAN.get(lm.group("r"), None) or int(lm.group("r"))
        s.role = out.role or ("ring" if s.legs else "")
        s.face, s.both_ways = out.face, out.both_ways
    out.specs = found
    return out


def is_bar_text(text: str) -> bool:
    """True when the text carries at least one bar spec."""
    return bool(parse(text).specs)


def spaced(text: str) -> list[tuple[int, int]]:
    """(dia, spacing) of every spacing spec: '32#@200+25#@200c/c' -> [(32, 200), (25, 200)]."""
    return [(s.dia, s.spacing) for s in parse(text).specs if s.spacing]


def count_note(text: str) -> tuple[int, int] | None:
    """(count, dia) of a 'n NO. d mm' note ('3 NO. 16mm' next to trimmer bars), else None."""
    n = parse(text)
    if not re.search(r"\bNO'?S?\.?\b", n.norm):
        return None
    s = next((s for s in n.specs if s.count and not s.spacing), None)
    return (s.count, s.dia) if s else None


def beam_callout(text: str) -> tuple[list[tuple[int, int]], str] | None:
    """A beam bar callout that starts with its runs and says CONT or EXT ('2-16+1-12# Cont.', '+2-16# Extra'):
    ([(count, dia)], 'CONT' | 'EXT'), else None."""
    n = parse(text)
    if not n.specs or n.role not in ("thru", "extra") or any(s.spacing or s.legs or not s.count for s in n.specs):
        return None
    if n.norm[:n.specs[0].start].strip(" +") != "":
        return None
    return [(s.count, s.dia) for s in n.specs], "CONT" if n.role == "thru" else "EXT"


# ----------------------------------------------------------------------------- beam reader views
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
    """A longitudinal bar callout ('2-25+2-20# Thru.'), or None when the text holds no counted bar run.
    Spacing and stirrup specs are not bar runs. Side-face runs give the bars per face ('2X4-10#' -> 4)."""
    n = parse(text)
    if any(s.spacing or s.legs for s in n.specs):
        return None
    runs = [Run(s.count, s.dia) for s in n.specs if s.count]
    if not runs:
        return None
    u = n.norm
    return Callout(text=(text or "").strip(), runs=runs, thru=bool(re.search(r"THRU|THROUGH|\bCONT", u)),
                   extra=bool(re.search(r"EXTRA|\bEXT\b", u)), side=n.role == "side_face")


def stirrup(text: str) -> dict | None:
    """'[2-L] 8#As per Sch.' -> {legs 2, dia 8, spacing None}; '[4-L] 10#@150' -> spacing 150."""
    n = parse(text)
    s = next((s for s in n.specs if s.legs), None)
    if s is None:
        return None
    return dict(legs=s.legs, dia=s.dia, spacing=s.spacing, per_schedule=s.per_schedule or bool(re.search(r"AS\s*PER\s*SCH", n.norm)))


# ----------------------------------------------------------------------------- member marks (NT10)
@dataclass
class Mark:
    prefix: str                       # B, PB, SB (S.B), RB, TB, LB, CB, GB, FB, PLB
    number: str                       # '12', '9A', '12AA'
    sizes: list[tuple[int, int | None]] = field(default_factory=list)   # (b, D); D None = 'AS/SECTION'
    bracketed: bool = False           # size written in (), [] or {}
    note: str = ""                    # MIRROR, TYP., '200MM INV.'
    text: str = ""

    @property
    def key(self) -> str:
        return f"{self.prefix}{self.number}"


_MK_PREFIX = r"(?:S\s*\.?\s*B|PLB|[PRTLCGF]\s*\.?\s*B|B)"
_MK_ONE = r"(" + _MK_PREFIX + r")\s*[-.]?\s*(\d{1,3}(?!\d)[A-Z]{0,2})"
_MK_SIZE = r"(\d{2,4})\s*[X×*]\s*\*?\s*(?:(\d{2,4})|AS\s*/?\s*(?:SECTION|SEC\.?|PLAN))"
_MK_NOTE = (r"(MIRROR(?:ED)?|\(?\s*MIRROR\s*\)?|\(?\s*TYP(?:ICAL)?\.?\s*\)?|\d{2,4}\s*MM\s*(?:INV|DROP|SUNK)\.?|"
            r"(?:INV|DROP|SUNK)\.?\s*\d{2,4}\s*(?:MM)?)")
_MARK_RX = re.compile(
    r"^[\(\[\{]?\s*(?P<marks>" + _MK_ONE + r"(?:\s*/\s*" + _MK_ONE + r")*)\s*[\)\]\}]?"
    r"(?P<sizes>(?:\s*[\(\[\{]?\s*" + _MK_SIZE + r"\s*[\)\]\}]?)*)"
    r"\s*(?P<note>" + _MK_NOTE + r")?\s*$")
_MK_ONE_RX = re.compile(_MK_ONE)
_MK_SIZE_RX = re.compile(_MK_SIZE)


def member_marks(text: str) -> list[Mark]:
    """Beam marks of a label in every form seen (NT10): 'B19(450X600)', 'B3[450X600]', 'B-12AA{900XAS/SECTION}',
    'B-9A 230X800 200MM INV.', 'S.B-9A 230X600', 'SB-9AA(230X600)', 'PB9', '(B3)', 'B9(230X600) MIRROR',
    'B9/B9A(230X600)' (two marks, one size), '%%UB21(230X600)', '✳B5'. [] when the text is not a mark label."""
    t = re.sub(r"%%[UuOo]|[✳]", "", text or "").strip().strip("*").strip().upper()
    m = _MARK_RX.match(t)
    if not m:
        return []
    sizes_txt = m.group("sizes") or ""
    sizes = [(int(b), int(d) if d else None) for b, d in _MK_SIZE_RX.findall(sizes_txt)]
    bracketed = bool(re.search(r"[\(\[\{]", sizes_txt))
    note = re.sub(r"\s+", " ", (m.group("note") or "").strip("() "))
    out = []
    for p, n in _MK_ONE_RX.findall(m.group("marks")):
        out.append(Mark(prefix=re.sub(r"[\s.]", "", p), number=n, sizes=sizes, bracketed=bracketed, note=note, text=text or ""))
    return out


def member_mark(text: str) -> Mark | None:
    """The first mark of a label, or None."""
    ms = member_marks(text)
    return ms[0] if ms else None
