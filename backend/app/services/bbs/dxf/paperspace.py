"""Sheets laid out in paper space: title blocks in a layout, drawing in model space behind viewports.

Vijaytech, Mahimtura and JWC files put every sheet of a floor in one layout (A1, A5 in the cross-project
list). The model box behind a viewport = view_target + view_center +/- half the view (A2). Titles are
not reliable for telling sheets apart (A16: copied titles, one title over two sheets), so each
viewport is classified by what is inside it."""
from __future__ import annotations

import collections
import re

from .dimbars import clean


def viewports(doc) -> list[dict]:
    out = []
    for lay in doc.layouts:
        if lay.name == "Model":
            continue
        for e in lay.query("VIEWPORT"):
            if e.dxf.height <= 0 or e.dxf.get("id", 2) == 1:
                continue
            sc = e.dxf.view_height / e.dxf.height
            w, h = e.dxf.width * sc, e.dxf.view_height
            tg = e.dxf.get("view_target_point", (0, 0, 0))
            cx, cy = e.dxf.view_center_point.x + tg[0], e.dxf.view_center_point.y + tg[1]
            out.append(dict(layout=lay.name, ps=(e.dxf.center.x, e.dxf.center.y), scale=sc,
                            box=(cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)))
    return out


def model_box(e, doc=None) -> tuple[tuple[float, float, float, float], str]:
    """Model box behind a viewport (SH2): view_target + view_center +/- half the view, turned by the view
    twist, and cut to a non-rectangular clip boundary when there is one. Returns (box, note); the note says
    when the box is only the bounding box of what the viewport shows (twisted or clipped views), so the
    sheet is flagged instead of silently read with extra drawing."""
    import math
    sc = e.dxf.view_height / e.dxf.height
    w, hh = e.dxf.width * sc, e.dxf.view_height
    tg = e.dxf.get("view_target_point", (0, 0, 0))
    cx, cy = e.dxf.view_center_point.x + tg[0], e.dxf.view_center_point.y + tg[1]
    tw = math.radians(e.dxf.get("view_twist_angle", 0) or 0)
    pc = e.dxf.center
    notes = []

    def to_model(px, py):
        # paper offset from the viewport centre -> model, turned back by the twist
        dx, dy = (px - pc.x) * sc, (py - pc.y) * sc
        ct, st = math.cos(-tw), math.sin(-tw)
        return cx + dx * ct - dy * st, cy + dx * st + dy * ct

    pts = [to_model(pc.x + sx * e.dxf.width / 2, pc.y + sy * e.dxf.height / 2) for sx in (-1, 1) for sy in (-1, 1)]
    if abs(tw) > 1e-6:
        notes.append(f"view twisted {math.degrees(tw):.1f} deg")
    hnd = e.dxf.get("clipping_boundary_handle", "0")
    if doc is not None and hnd not in ("0", "", None):
        try:
            clip = doc.entitydb.get(hnd)
            cp = [tuple(p)[:2] for p in clip.get_points("xy")] if clip.dxftype() == "LWPOLYLINE" else \
                 [tuple(v.dxf.location)[:2] for v in clip.vertices] if clip.dxftype() == "POLYLINE" else []
            if cp:
                mp = [to_model(*p) for p in cp]
                xs, ys = [p[0] for p in mp], [p[1] for p in mp]
                full = (min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts))
                pts = [(max(min(xs), full[0]), max(min(ys), full[1])), (min(max(xs), full[2]), min(max(ys), full[3]))]
                notes.append("clipped to a non-rectangular boundary")
        except Exception:  # an unreadable clip boundary: keep the full view, say so
            notes.append("clip boundary could not be read: full view used")
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    box = (min(xs), min(ys), max(xs), max(ys))
    if w and abs(tw) < 1e-6 and not notes:
        box = (cx - w / 2, cy - hh / 2, cx + w / 2, cy + hh / 2)
    note = ("; ".join(notes) + ": the model box is the bounding box of the view and can hold drawing the sheet "
            "does not show - check the counts on this sheet") if notes else ""
    return box, note


