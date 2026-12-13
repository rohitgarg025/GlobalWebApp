"""Column schedule drawn as a text table (Vijaytech, D1 in the cross-project list), read by code.

Cells per storey band: SIZE / MIX. / REINF. / RINGS; marks (C-1, CP-3, CORE-1) under the bottom band;
band names ('FIFTH FLOOR' 'TO' 'SIXTH FLOOR') rotated at the left. Ring sets are measured from the
ring details 'R- (900X900) FOR 28 # BAR': rings and links drawn inside the column section.
On Commercial-3 this read 471 cells and came out ~10 % under the site BBS per storey (the site sheets
also hold staircases)."""
from __future__ import annotations

import collections
import math
import re

from ..conventions import Conventions
from ..models import BBSMember, BBSRow, ReviewItem

FLOOR_RX = re.compile(r"^(FOOTING|BASEMENT\s*-?\s*\d|GROUND FLOOR|[A-Z]+(?: ED)? FLOOR|TERRACE|MUMTY)$")


def _norm(s):
    return re.sub(r"\s+", " ", s.upper().replace("NINTH ED", "NINTH").replace("BASEMENT -", "BASEMENT-")).strip()


def _texts(msp):
    out = []
    for e in msp.query("TEXT MTEXT"):
        s = re.sub(r"\s+", " ", e.plain_text() if e.dxftype() == "MTEXT" else e.dxf.text).strip()
        out.append((e.dxf.insert.x, e.dxf.insert.y, s, e.dxf.get("rotation", 0)))
    return out


def read_schedule(msp) -> list[dict]:
    T = _texts(msp)
    sizes = [t for t in T if t[2] == "SIZE"]
    marks = [t for t in T if re.fullmatch(r"(C|CP|SC|CORE)\s*-\s*\d+[A-Z]?", t[2])]
    floors = [t for t in T if FLOOR_RX.match(_norm(t[2])) and abs(t[3] - 90) < 1]
    out = []
    for sx, sy, _, _ in sizes:
        def row(lab):
            return [t for t in T if t[2].upper().startswith(lab) and abs(t[0] - sx) < 50 and -1800 < t[1] - sy < 10]

        def val(y0, y1):
            return [t for t in T if sx + 200 < t[0] < sx + 2600 and y1 < t[1] < y0]
        size = [t for t in val(sy + 200, sy - 200) if re.fullmatch(r"\d{3,4}\s*X\s*\d{3,4}|AS\s*/\s*PLAN", t[2].upper())]
        rf, rg = row("REINF"), row("RINGS")
        if not size or not rf:
            continue
        bars = [t for t in val(rf[0][1] + 300, rf[0][1] - 650) if re.fullmatch(r"\+?\d{1,3}-\d{2}#", t[2])]
        ring = val(rg[0][1] + 200, rg[0][1] - 200) if rg else []
        rdia = int(re.search(r"(\d+)", ring[0][2]).group(1)) if ring and re.search(r"\d", ring[0][2]) else 8
        mk = [t for t in marks if abs(t[0] - sx - 1211) < 900 and t[1] < sy]
        if mk:
            mark = max(mk, key=lambda t: t[1])[2].replace(" ", "")
        else:
            mk = [t for t in marks if abs(t[0] - sx - 1211) < 9000 and t[1] < sy and sy - t[1] < 40000]
            mark = min(mk, key=lambda t: abs(t[0] - sx - 1211))[2].replace(" ", "") if mk else "?"
        cy = sy - 1000
        fl = sorted([t for t in floors if t[0] < sx and abs(t[1] - cy) < 1100 and sx - t[0] < 60000], key=lambda t: -t[0])[:2]
        fl = sorted(fl, key=lambda t: t[0])
        frm, to = (_norm(fl[0][2]), _norm(fl[1][2])) if len(fl) == 2 else ("?", "?")
        nums = list(map(int, re.findall(r"\d+", size[0][2])))
        b, D = nums if len(nums) == 2 else (230, 0)          # 0 = core walls "AS/PLAN"
        out.append(dict(mark=mark, frm=frm, to=to, b=b, D=D, ring=rdia, x=sx, y=sy,
                        bars=[tuple(map(int, re.findall(r"(\d+)-(\d+)", t[2])[0])) for t in sorted(bars, key=lambda t: -t[1])]))
    return out


