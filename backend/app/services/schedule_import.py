"""Excel -> project schedule.

Reads what project managers already have: our own export, an MS Project "Save as Excel"
file, or a hand-made sheet. Columns are found by their header text, hierarchy comes from a
WBS column, an Outline Level column, Excel's row grouping, or the indent of the name, and
the rows are saved through the same bulk path as the grid.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from io import BytesIO

from fastapi import HTTPException
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill
from sqlalchemy.orm import Session

from app.db.models import PmActivity, QsFloor
from app.services.schedule_service import bulk_save, require_plan_editable

# field -> header texts that mean it (compared lower-case, without punctuation)
SYNONYMS: dict[str, tuple[str, ...]] = {
    "id": ("id", "code", "activity id", "task id", "unique id", "act id", "cod"),
    "wbs": ("wbs", "wbs code", "outline number", "sr no", "s no", "sl no", "sno"),
    "outline_level": ("outline level", "level", "indent level"),
    "row_type": ("type", "row type", "summary", "task type"),
    "floor": ("floor", "location", "level name", "zone", "area"),
    "name": ("name", "task name", "activity", "activity name", "description", "task",
             "activity description", "particulars"),
    "duration_days": ("duration", "days", "dur", "duration days", "original duration",
                      "planned duration"),
    "start_date": ("start", "start date", "planned start", "begin", "from", "early start"),
    "finish_date": ("finish", "finish date", "end", "end date", "planned finish", "to",
                    "early finish"),
    "predecessors": ("predecessor", "predecessors", "depends on", "dependency", "pred"),
    "quantity": ("qty", "quantity", "planned qty", "scope qty", "total qty"),
    "unit": ("unit", "uom", "units"),
}
FIELDS = list(SYNONYMS)
MAX_ROWS = 5000


def _norm(text) -> str:
    return re.sub(r"[^a-z0-9 ]+", "", str(text or "").lower().replace("_", " ")).strip()


def _header_match(text) -> str | None:
    t = _norm(text)
    if not t:
        return None
    for field, words in SYNONYMS.items():
        if t in words:
            return field
    return None


def _find_header(ws) -> tuple[int, dict[str, int]]:
    best_row, best = 0, {}
    for r, row in enumerate(ws.iter_rows(min_row=1, max_row=25, values_only=True), start=1):
        found: dict[str, int] = {}
        for c, v in enumerate(row):
            f = _header_match(v)
            if f and f not in found:
                found[f] = c
        # Ties go to the lower row: our export repeats the labels on two header rows.
        if len(found) >= len(best) and len(found) >= 2:
            best_row, best = r, found
    if "name" not in best:
        raise HTTPException(422, "Could not find a header row with a Name / Task Name column")
    return best_row, best


# ---------------------------------------------------------------------------
# Value parsing

_WEEKDAY = re.compile(r"^(mon|tue|wed|thu|fri|sat|sun)[a-z]*\.?\s+", re.I)
_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}


def parse_date(value) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, (int, float)):
        if 20000 < value < 80000:  # Excel serial day number
            return date(1899, 12, 30) + timedelta(days=int(value))
        return None
    s = _WEEKDAY.sub("", str(value).strip())
    s = re.sub(r"\s+\d{1,2}:\d{2}(:\d{2})?\s*(am|pm)?$", "", s, flags=re.I)
    m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if m:
        return date(int(m[1]), int(m[2]), int(m[3]))
    m = re.match(r"^(\d{1,2})[/\-. ](\d{1,2})[/\-. ](\d{2,4})$", s)
    if m:
        y = int(m[3])
        y = y + 2000 if y < 100 else y
        return date(y, int(m[2]), int(m[1]))  # day first, as in India and the UK
    m = re.match(r"^(\d{1,2})[\s\-]([a-z]{3})[a-z]*[\s\-,]*(\d{2,4})?$", s, re.I)
    if m and m[2].lower() in _MONTHS:
        y = int(m[3]) if m[3] else date.today().year
        y = y + 2000 if y < 100 else y
        return date(y, _MONTHS[m[2].lower()], int(m[1]))
    m = re.match(r"^([a-z]{3})[a-z]*\s+(\d{1,2}),?\s*(\d{2,4})?$", s, re.I)
    if m and m[1].lower() in _MONTHS:
        y = int(m[3]) if m[3] else date.today().year
        y = y + 2000 if y < 100 else y
        return date(y, _MONTHS[m[1].lower()], int(m[2]))
    raise ValueError(f"'{value}' is not a date")


def parse_duration(value) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return int(round(value))
    s = str(value).strip().lower().replace("?", "")
    m = re.match(r"^(-?\d+(?:\.\d+)?)\s*(e?d|e?days?|e?w|e?wks?|e?weeks?|e?mo|e?mons?|e?months?)?$", s)
    if not m:
        raise ValueError(f"'{value}' is not a duration")
    n = float(m[1])
    unit = (m[2] or "d").lstrip("e")
    if unit.startswith("w"):
        n *= 7
    elif unit.startswith("mo"):
        n *= 30
    return int(round(n))


_PRED = re.compile(r"^\s*([A-Za-z]*\d+(?:\.\d+)*)\s*(FS|SS|FF|SF)?\s*(?:([+-])\s*(\d+(?:\.\d+)?)\s*(?:e?d|e?days?|e?w|e?wks?|e?weeks?)?)?\s*$", re.I)


def parse_predecessors(value) -> list[dict]:
    """'3', '3FS+2 days', 'A003SS-1, 5' -> [{ref, type, lag}]"""
    if value is None or value == "":
        return []
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    out = []
    for part in re.split(r"[,;]", str(value)):
        if not part.strip():
            continue
        m = _PRED.match(part)
        if not m:
            raise ValueError(f"'{part.strip()}' is not a predecessor like 3 or A003FS+2")
        lag = 0
        if m[4]:
            lag = float(m[4])
            if re.search(r"w", part[m.start(4):], re.I):
                lag *= 7
            lag = int(round(lag)) * (-1 if m[3] == "-" else 1)
        out.append({"ref": m[1].upper(), "type": (m[2] or "FS").upper(), "lag": lag})
    return out


def _num(value) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).replace(",", "").strip()
    return float(s) if s else None


def _is_group_word(value) -> bool | None:
    t = _norm(value)
    if not t:
        return None
    if t in ("group", "summary", "yes", "y", "true", "g", "heading", "header", "wbs"):
        return True
    if t in ("activity", "task", "no", "n", "false", "a", "milestone"):
        return False
    return None


# ---------------------------------------------------------------------------
# Parsing a workbook


def parse_workbook(content: bytes, mapping: dict[str, int] | None = None) -> dict:
    try:
        wb = load_workbook(BytesIO(content), data_only=True)
    except Exception:
        raise HTTPException(422, "This is not an Excel (.xlsx) file")
    ws = wb.active
    header_row, detected = _find_header(ws)
    cols = {k: v for k, v in (mapping or detected).items() if k in FIELDS and v is not None}
    if "name" not in cols:
        raise HTTPException(422, "Choose which column holds the activity name")
    headers = [
        str(c.value) if c.value is not None else ""
        for c in next(ws.iter_rows(min_row=header_row, max_row=header_row))
    ]
    header_labels = {_norm(h) for h in headers if h}

    rows: list[dict] = []
    name_col = cols["name"]
    for r_idx, cells in enumerate(
        ws.iter_rows(min_row=header_row + 1, max_row=ws.max_row), start=header_row + 1
    ):
        def val(field):
            c = cols.get(field)
            return cells[c].value if c is not None and c < len(cells) else None

        name = val("name")
        if name is None or str(name).strip() == "":
            continue
        if _norm(name) in header_labels and _header_match(name) == "name":
            continue  # a repeated header line
        name_cell = cells[name_col]
        raw = str(name)
        row = {
            "line": r_idx,
            "name": raw.strip(),
            "errors": [],
            "_indent": int(getattr(name_cell.alignment, "indent", 0) or 0),
            "_spaces": len(raw) - len(raw.lstrip(" ")),
            "_outline": ws.row_dimensions[r_idx].outline_level or 0,
        }
        row["id"] = str(val("id")).strip() if val("id") not in (None, "") else None
        if isinstance(val("id"), float) and val("id").is_integer():
            row["id"] = str(int(val("id")))
        wbs = val("wbs")
        row["wbs"] = (str(int(wbs)) if isinstance(wbs, float) and wbs.is_integer() else
                      str(wbs).strip()) if wbs not in (None, "") else None
        ol = val("outline_level")
        try:
            row["outline_level"] = int(ol) if ol not in (None, "") else None
        except (TypeError, ValueError):
            row["outline_level"] = None
        row["explicit_group"] = _is_group_word(val("row_type"))
        floor = val("floor")
        row["floor"] = str(floor).strip() if floor not in (None, "") else None
        for field, parser in (("duration_days", parse_duration), ("start_date", parse_date),
                              ("finish_date", parse_date), ("predecessors", parse_predecessors),
                              ("quantity", _num)):
            try:
                row[field] = parser(val(field))
            except (ValueError, TypeError) as e:
                row[field] = [] if field == "predecessors" else None
                row["errors"].append(str(e) if isinstance(e, ValueError) else f"Bad {field}")
        unit = val("unit")
        row["unit"] = str(unit).strip().upper() if unit not in (None, "") else None
        rows.append(row)
        if len(rows) > MAX_ROWS:
            raise HTTPException(422, f"More than {MAX_ROWS} rows; split the file")

    _assign_depths(rows, use_wbs="wbs" in cols, use_outline="outline_level" in cols)
    for i, row in enumerate(rows):
        nxt = rows[i + 1] if i + 1 < len(rows) else None
        has_children = nxt is not None and nxt["depth"] > row["depth"]
        row["row_type"] = "group" if (has_children or row["explicit_group"]) else "activity"
        if row["duration_days"] is None and row["start_date"] and row["finish_date"]:
            row["duration_days"] = (row["finish_date"] - row["start_date"]).days + 1
        for k in [k for k in row if k.startswith("_")]:
            row.pop(k)

    return {
        "sheet": ws.title,
        "header_row": header_row,
        "headers": headers,
        "mapping": cols,
        "detected": detected,
        "rows": rows,
    }


def _assign_depths(rows: list[dict], use_wbs: bool, use_outline: bool) -> None:
    if use_wbs and any(r["wbs"] and "." in r["wbs"] for r in rows):
        for r in rows:
            r["depth"] = r["wbs"].count(".") if r["wbs"] else 0
    elif use_outline and any(r["outline_level"] for r in rows):
        base = min((r["outline_level"] for r in rows if r["outline_level"] is not None), default=1)
        for r in rows:
            r["depth"] = max((r["outline_level"] or base) - base, 0)
    elif any(r["_outline"] for r in rows):
        for r in rows:
            r["depth"] = r["_outline"]
    elif any(r["_indent"] for r in rows) or any(r["_spaces"] for r in rows):
        key = "_indent" if any(r["_indent"] for r in rows) else "_spaces"
        levels = sorted({r[key] for r in rows})
        rank = {v: i for i, v in enumerate(levels)}
        for r in rows:
            r["depth"] = rank[r[key]]
    else:
        for r in rows:
            r["depth"] = 0
    # A row can only be one level deeper than the row above it.
    prev = -1
    for r in rows:
        r["depth"] = min(r["depth"], prev + 1)
        prev = r["depth"]


def _json_row(r: dict) -> dict:
    out = dict(r)
    for k in ("start_date", "finish_date"):
        out[k] = r[k].isoformat() if r.get(k) else None
    out["predecessors"] = ", ".join(
        p["ref"] + (p["type"] if p["type"] != "FS" or p["lag"] else "")
        + (f"{p['lag']:+d}" if p["lag"] else "")
        for p in r.get("predecessors") or []
    )
    return out


def preview(db: Session, project_id: int, content: bytes, mapping: dict | None) -> dict:
    parsed = parse_workbook(content, mapping)
    floors = {f.name.strip().lower(): f.id for f in db.query(QsFloor).filter_by(project_id=project_id)}
    for r in parsed["rows"]:
        if r["floor"] and r["floor"].lower() not in floors:
            r["errors"].append(f"Floor '{r['floor']}' is not in Project Master; it will be left blank")
    return {
        **{k: v for k, v in parsed.items() if k != "rows"},
        "fields": FIELDS,
        "total_rows": len(parsed["rows"]),
        "groups": sum(1 for r in parsed["rows"] if r["row_type"] == "group"),
        "rows": [_json_row(r) for r in parsed["rows"][:200]],
        "error_count": sum(1 for r in parsed["rows"] if r["errors"]),
    }


def commit(
    db: Session,
    project_id: int,
    content: bytes,
    mapping: dict | None,
    mode: str,
    created_by: str | None,
) -> dict:
    """mode: append (add below), replace (clear the schedule first), update (match rows by ID)."""
    if mode not in ("append", "replace", "update"):
        raise HTTPException(422, "mode must be append, replace or update")
    require_plan_editable(db, project_id)
    parsed = parse_workbook(content, mapping)
    rows = parsed["rows"]
    if not rows:
        raise HTTPException(422, "No rows with a name were found")
    floors = {f.name.strip().lower(): f.id for f in db.query(QsFloor).filter_by(project_id=project_id)}
    existing = db.query(PmActivity).filter_by(project_id=project_id).all()
    by_code = {a.code.upper(): a for a in existing}

    deletes: list[int] = []
    if mode == "replace":
        deletes = [a.id for a in existing]

    # Row refs: by ID column when present, else by position (MS Project IDs are row numbers).
    refs: list[str] = []
    ref_of_key: dict[str, str] = {}
    for i, r in enumerate(rows):
        match = by_code.get((r["id"] or "").upper()) if mode == "update" else None
        refs.append(str(match.id) if match else f"t{i}")
        ref_of_key[str(i + 1)] = refs[i]
    for i, r in enumerate(rows):  # an ID column, when there is one, wins over row numbers
        if r["id"]:
            ref_of_key[r["id"].upper()] = refs[i]
    for i, r in enumerate(rows):
        if r["wbs"]:
            ref_of_key.setdefault(r["wbs"].upper(), refs[i])

    upserts: list[dict] = []
    stack: list[tuple[int, str]] = []  # (depth, ref) of open groups
    for i, r in enumerate(rows):
        while stack and stack[-1][0] >= r["depth"]:
            stack.pop()
        parent = stack[-1][1] if stack else None
        if r["row_type"] == "group":
            stack.append((r["depth"], refs[i]))
        preds = []
        for p in r["predecessors"] or []:
            ref = ref_of_key.get(p["ref"])
            if ref is None and p["ref"] in by_code and mode != "replace":
                ref = str(by_code[p["ref"]].id)
            if ref is None:
                raise HTTPException(422, {"errors": [{
                    "ref": None, "field": "predecessors",
                    "message": f"Row {r['line']}: predecessor {p['ref']} not found in the file",
                }]})
            preds.append({"ref": ref, "type": p["type"], "lag": p["lag"]})
        upserts.append({
            "ref": refs[i],
            "row_type": r["row_type"],
            "name": r["name"],
            "parent_ref": parent,
            "floor_id": floors.get((r["floor"] or "").lower()),
            "duration_days": r["duration_days"],
            "start_date": r["start_date"].isoformat() if r["start_date"] and not preds else None,
            "predecessors": [] if r["row_type"] == "group" else preds,
            "quantity": r["quantity"],
            "unit": r["unit"],
        })

    if mode == "update":
        # Keep rows that are not in the file where they are, and put the file's rows after.
        in_file = {u["ref"] for u in upserts}
        order = [str(a.id) for a in sorted(existing, key=lambda a: (a.sort_order, a.id))
                 if str(a.id) not in in_file] + [u["ref"] for u in upserts]
    elif mode == "append":
        order = [str(a.id) for a in sorted(existing, key=lambda a: (a.sort_order, a.id))] \
            + [u["ref"] for u in upserts]
    else:
        order = [u["ref"] for u in upserts]
    try:
        result = bulk_save(db, project_id, upserts, deletes, order, created_by)
    except HTTPException as e:
        if isinstance(e.detail, dict) and "errors" in e.detail:
            line_of = {refs[i]: rows[i]["line"] for i in range(len(rows))}
            for err in e.detail["errors"]:
                if err.get("ref") in line_of:
                    err["message"] = f"Row {line_of[err['ref']]}: {err['message']}"
        raise
    result["imported"] = len(upserts)
    return result


def template() -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Schedule"
    headers = ["WBS", "Name", "Floor", "Days", "Start", "Finish", "Predecessors", "Qty", "Unit"]
    ws.append(headers)
    for c in range(1, len(headers) + 1):
        ws.cell(row=1, column=c).font = Font(bold=True)
        ws.cell(row=1, column=c).fill = PatternFill("solid", fgColor="F1F3F6")
    today = date.today()
    ws.append(["1", "Substructure", None, None, None, None, None, None, None])
    ws.append(["1.1", "Excavation", None, 10, today, None, None, 1200, "CUM"])
    ws.append(["1.2", "PCC", None, 4, None, None, "2", 80, "CUM"])
    ws.append(["1.3", "Footing RCC", None, 12, None, None, "3SS+2", 350, "CUM"])
    ws.append(["2", "Superstructure", None, None, None, None, None, None, None])
    ws.append(["2.1", "Ground floor slab", "Ground Floor", 15, None, None, "4", 220, "CUM"])
    for r in range(2, 8):
        ws.cell(row=r, column=5).number_format = "DD/MM/YYYY"
    for col, width in zip("ABCDEFGHI", (7, 36, 14, 7, 12, 12, 14, 9, 7)):
        ws.column_dimensions[col].width = width
    notes = wb.create_sheet("How to fill")
    for line in [
        "One row per activity or group. Only Name is required.",
        "WBS: 1, 1.1, 1.2.1 … sets the hierarchy. Rows with rows under them become groups.",
        "Days: 10, 10d, 2w. Start: dd/mm/yyyy. Finish is optional (worked out from Days).",
        "Predecessors: row number from the WBS/row order (e.g. 3), or an ID like A003, "
        "with an optional link type and lag: 3FS+2, 5SS, A007FF-1. Separate several with commas.",
        "Floor must match a floor in Project Master. Columns can be in any order.",
        "MS Project: File > Save As > Excel, then import that file; Outline Level and "
        "Predecessors are read as-is.",
    ]:
        notes.append([line])
    notes.column_dimensions["A"].width = 120
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()