def _inbox(p, b):
    return b[0] <= p[0] <= b[2] and b[1] <= p[1] <= b[3]


BOTH_FACES = r"TOP\s*&\s*BOT|\bT\s*[/&]\s*B\b"


def classify(msp, box) -> tuple[str, dict]:
    """'frame' (main mesh note), 'top' / 'bottom' (extra bar zones), 'beam' (ring zones, CONT callouts)."""
    c = collections.Counter()
    for e in msp:
        t = e.dxftype()
        if t == "DIMENSION":
            p = e.dxf.defpoint
            if not _inbox((p.x, p.y), box):
                continue
            s = clean(e.dxf.get("text", "")).upper()
            # the main mesh: 'MAIN REINF', or a B/W mesh at top & bottom that is not an extra ('#10@300 C/C B/W AT T/B')
            if "MAIN REINF" in s or (re.search(r"\bB\s*/\s*W\b", s) and re.search(BOTH_FACES, s) and "EXT" not in s):
                c["frame"] += 5
            elif "TOP" in s and ("EXT" in s or "AT TOP" in s):
                c["top"] += 1
            elif "BOTT" in s:
                c["bottom"] += 1
            if "BEAM RINGS" in (e.dxf.layer or "").upper() or re.match(r"^\d?L?-?#?\d{1,2}@\d{2,3}\s*C/C$", s):
                c["beam"] += 1
        elif t == "TEXT":
            p = e.dxf.insert
            if _inbox((p.x, p.y), box) and re.search(r"\d-\d{2}#\s*CONT", e.dxf.text or ""):
                c["beam"] += 1
    return (c.most_common(1)[0][0] if c else "other"), dict(c)


def floor_sets(doc, msp=None, max_scale: float = 1000, band: float = 60000) -> list[list[dict]]:
    """Distinct drawing viewports, classified, grouped into sets that lie side by side (one floor each)."""
    msp = list(doc.modelspace()) if msp is None else msp
    uniq = []
    for v in viewports(doc):
        if v["scale"] > max_scale:          # a whole-model overview viewport
            continue
        if any(all(abs(a - b) < 50 for a, b in zip(v["box"], u["box"])) for u in uniq):
            continue
        uniq.append(v)
    for v in uniq:
        v["kind"], v["score"] = classify(msp, v["box"])
    uniq.sort(key=lambda v: (round(v["box"][1] / 100000), v["box"][0]))
    sets: list[list[dict]] = []
    for v in uniq:
        if sets and abs(sets[-1][0]["box"][1] - v["box"][1]) < band:
            sets[-1].append(v)
        else:
            sets.append([v])
    # a set whose framing plan shares a viewport with beam elevations (COM3 mumty): that viewport is
    # also the set's frame
    for st in sets:
        if not any(v["kind"] == "frame" for v in st):
            fr = [v for v in st if v["score"].get("frame")]
            if fr:
                st.append(dict(max(fr, key=lambda v: v["score"]["frame"]), kind="frame"))
    return sets


def title_blocks(doc) -> list[tuple]:
    """(layout, x, y, drawing no, title) for every 'DRG. NO.' in paper space."""
    res = []
    for lay in doc.layouts:
        if lay.name == "Model":
            continue
        T = [(e.dxf.insert.x, e.dxf.insert.y, clean(e.plain_text() if e.dxftype() == "MTEXT" else e.dxf.text).replace("%%U", ""))
             for e in lay.query("TEXT MTEXT")]
        for x, y, s in T:
            m = re.search(r"DRG\.?\s*NO\.?\s*-?\s*(\S+)", s)
            if not m:
                continue
            cands = [(abs(tx - x) + abs(ty - y), t) for tx, ty, t in T
                     if 0 < ty - y < 120 and abs(tx - x) < 200 and re.search(r"PLAN|DETAIL|SCHEDULE|SECTION|LAYOUT|REINF", t, re.I)
                     and not re.search(r"READ|CONCRETE DETAILS|REINFORCEMENT DETAILS|PROJECT", t, re.I)]
            res.append((lay.name, x, y, m.group(1), min(cands)[1] if cands else ""))
    return res