def ring_sets(msp) -> dict[tuple, float]:
    """(b, D, nbars) -> mm of ring + link per set, from the ring detail panels."""
    labs = []
    for e in msp.query("TEXT MTEXT"):
        s = re.sub(r"\s+", " ", e.plain_text() if e.dxftype() == "MTEXT" else e.dxf.text)
        m = re.match(r"R-\s*\((\d+)\s*X\s*(\d+)\)\s*FOR\s*(\d+)", s)
        if m:
            labs.append((e.dxf.insert.x, e.dxf.insert.y, *map(int, m.groups())))
    polys = []
    for e in msp.query("LWPOLYLINE"):
        pts = [(p[0], p[1]) for p in e.get_points("xy")]
        L = sum(math.dist(a, b) for a, b in zip(pts, pts[1:])) + (math.dist(pts[-1], pts[0]) if e.closed else 0)
        xs = [p[0] for p in pts]; ys = [p[1] for p in pts]
        polys.append((e.dxf.layer, e.closed, (min(xs), min(ys), max(xs), max(ys)), L, len(pts)))
    out = {}
    for x, y, b, D, n in labs:
        frame = [p for p in polys if p[1] and p[0] == "FRAMING LINE" and p[2][0] - 50 <= x <= p[2][2] and p[2][1] - 50 <= y <= p[2][3]]
        if not frame:
            continue
        fb = min(frame, key=lambda p: (p[2][2] - p[2][0]) * (p[2][3] - p[2][1]))[2]
        sec = [p for p in polys if p[1] and re.search(r"RING CO", p[0]) and fb[0] <= p[2][0] and p[2][2] <= fb[2] and fb[1] <= p[2][1] and p[2][3] <= fb[3]]
        # the section's cover outline when drawn; else the panel frame itself (CL3: 11 of 19 COM3 panels)
        sb = min(sec, key=lambda p: p[2][0])[2] if sec else fb
        steel = [p for p in polys if p[0] == "STEEL MIN" and sb[0] - 5 <= p[2][0] and p[2][2] <= sb[2] + 5 and sb[1] - 5 <= p[2][1] and p[2][3] <= sb[3] + 5]
        if not sec and len(steel) < 3:
            continue
        if steel:
            out[(b, D, n)] = sum(p[3] for p in steel)
    return out


RING_NOTE = re.compile(r"^\s*(RINGS?|LINKS?|TIES?)\s*#?\s*(\d{1,2})\s*@\s*(\d{2,3})", re.I)
LINK_MAX_MM = 600            # a link is short (across a wall); a ring runs along the wall
ROW_GAP_MM = 600             # steel pieces closer than this in height belong to one detail row


