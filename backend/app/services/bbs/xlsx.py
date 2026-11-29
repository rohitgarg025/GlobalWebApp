"""Excel export of a BBS run, in the company BBS layout. An approved run is the issued record; a
draft (straight from the drawings) is marked DRAFT on every sheet, its rows that still need checking
(values estimated from the drawing, low-confidence reads) are shaded and listed on "To Check", and the
members it couldn't include yet are listed on "Not Included" with what each is waiting for.

Sheets (as in the company's site-reviewed BBS workbooks):
  Summary       abstract of reinforcement by element group × dia, dia-wise abstract with the
                stock-bar requirement
  BBS           one row per bar mark: a, b, c, bends, laps, cutting length, total length,
                weight, and weight split by dia; sub-totals per element group; grand total
  Inputs        every setting the engine used, with its code basis
  Notes & Checks approval record, flags the engineer resolved, rows the engineer overrode
  Shape Codes   the shape codes and their cutting-length formulas

Every sheet carries the project, revision, approver, approval date and engine version. Values
are written (not formulas): an approved BBS is a locked record.
"""
from __future__ import annotations

import math
from collections import OrderedDict
from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

NAVY = "1F3864"
HEAD_FILL = PatternFill("solid", fgColor=NAVY)
GROUP_FILL = PatternFill("solid", fgColor="FCE4D6")
SUB_FILL = PatternFill("solid", fgColor="FFF2CC")
CHECK_FILL = PatternFill("solid", fgColor="FFE699")
thin = Side(style="thin", color="BFBFBF")
BORDER = Border(left=thin, right=thin, top=thin, bottom=thin)
F9 = Font(size=9)
F9B = Font(size=9, bold=True)
F9W = Font(size=9, bold=True, color="FFFFFF")
WRAP = Alignment(wrap_text=True, vertical="top")
CENTER = Alignment(horizontal="center", vertical="center", wrap_text=True)
INT, KG, MT = "#,##0", "#,##0.00", "#,##0.000"
DASH0 = '#,##0;-#,##0;"-"'  # zero shows as "-", as on the company sheets
DIAS = [8, 10, 12, 16, 20, 25, 32]

TYPE_PLURAL = {"beam": "Beams", "column": "Columns", "footing": "Footings", "raft": "Raft", "slab": "Slabs",
               "wall": "Walls", "staircase": "Staircases", "other": "Other"}

SHAPES = [  # key, description, cutting length
    ("straight", "Straight bar", "a (+ 9d per 180° hook)"),
    ("l_bar", "Bar with one 90° leg", "a + b – 2d"),
    ("u_bar", "Bar with 90° legs both ends", "a + b + c – 4d"),
    ("crank", "Cranked bar, 45° cranks of height H", "a + 0.42 H per crank (+ 2 legs – 4d)"),
    ("link", "Closed stirrup / tie, 135° hooks", "2(a + b) + 2 × hook – 3 × 2d – 2 × 3d"),
]


def _group(b: dict) -> str:
    t = TYPE_PLURAL.get(b["member_type"], b["member_type"].title())
    return f"{t} – {b['floor_level']}" if b.get("floor_level") else t


def _abc(b: dict) -> tuple:
    """Company convention: a = main run, b and c = end legs."""
    p, k = b["params"], b["shape_key"]
    if k == "crank":
        return p.get("A"), p.get("B"), p.get("B")
    if k == "l_bar":
        return p.get("B"), p.get("A"), None
    if k == "u_bar":
        return p.get("B"), p.get("A"), p.get("C")
    return p.get("A"), p.get("B"), p.get("C")


def _bends(b: dict) -> tuple[int, int, str]:
    """(90° bends, 45° bends, note) as used for the bend deduction."""
    k, p = b["shape_key"], b["params"]
    if k == "l_bar":
        return 1, 0, ""
    if k == "u_bar":
        return 2, 0, ""
    if k == "crank":
        return (2 if p.get("B") else 0), 2 * int(p.get("n") or 2), ""
    if k == "link":
        return 3, 0, "plus 2 × 135° hook bends"
    return 0, 0, ""


def _lap(b: dict) -> float | None:
    for s in b.get("trace") or []:
        if s["rule"].startswith("Laps for bars"):
            return s["inputs"].get("lap")
    return None


def _shape_text(b: dict) -> str:
    return ", ".join(f"{k}={v:g}" if isinstance(v, (int, float)) else f"{k}={v}" for k, v in b["params"].items())