# ----------------------------------------------------------------------------- sheets for the web job (SH1, SH3, SH4)
PS_TITLE = re.compile(r"^(SHEET|DRAWING|DRG\.?|DWG\.?)?\s*TITLE\s*[:\-.]*$", re.I)
PS_DRGNO = re.compile(r"^(DRG|DWG|DRAWING|SHEET)\.?\s*NO\.?\s*[:\-.]*\s*(.*)$", re.I)
PS_REV = re.compile(r"^REV(?:ISION)?\.?\s*(?:NO\.?)?\s*[:\-]*\s*([A-Z]?\d{1,2})$", re.I)
PS_LABEL = re.compile(r"^(DATE|SCALE|STAMP|NORTH|REV|CHECKED|DRAWN|PROJECT|COPYRIGHT|FILE|CLIENT|ARCHITECT|CONSULTANT|"
                      r"APPROVED|DESIGNED|SIGN|OWNER|SHEET\s*NO|DRG|DWG|DRAWING\s*NO|VIJAYTECH|NOTES?\b|IMPORTANT|PROJ(ECT)?\.?\s*NO)", re.I)
PS_DATE = re.compile(r"\b(\d{1,2})[./-](\d{1,2})[./-](\d{2,4})\b")


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", clean(s or "").replace("\t", " ").replace("%%U", "").replace("%%u", "")).strip()


def _layout_texts(lay) -> list[tuple[float, float, str, float]]:
    """(x, y, text, height) of the texts in a layout, title-block inserts (attributes and block text) included."""
    out = []

    def add(e):
        t = e.dxftype()
        if t == "TEXT" or t == "ATTRIB":
            out.append((e.dxf.insert.x, e.dxf.insert.y, _norm(e.dxf.text), e.dxf.get("height", 0) or 0))
        elif t == "MTEXT":
            for k, line in enumerate(e.plain_text().split("\n")):     # one item per line, like a stack of TEXT
                h = e.dxf.get("char_height", 0) or 0
                out.append((e.dxf.insert.x, e.dxf.insert.y - k * 1.6 * h, _norm(line), h))

    for e in lay:
        if e.dxftype() in ("TEXT", "MTEXT"):
            add(e)
        elif e.dxftype() == "INSERT":
            for a in e.attribs:
                add(a)
            try:
                for v in e.virtual_entities():
                    if v.dxftype() in ("TEXT", "MTEXT"):
                        add(v)
            except Exception:      # noqa: BLE001 - a broken block only loses its text
                pass
    return [t for t in out if t[2]]


def _title_block(T, ax: float, ay: float, h: float) -> dict:
    """Read one title block from its 'SHEET TITLE:' anchor: title below it, down to the drawing number."""
    W = 60 * h
    col = [t for t in T if ax - 3 * h <= t[0] <= ax + W]
    below = [t for t in col if t[1] < ay - 0.2 * h and ay - t[1] < 40 * h]
    drg, drg_y = "", ay - 25 * h
    dn = sorted([t for t in below if PS_DRGNO.match(t[2])], key=lambda t: ay - t[1])
    if dn:
        a = dn[0]
        drg_y = a[1]
        v = PS_DRGNO.match(a[2]).group(2).strip(" -:.")
        if not re.search(r"\d", v):
            near = [t for t in col if re.search(r"\d", t[2]) and not PS_DATE.search(t[2]) and not PS_LABEL.match(t[2])
                    and abs(t[1] - a[1]) < 3 * h and t[0] > a[0]]
            v = min(near, key=lambda t: abs(t[1] - a[1]) * 3 + (t[0] - a[0]))[2] if near else ""
        drg = v
    title_lines = sorted([t for t in below if t[1] > drg_y + 0.2 * h and not PS_LABEL.match(t[2]) and not PS_DATE.search(t[2])
                          and not PS_DRGNO.match(t[2])], key=lambda t: (-t[1], t[0]))
    title = " ".join(t[2] for t in title_lines[:4])
    title = re.sub(r"\s*\b(PROJ(ECT)?\.?\s*NO|DRG\.?\s*NO|SCALE)\b.*$", "", title, flags=re.I).strip()
    rev = ""
    for t in below:
        m = PS_REV.match(re.sub(r"\s*-\s*", " - ", t[2]).replace(" - ", " "))
        if m:
            digits = re.sub(r"\D", "", m.group(1))
            rev = f"R{int(digits or 0)}"
    dates = []
    for t in below:
        for m in PS_DATE.finditer(t[2]):
            d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
            y = y + 2000 if y < 100 else y
            if 1 <= mo <= 12 and 1 <= d <= 31:
                dates.append((y, mo, d))
    date = "{2:02d}.{1:02d}.{0}".format(*max(dates)) if dates else ""
    return dict(title=title, drawing_no=drg, revision=rev, date=date)


