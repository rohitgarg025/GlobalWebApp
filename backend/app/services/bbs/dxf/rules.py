"""Typical rules a drawing states once for all members, e.g. the beam stirrup rule
"SIMPLIFIED CURTAILMENT AND STIRRUPS RULE FOR CONTINUOUS BEAMS: For 2D @100mm c/c, Remaining
Length @200mm c/c". Such details are often blocks whose words are dimension text overrides,
so the block is walked here rather than relying on the text index."""
from __future__ import annotations

import re
from dataclasses import dataclass

from .index import DxfIndex, clean_text

RULE_TITLE = re.compile(r"STIRRUP", re.I)


@dataclass
class StirrupRule:
    end_zone_d: float        # end zone length in multiples of the beam depth D
    end_spacing: int
    mid_spacing: int
    basis: str


def _texts_of(e, depth: int = 0) -> list[str]:
    out = []
    try:
        ents = list(e.virtual_entities())
    except Exception:
        return out
    for v in ents:
        t = v.dxftype()
        try:
            if t == "INSERT" and depth < 3:
                out += _texts_of(v, depth + 1)
            elif t == "TEXT":
                out.append(v.dxf.text)
            elif t == "MTEXT":
                out.append(v.text)
            elif t == "DIMENSION":
                out.append(v.dxf.get("text", "") or "")
        except Exception:
            continue
    return out


def _rule_from(texts: list[str]) -> StirrupRule | None:
    txt = [clean_text(t) for t in texts if t]
    if not any(RULE_TITLE.search(t) for t in txt):
        return None
    sp = sorted({int(m.group(1)) for t in txt for m in re.finditer(r"@\s*(\d{2,3})\s*(?:mm)?\s*c\s*/?\s*c", t, re.I)})
    zf = [float(m.group(1)) for t in txt for m in re.finditer(r"(\d(?:\.\d)?)\s*D\b", t)]
    if len(sp) < 2 or not zf or not any(re.search(r"REMAIN", t, re.I) for t in txt):
        return None
    return StirrupRule(end_zone_d=min(zf), end_spacing=sp[0], mid_spacing=sp[-1],
                       basis=f"typical stirrup rule on the drawing: @{sp[0]} for {min(zf):g}D from each support, @{sp[-1]} remaining length")


def stirrup_rule(idx: DxfIndex) -> StirrupRule | None:
    """The drawing's typical beam stirrup rule, if it has one."""
    doc = idx.doc
    try:
        msp = doc.modelspace()
    except Exception:
        return None
    names = set()
    for b in doc.blocks:                      # cheap pre-check on the block definitions
        try:
            if any(RULE_TITLE.search((x.dxf.text if x.dxftype() == "TEXT" else x.text) or "")
                   for x in b if x.dxftype() in ("TEXT", "MTEXT")):
                names.add(b.name)
        except Exception:
            continue
    for e in msp.query("INSERT"):
        if e.dxf.name not in names:
            continue
        texts = _texts_of(e)
        if any(RULE_TITLE.search(t or "") for t in texts):
            r = _rule_from(texts)
            if r:
                return r
    return _rule_from([t.text for t in idx.texts] + [d.text for d in getattr(idx, "dims", [])])