def _cell(ws, row, col, value, font=F9, fmt=None, fill=None, align=WRAP):
    c = ws.cell(row=row, column=col, value=value)
    c.font, c.border, c.alignment = font, BORDER, align
    if fmt:
        c.number_format = fmt
    if fill:
        c.fill = fill
    return c


def _header_row(ws, row, labels_widths):
    for i, (label, width) in enumerate(labels_widths, start=1):
        _cell(ws, row, i, label, F9W, fill=HEAD_FILL, align=CENTER)
        ws.column_dimensions[get_column_letter(i)].width = width
    ws.row_dimensions[row].height = 36


def _page(ws, title_row: int, footer: str) -> None:
    ws.print_title_rows = f"{title_row}:{title_row}"
    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = ws.PAPERSIZE_A3
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.oddFooter.center.text = footer + " · page &P of &N"


def _open(b: dict) -> list[dict]:
    return [f for f in b.get("flags") or [] if f.get("severity") != "info" and not f.get("resolved")]


def build(*, project: dict, run: dict, consultant: str | None = None, drawings: list[str] | None = None,
          company: str = "Global Buildestate Projects Pvt. Ltd.", waiting: list[dict] | None = None,
          specs: list[dict] | None = None) -> tuple[bytes, str]:
    st = run.get("settings") or {}
    draft = run.get("status") == "draft"
    approved = (run.get("approved_at") or "")[:10]
    made = (run.get("created_at") or "")[:10]
    title = run.get("title") or f"BBS {run['id']}"
    proj = project["name"] + (f" ({project['code']})" if project.get("code") else "")
    to_check = [b for b in run["bars"] if _open(b)]
    if draft:
        approval = (f"DRAFT – NOT APPROVED (generated {made} from the drawings)  |  {len(to_check)} shaded row(s) "
                    f"to check before cutting  |  Engine {run['engine_version']}")
        footer = f"{project['name']} · {title} · DRAFT {made} · engine {run['engine_version']}"
    else:
        approval = (f"Rev. R{run['revision']}  |  Approved by {run.get('approved_by') or '—'} on {approved}  |  "
                    f"Engine {run['engine_version']}")
        footer = f"{project['name']} · {title} · R{run['revision']} · approved by {run.get('approved_by') or ''} " \
                 f"on {approved} · engine {run['engine_version']}"
    grades = st.get("concrete_grade", "")
    if st.get("concrete_grade_by_type"):
        grades += " (" + ", ".join(f"{TYPE_PLURAL.get(t, t)} {g}" for t, g in st["concrete_grade_by_type"].items()) + ")"
    bars = run["bars"]
    dias = sorted(set(DIAS) | {b["dia_mm"] for b in bars})
    groups: OrderedDict[str, list[dict]] = OrderedDict()
    for b in bars:
        groups.setdefault(_group(b), []).append(b)

    wb = Workbook()

    # ── Summary ──
    ws = wb.active
    ws.title = "Summary"
    ws["A1"] = f"ABSTRACT OF REINFORCEMENT – {title}"
    ws["A1"].font = Font(bold=True, size=14, color=NAVY)
    ws["A2"] = f"{proj}  |  {company}  |  TMT {st.get('steel_grade', '')}  |  no wastage included"
    ws["A3"] = approval
    for a in ("A2", "A3"):
        ws[a].font = F9
    r = 5
    _header_row(ws, r, [("Element", 34)] + [(d, 10) for d in dias] + [("Total (kg)", 12), ("Total (MT)", 11),
                                                                      ("Share", 8)])
    total = sum(b["weight_kg"] for b in bars) or 1
    by_dia_total = {d: 0.0 for d in dias}
    for name, gbars in groups.items():
        r += 1
        _cell(ws, r, 1, name)
        for i, d in enumerate(dias, start=2):
            kg = sum(b["weight_kg"] for b in gbars if b["dia_mm"] == d)
            by_dia_total[d] += kg
            _cell(ws, r, i, round(kg, 2), fmt=DASH0)
        kg = sum(b["weight_kg"] for b in gbars)
        _cell(ws, r, len(dias) + 2, round(kg, 2), F9B, INT)
        _cell(ws, r, len(dias) + 3, round(kg / 1000, 3), F9B, MT)
        _cell(ws, r, len(dias) + 4, kg / total, fmt="0.0%")
    r += 1
    _cell(ws, r, 1, "TOTAL", F9W, fill=HEAD_FILL)
    for i, d in enumerate(dias, start=2):
        _cell(ws, r, i, round(by_dia_total[d], 2), F9W, DASH0, HEAD_FILL)
    _cell(ws, r, len(dias) + 2, round(sum(b["weight_kg"] for b in bars), 2), F9W, INT, HEAD_FILL)
    _cell(ws, r, len(dias) + 3, round(sum(b["weight_kg"] for b in bars) / 1000, 3), F9W, MT, HEAD_FILL)
    _cell(ws, r, len(dias) + 4, 1, F9W, "0.0%", HEAD_FILL)
    r += 1
    _cell(ws, r, 1, "Total (MT) by dia")
    for i, d in enumerate(dias, start=2):
        _cell(ws, r, i, round(by_dia_total[d] / 1000, 3), fmt='#,##0.000;-#,##0.000;"-"')

    stock_m = (st.get("stock_length_mm") or 12000) / 1000
    r += 3
    ws.cell(row=r, column=1, value=f"DIA-WISE ABSTRACT & {stock_m:g} m BAR REQUIREMENT").font = F9B
    r += 1
    head = r
    for i, label in enumerate(["Dia (mm)", "Total length (m)", "Weight (kg)", "Weight (MT)",
                               f"Equivalent {stock_m:g} m bars (nos)", "Share"], start=1):
        _cell(ws, r, i, label, F9W, fill=HEAD_FILL, align=CENTER)
    ws.row_dimensions[head].height = 30
    for d in dias:
        length = sum(b["total_length_m"] for b in bars if b["dia_mm"] == d)
        kg = by_dia_total[d]
        if not length:
            continue
        r += 1
        for i, (v, fmt) in enumerate([(d, None), (round(length, 3), KG), (round(kg, 2), KG), (round(kg / 1000, 3), MT),
                                      (math.ceil(length / stock_m), INT), (kg / total, "0.0%")], start=1):
            _cell(ws, r, i, v, fmt=fmt)
    r += 2
    ws.cell(row=r, column=1, value=f"Note: {stock_m:g} m bar count is total length ÷ {stock_m:g} (laps are already "
                                   "inside cutting lengths). Add site cutting wastage (typically 2–3 %) only for "
                                   "procurement, not for the measured bill.").font = F9
    ws.freeze_panes = "B6"
    _page(ws, 5, footer)

    # ── BBS ──
    ws = wb.create_sheet("BBS")
    ws["A1"] = f"BAR BENDING SCHEDULE – {title}".upper()
    ws["A1"].font = Font(bold=True, size=14, color=NAVY)
    ws["A2"] = f"Project: {proj}   |   Contractor: {company}" + \
               (f"   |   Structural consultant: {consultant}" if consultant else "")
    ws["A3"] = "Ref. drawings: " + (" · ".join(drawings) if drawings else "entered by hand")
    ws["A4"] = (f"Steel: TMT {st.get('steel_grade', '')}   |   Concrete: {grades}   |   Prepared by: "
                f"{run.get('created_by') or '—'}   |   " + approval)
    ws["A5"] = ("Cutting length = a + b + c + laps × lap length – bend deduction (2d per 90°, 1d per 45°, IS 2502). "
                "Unit wt = d²/162. Rounded to the nearest "
                f"{st.get('rounding_mm', 5):g} mm.")
    for a in ("A2", "A3", "A4", "A5"):
        ws[a].font = F9
    cols = [("Sr.\nNo.", 5), ("Element group", 16), ("Bar\nmark", 11), ("Description / location", 34),
            ("Dia\n(mm)", 6), ("Shape\ncode", 6), ("Shape (a, b, c)", 18), ("No. of\nmembers", 8),
            ("Bars per\nmember", 8), ("Total\nbars", 8), ("a\n(mm)", 9), ("b\n(mm)", 8), ("c\n(mm)", 8),
            ("90°\nbends", 6), ("45°\nbends", 6), ("Lap length\n(mm)", 8), ("No. of\nlaps", 7),
            ("Cutting\nlength (mm)", 10), ("Total\nlength (m)", 10), ("Unit wt\n(kg/m)", 7), ("Total wt\n(kg)", 10)]
    cols += [(d, 9) for d in dias] + [("Remarks / source", 40)]
    _header_row(ws, 7, cols)
    first_dia = 22
    r, sno = 7, 0
    letter = ord("A")
    grand_by_dia = {d: 0.0 for d in dias}
    for name, gbars in groups.items():
        r += 1
        _cell(ws, r, 2, f"{chr(letter)}.  {name.upper()}", F9B, fill=GROUP_FILL)
        for c in range(1, len(cols) + 1):
            ws.cell(row=r, column=c).fill = GROUP_FILL
        letter = letter + 1 if letter < ord("Z") else letter
        for b in gbars:
            r += 1
            sno += 1
            a, bb, c = _abc(b)
            n90, n45, note = _bends(b)
            remarks = [f"{b['member_code']}"]
            if note:
                remarks.append(note)
            if b.get("overridden"):
                remarks.append("edited by engineer")
            remarks += [f"{f['message']} — accepted ({f['resolved'].get('reason_code')})"
                        for f in b.get("flags") or [] if f.get("resolved")]
            remarks += [f"CHECK: {f['message']}" for f in _open(b)]
            vals = [(sno, INT), (name, None), (b["bar_mark"], None), (b["description"], None), (b["dia_mm"], INT),
                    (b["shape_code"], None), (_shape_text(b), None), (b["members"], INT), (b["nos_per_member"], INT),
                    (b["nos"], INT), (a, INT), (bb, INT), (c, INT), (n90, INT), (n45, INT),
                    (_lap(b), INT), (b["laps"], INT), (b["cut_length_mm"], INT), (b["total_length_m"], KG),
                    (round(b["dia_mm"] ** 2 / 162, 3), "0.000"), (b["weight_kg"], KG)]
            for i, (v, fmt) in enumerate(vals, start=1):
                _cell(ws, r, i, v, F9B if i == 21 else F9, fmt)
            for i, d in enumerate(dias):
                kg = b["weight_kg"] if b["dia_mm"] == d else None
                if kg:
                    grand_by_dia[d] += kg
                _cell(ws, r, first_dia + i, kg, fmt=KG)
            _cell(ws, r, first_dia + len(dias), "; ".join(remarks))
            if _open(b):
                for col in range(1, len(cols) + 1):
                    ws.cell(row=r, column=col).fill = CHECK_FILL
        r += 1
        _cell(ws, r, 4, f"Sub-total – {name}", F9B, fill=SUB_FILL)
        _cell(ws, r, 19, round(sum(b["total_length_m"] for b in gbars), 3), F9B, KG, SUB_FILL)
        _cell(ws, r, 21, round(sum(b["weight_kg"] for b in gbars), 2), F9B, KG, SUB_FILL)
        for i, d in enumerate(dias):
            kg = sum(b["weight_kg"] for b in gbars if b["dia_mm"] == d)
            _cell(ws, r, first_dia + i, round(kg, 2) or None, F9B, KG, SUB_FILL)
        for col in range(1, len(cols) + 1):
            ws.cell(row=r, column=col).fill = SUB_FILL
    r += 1
    _cell(ws, r, 4, "GRAND TOTAL (kg)", F9W, fill=HEAD_FILL)
    _cell(ws, r, 19, round(sum(b["total_length_m"] for b in bars), 3), F9W, KG, HEAD_FILL)
    _cell(ws, r, 21, round(sum(b["weight_kg"] for b in bars), 2), F9W, INT, HEAD_FILL)
    for i, d in enumerate(dias):
        _cell(ws, r, first_dia + i, round(grand_by_dia[d], 2), F9W, DASH0, HEAD_FILL)
    for col in range(1, len(cols) + 1):
        ws.cell(row=r, column=col).fill = HEAD_FILL
    ws.freeze_panes = "E8"
    _page(ws, 7, footer)

    # ── Inputs ──
    ws = wb.create_sheet("Inputs")
    ws["A1"] = "INPUTS & PARAMETERS – as used for this BBS"
    ws["A1"].font = Font(bold=True, size=14, color=NAVY)
    ws["A2"] = approval
    ws["A2"].font = F9
    _header_row(ws, 4, [("Parameter", 44), ("Value", 30), ("Unit", 10), ("Source / basis", 60)])
    lap = st.get("lap_rule") or {}
    lap_text = {"is456": f"max(Ld, {lap.get('tension_min_d', 30):g}φ) tension, max(Ld,c, "
                         f"{lap.get('compression_min_d', 24):g}φ) compression",
                "table": ", ".join(f"{k}: {v:g}d" for k, v in (lap.get("table") or {}).items()),
                "flat": f"{lap.get('flat_factor', 50):g}d"}.get(lap.get("mode"), "")
    hooks = st.get("hooks") or {}
    rows = [
        ("Concrete grade", grades, "", "Project setting (IS 456 Table 5: M25 minimum for moderate exposure)"),
        ("Steel grade", st.get("steel_grade"), "", "IS 1786"),
        ("Exposure", st.get("exposure", ""), "", "IS 456 Table 3"),
        *[(f"Clear cover – {TYPE_PLURAL.get(t, t)}", v, "mm", "IS 456 cl. 26.4 / Table 16")
          for t, v in (st.get("cover_mm") or {}).items()],
        ("Lap length", lap_text, "× dia", "IS 456 cl. 26.2.5.1 / drawing general notes"),
        ("Bend deductions", ", ".join(f"{k}°: {v:g}d" for k, v in (st.get("bend_deductions_d") or {}).items()), "",
         "IS 2502 / SP 34"),
        ("180° hook allowance", hooks.get("hook_180_d"), "× dia", "IS 2502"),
        ("Stirrup / tie hook (135°)", f"{hooks.get('link_hook_ext_d', 6):g}d, min {hooks.get('link_hook_min_mm', 65):g}",
         "mm", st.get("code_edition", "")),
        ("Stirrup formula", st.get("link_formula"), "", "a = B − 2c − φ, b = D − 2c − φ"),
        ("Beam end anchorage", st.get("beam_end_anchorage"), "", "IS 13920:2016 cl. 6.2.5 (Ld + 10φ)"),
        ("Extra top bars beyond support face", st.get("extra_top_fraction"), "× clear span", "SP 34 practice"),
        ("Footing / raft mesh end leg", st.get("mesh_end_leg_mm") or "D − 2c", "mm", "Drawing / site practice"),
        ("First stirrup from support face", st.get("first_link_offset_mm"), "mm", "IS 13920:2016 cl. 6.3.5"),
        ("Stock bar length", st.get("stock_length_mm"), "mm", "Standard TMT bar; laps added only beyond this"),
        ("Cutting length rounding", st.get("rounding_mm"), "mm", "Nearest"),
        ("Unit weight", "d² / 162", "kg/m", "IS 1786"),
        ("Engine version", run["engine_version"], "", "Deterministic rule engine"),
    ]
    for i, row in enumerate(rows, start=5):
        for j, v in enumerate(row, start=1):
            _cell(ws, i, j, v if not isinstance(v, (dict, list)) else str(v))
    _page(ws, 4, footer)

    # ── Notes & Checks ──
    ws = wb.create_sheet("Notes & Checks")
    ws["A1"] = "APPROVAL, RESOLVED FLAGS AND ENGINEER EDITS"
    ws["A1"].font = Font(bold=True, size=14, color=NAVY)
    ws["A2"] = approval
    ws["A2"].font = F9
    _header_row(ws, 4, [("Bar mark", 14), ("Member", 14), ("Item", 60), ("Resolution", 40), ("By", 20)])
    r = 4
    for b in bars:
        for f in b.get("flags") or []:
            if f.get("resolved"):
                r += 1
                res = f["resolved"]
                for j, v in enumerate([b["bar_mark"], b["member_code"], f["message"],
                                       f"Accepted — {res.get('reason_code')}" + (f": {res['note']}" if res.get("note")
                                                                                else ""), res.get("by")], start=1):
                    _cell(ws, r, j, v)
        if b.get("overridden"):
            r += 1
            for j, v in enumerate([b["bar_mark"], b["member_code"], "Row edited by an engineer (see trace in the app)",
                                   "Values on the BBS sheet are the edited ones", ""], start=1):
                _cell(ws, r, j, v)
    if r == 4:
        _cell(ws, 5, 1, "No flags or edits.")
    _page(ws, 4, footer)

    # ── Specs: what the BBS was calculated with, and where each value came from ──
    if specs:
        ws = wb.create_sheet("Specs & Assumptions", 1)
        ws["A1"] = "SPECIFICATIONS USED IN THIS BBS"
        ws["A1"].font = Font(bold=True, size=14, color=NAVY)
        ws["A2"] = approval
        ws["A2"].font = F9
        ws["A3"] = ("Read from the drawing where its general notes state them; otherwise taken from another drawing of "
                    "the project, or assumed to IS standards (marked ASSUMED). Check the assumed ones.")
        ws["A3"].font = F9
        _header_row(ws, 5, [("Item", 30), ("Value used", 44), ("Source", 22), ("Basis", 60)])
        label = {"drawing": "Read from the drawing", "project": "Other drawing of the project",
                 "default": "ASSUMED (IS default)", "standard": "Standard practice"}
        for i, sp in enumerate(specs, start=6):
            fill = CHECK_FILL if sp.get("source") == "default" else None
            for j, v in enumerate([sp["item"], sp["value"], label.get(sp.get("source"), sp.get("source")),
                                   sp.get("basis") or ""], start=1):
                _cell(ws, i, j, v, fill=fill)
        _page(ws, 5, footer)

    # ── To Check / Not Included (drafts) ──
    if to_check or draft:
        ws = wb.create_sheet("To Check")
        ws["A1"] = "ROWS TO CHECK BEFORE CUTTING"
        ws["A1"].font = Font(bold=True, size=14, color=NAVY)
        ws["A2"] = ("Values on these rows were estimated from the drawing (e.g. a span scaled from the grid) or read "
                    "with low confidence. Check each against the drawing / site and correct or accept it in the app.")
        ws["A2"].font = F9
        _header_row(ws, 4, [("Bar mark", 14), ("Member", 14), ("Dia", 6), ("Weight (kg)", 10),
                            ("What to check", 90)])
        r = 4
        for b in to_check:
            for f in _open(b):
                r += 1
                for j, (v, fmt) in enumerate([(b["bar_mark"], None), (b["member_code"], None), (b["dia_mm"], INT),
                                              (b["weight_kg"], KG), (f["message"], None)], start=1):
                    _cell(ws, r, j, v, fmt=fmt)
        if r == 4:
            _cell(ws, 5, 1, "Nothing to check.")
        _page(ws, 4, footer)
    if waiting:
        ws = wb.create_sheet("Not Included")
        ws["A1"] = "MEMBERS NOT IN THIS BBS YET"
        ws["A1"].font = Font(bold=True, size=14, color=NAVY)
        ws["A2"] = ("These members were found on the drawings, but something the BBS needs isn't given. Upload the "
                    "drawing that details them (often a schedule or section), or add the value in the app.")
        ws["A2"].font = F9
        _header_row(ws, 4, [("Member", 14), ("Type", 12), ("Floor", 10), ("Status", 14), ("Waiting for", 70),
                            ("Usually on", 30)])
        r = 4
        for w in waiting:
            r += 1
            needs = w.get("missing") or [{}]
            _cell(ws, r, 1, w["member_code"])
            _cell(ws, r, 2, w["member_type"])
            _cell(ws, r, 3, w.get("floor_level") or "")
            _cell(ws, r, 4, w["status"].replace("_", " "))
            _cell(ws, r, 5, "; ".join(n.get("needs") or "" for n in needs if n.get("needs")) or
                  ("two drawings disagree — choose the right value" if w["status"] == "conflict" else "sizes"))
            _cell(ws, r, 6, ", ".join(sorted({t.replace("_", " ") for n in needs for t in n.get("typical_sheet_types") or []})))
        _page(ws, 4, footer)

    # ── Shape Codes ──
    ws = wb.create_sheet("Shape Codes")
    ws["A1"] = "SHAPE CODES USED IN THIS BBS"
    ws["A1"].font = Font(bold=True, size=14, color=NAVY)
    ws["A2"] = approval
    ws["A2"].font = F9
    _header_row(ws, 4, [("Code", 8), ("Description", 44), ("Cutting length", 44)])
    codes = st.get("shape_codes") or {}
    for i, (key, desc, formula) in enumerate(SHAPES, start=5):
        for j, v in enumerate([codes.get(key, key), desc, formula], start=1):
            _cell(ws, i, j, v)
    _page(ws, 4, footer)

    buf = BytesIO()
    wb.save(buf)
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in project["name"])[:40]
    if draft:
        return buf.getvalue(), f"BBS_{safe}_DRAFT_{made}.xlsx"
    return buf.getvalue(), f"BBS_{safe}_run{run['id']}_R{run['revision']}.xlsx"