def paper_sheets(idx, max_scale: float = 1000) -> list:
    """One SheetInfo per drawing viewport in paper space, titled from the title block it belongs to: the
    'SHEET TITLE' column on the viewport's right whose height the viewport spans (any order of sheets in one
    layout, SH3). Overview viewports (scale > max_scale) and repeats of the same model box are left out.
    An empty list means the file has no paper-space sheets (draw from model space)."""
    from ..models import SheetInfo
    from .sheets import classify_sheet

    doc = idx.doc
    out = []
    for lay in doc.layouts:
        if lay.name == "Model":
            continue
        vps = []
        for e in lay.query("VIEWPORT"):
            if e.dxf.height <= 0 or e.dxf.get("id", 2) == 1 or e.dxf.get("status", 1) == 0:
                continue
            sc = e.dxf.view_height / e.dxf.height
            if sc > max_scale:
                continue
            box, note = model_box(e, doc)
            if any(all(abs(a - b) < 50 for a, b in zip(box, v["box"])) for v in vps):
                continue
            c, pw, ph = e.dxf.center, e.dxf.width, e.dxf.height
            vps.append(dict(box=box, ps=(c.x - pw / 2, c.y - ph / 2, c.x + pw / 2, c.y + ph / 2), scale=sc, note=note))
        if not vps:
            continue
        T = _layout_texts(lay)
        hs = sorted(t[3] for t in T if t[3] > 0)
        h_med = hs[len(hs) // 2] if hs else 2.5
        anchors = [t for t in T if PS_TITLE.match(t[2])]
        blocks = {(a[0], a[1]): _title_block(T, a[0], a[1], a[3] or h_med) for a in anchors}
        for v in sorted(vps, key=lambda v: (-v["ps"][3], v["ps"][0])):
            x0, y0, x1, y1 = v["ps"]
            tol = 0.05 * (y1 - y0) + 2 * h_med
            right = [a for a in anchors if y0 - tol <= a[1] <= y1 + tol and a[0] >= x1 - tol]
            if right:
                a = min(right, key=lambda a: a[0] - x1)
            elif anchors:
                a = min(anchors, key=lambda a: (a[0] - (x0 + x1) / 2) ** 2 + (a[1] - (y0 + y1) / 2) ** 2)
            else:
                a = None
            info = blocks[(a[0], a[1])] if a else dict(title="", drawing_no="", revision="", date="")
            texts = idx.texts_in(*v["box"])
            kind, src = classify_sheet(info["title"], texts)
            th = sorted(t.height for t in texts if t.height > 0)
            out.append(SheetInfo(id=f"P{len(out) + 1:02d}", bbox=v["box"], kind=kind, kind_source=src,
                                 n_entities=idx.count_in(*v["box"]), text_height=th[len(th) // 2] if th else 0.0,
                                 layout=lay.name, scale=round(v["scale"], 1), view_note=v["note"], **info))
    return out