def core_details(msp, cells: list[dict]) -> tuple[dict, list[str]]:
    """CL4: core / wall details drawn beside the schedule, one row per group of storeys: the rings and
    links of one ring set drawn in plan, with 'Ring #10@100 C/C' and 'Link #8@100 C/C' under or beside
    the row. A detail belongs to the schedule column on its left. Its steel is grouped into rows by
    height; each row takes the nearest ring / link note and stands for that column's cells nearest it in
    height. Pieces longer than LINK_MAX_MM are rings, shorter ones links; lengths are as drawn. Returns {(cell x, cell y): {"ring": (dia, s, mm),
    "link": (dia, s, mm)}} per set, and notes."""
    T = _texts(msp)
    notes = [(x, y, RING_NOTE.match(t)) for x, y, t, _ in T if RING_NOTE.match(t)]
    if not notes or not cells:
        return {}, []
    cols = sorted({round(c["x"]) for c in cells if "x" in c})
    # steel drawn in the details: open or closed polylines that are not bar dots or covers
    steel = []
    for e in msp.query("LWPOLYLINE"):
        if re.search(r"COVER|RING\s*CO|\bDO\b|DOT|FRAM|GRID|TEXT|DIM", e.dxf.layer or "", re.I):
            continue
        pts = [(p[0], p[1]) for p in e.get_points("xy")]
        if len(pts) < 3:
            continue
        L = sum(math.dist(a, b) for a, b in zip(pts, pts[1:])) + (math.dist(pts[-1], pts[0]) if e.closed else 0)
        xs = [p[0] for p in pts]; ys = [p[1] for p in pts]
        if L < 150:
            continue
        steel.append(((min(xs) + max(xs)) / 2, min(ys), max(ys), max(max(xs) - min(xs), max(ys) - min(ys)), L))
    # one detail per schedule column: the steel between that column and the next, grouped into rows by
    # height; each row takes the ring note and link note nearest it (notes sit under or beside a row)
    rings = [(x, y, m) for x, y, m in notes if m.group(1).upper().startswith("RING")]
    links = [(x, y, m) for x, y, m in notes if not m.group(1).upper().startswith("RING")]
    out, issues = {}, []
    for k, col in enumerate(cols):
        x_hi = cols[k + 1] if k + 1 < len(cols) else col + 40000
        rn = [r for r in rings if col < r[0] < x_hi]
        if not rn:
            continue
        mine = sorted((p for p in steel if col < p[0] < x_hi), key=lambda p: p[1])
        rows: list[list] = []
        for p in mine:                       # merge overlapping height ranges into rows
            if rows and p[1] <= rows[-1][0][1] + ROW_GAP_MM:
                rows[-1][0] = (min(rows[-1][0][0], p[1]), max(rows[-1][0][1], p[2]))
                rows[-1][1].append(p)
            else:
                rows.append([(p[1], p[2]), [p]])
        my_cells = [c for c in cells if round(c.get("x", -1)) == col]
        centres = [(lo + hi) / 2 for (lo, hi), _ in rows]
        for (lo, hi), ps in rows:
            rl = sum(p[4] for p in ps if p[3] > LINK_MAX_MM)
            if not rl:
                continue
            mid = (lo + hi) / 2
            near = lambda ns: min(ns, key=lambda t: abs(t[1] - mid)) if ns else None
            r = near([t for t in rn if lo - 1500 <= t[1] <= hi + 1500])
            if r is None:
                issues.append(f"core detail at y {lo:.0f}-{hi:.0f}: rings drawn but no 'Ring #d@s' note by them; not taken")
                continue
            rec = {"ring": (int(r[2].group(2)), float(r[2].group(3)), rl)}
            ll = sum(p[4] for p in ps if p[3] <= LINK_MAX_MM)
            lk = near([t for t in links if col < t[0] < x_hi and lo - 1500 <= t[1] <= hi + 1500])
            if ll and lk:
                rec["link"] = (int(lk[2].group(2)), float(lk[2].group(3)), ll)
            elif ll:
                issues.append(f"core detail at y {lo:.0f}-{hi:.0f}: links drawn with no 'Link #d@s' note; not taken")
            for c in my_cells:               # the cells this row stands for: those nearest it in height
                if lo - 2500 <= c["y"] <= hi + 2500 and min(centres, key=lambda m: abs(m - c["y"])) == mid:
                    out[(round(c["x"]), round(c["y"]))] = rec
    return out, issues


def column_members(cells, panels, storeys: list[tuple[str, str, float, str]], conv: Conventions, sheet_id: str = "",
                   cores: dict | None = None) -> tuple[list[BBSMember], list[ReviewItem]]:
    """storeys: (from band, to band, storey height mm, label for the member / site sheet).
    cores: core / wall ring details by schedule cell position, from core_details() (two columns can share a mark); used before any estimate."""
    cores = cores or {}
    members, review = [], []
    by_size = collections.defaultdict(list)
    for (b, D, n), v in panels.items():
        by_size[(min(b, D), max(b, D))].append((n, v))
    missing = set()
    for frm, to, H, label in storeys:
        for c in [c for c in cells if c["frm"] == frm and c["to"] == to and c["mark"] != "?"]:
            nb = sum(n for n, d in c["bars"])
            m = BBSMember(element="column" if c["D"] else "wall", item=f"{c['mark']}", dims=f"{c['b']}x{c['D']}" if c["D"] else "AS/PLAN",
                          description=label, sheet_id=sheet_id)
            for n, d in c["bars"]:
                m.rows.append(BBSRow(desc=f"Vertical bars {n}-{d}#", nbar=n, dia=d, cut_m=H / 1000, basis=f"storey {H:.0f}"))
                if not conv.column_lap_max_dia or d <= conv.column_lap_max_dia:
                    m.rows.append(BBSRow(desc=f"Laps {conv.column_lap_d:.0f}d", nbar=n, dia=d, cut_m=conv.column_lap_d * d / 1000))
            sets = math.ceil(H / conv.column_ring_pitch_mm)
            det = cores.get((round(c.get("x", 0)), round(c.get("y", 0))))
            if det:
                for kind, (d, sp, L) in det.items():
                    m.rows.append(BBSRow(desc=f"{kind.title()} sets #{d}@{sp:.0f}", nbar=math.ceil(H / sp), dia=d, cut_m=round(L) / 1000,
                                         basis=f"core detail: {kind}s drawn per set, {L / 1000:.1f} m"))
            elif not c["D"]:
                link = c["b"] - 2 * 25 + 2 * conv.column_link_hook_d * 8
                m.rows.append(BBSRow(desc="Links #8 per bar pair", nbar=sets * (nb // 2), dia=8, cut_m=round(link) / 1000,
                                     source="assumption", basis="one link per pair of bars per ring pitch; end rings not read"))
            else:
                cand = by_size.get((min(c["b"], c["D"]), max(c["b"], c["D"])), [])
                pick = min(cand, key=lambda t: abs(t[0] - nb)) if cand else None
                if pick and abs(pick[0] - nb) <= 4:
                    m.rows.append(BBSRow(desc=f"Ring sets @{conv.column_ring_pitch_mm:.0f}", nbar=sets, dia=c["ring"], cut_m=round(pick[1]) / 1000,
                                         basis=f"ring detail R-({c['b']}X{c['D']}) FOR {pick[0]} # BAR"))
                else:
                    a1, a2 = c["b"] - 2 * conv.column_cover_mm, c["D"] - 2 * conv.column_cover_mm
                    per = 2 * (a1 + a2) + 2 * conv.column_ring_hook_d * c["ring"]
                    nlong = max(0, round(nb * max(c["b"], c["D"]) / (c["b"] + c["D"]) / 2) - 2)
                    per += math.ceil(nlong / 2) * 2 * (min(a1, a2) + 2 * conv.column_link_hook_d * c["ring"])
                    m.rows.append(BBSRow(desc=f"Ring sets @{conv.column_ring_pitch_mm:.0f}", nbar=sets, dia=c["ring"], cut_m=round(per) / 1000,
                                         source="assumption", basis="outer ring + links to alternate bars (no ring detail read)"))
                    missing.add((c["b"], c["D"], nb))
            members.append(m)
    if missing:
        review.append(ReviewItem(element="column", severity="assumption", ref=sheet_id,
                                 text="No ring detail read for: " + ", ".join(f"{b}x{D} {n} bars" for b, D, n in sorted(missing))))
    return members, review
