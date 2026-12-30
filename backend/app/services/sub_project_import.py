"""ERP "Sub Project Master" Excel -> sub-project master.

The same plan is built for the preview and for the import, so what the user saw is what is
saved. Importing a newer export of the same list again only applies the differences.

A sheet project is matched to an app project by name, else by the codes of its sub-projects
already in the app (a project named differently in the ERP is matched by hand once, and by its
codes from then on). Rows are matched to sub-projects by code, else by name.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from io import BytesIO

from fastapi import HTTPException
from openpyxl import load_workbook
from sqlalchemy.orm import Session

from app.db.models import AuthUser, Project, ProjectMember, SubProject
from app.services.project_access import OWNER
from app.services.sub_project_service import ACTIVE, ARCHIVED, clean, norm

MAX_BYTES = 5 * 1024 * 1024
MAX_ROWS = 5000
HEADERS = {
    "project": ("project name", "project"),
    "name": ("sub project", "sub project name", "subproject", "subproject name"),
    "code": ("sub project code", "subproject code", "code"),
    "status": ("status",),
}
_DELETED = ("delete", "deleted")

NEW, SKIP = "new", "skip"  # besides an app project's id, what to do with a sheet project


@dataclass
class Row:
    line: int  # Excel row number
    project: str
    name: str
    code: str | None
    deleted: bool
    action: str = ""  # create | update | archive | unchanged | skip | conflict
    note: str | None = None
    target: SubProject | None = None
    final_name: str = ""


@dataclass
class SheetProject:
    name: str
    rows: list[Row] = field(default_factory=list)
    project: Project | None = None
    choice: str | None = None  # new | skip, when there is no app project
    matched_by: str | None = None  # name | code | user


def read_rows(data: bytes) -> list[Row]:
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "This file is larger than 5 MB.")
    try:
        wb = load_workbook(BytesIO(data), data_only=True)
    except Exception:
        raise HTTPException(422, "Could not read this file. Upload the Sub Project Master as .xlsx.")
    for ws in wb.worksheets:
        found = _find_header(ws)
        if found:
            break
    else:
        raise HTTPException(422, "No 'Project Name' and 'Sub Project' columns found in this file.")
    header, cols = found

    def cell(values, key) -> str:
        i = cols.get(key)
        return clean(values[i]) if i is not None and values[i] is not None else ""

    rows = []
    for line, values in enumerate(ws.iter_rows(min_row=header + 1, values_only=True), start=header + 1):
        project, name = cell(values, "project"), cell(values, "name")
        if not project or not name:  # blank lines and the page footer
            continue
        rows.append(Row(line, project, name, cell(values, "code") or None,
                        cell(values, "status").lower() in _DELETED))
        if len(rows) > MAX_ROWS:
            raise HTTPException(422, f"This file has more than {MAX_ROWS} sub-projects.")
    if not rows:
        raise HTTPException(422, "This file has no sub-projects in it.")
    return rows


def _find_header(ws) -> tuple[int, dict[str, int]] | None:
    for r, values in enumerate(ws.iter_rows(max_row=30, values_only=True), start=1):
        texts = [norm(v).replace("-", " ") for v in values]
        cols = {key: texts.index(w) for key, words in HEADERS.items()
                for w in reversed(words) if w in texts}
        if "project" in cols and "name" in cols:
            return r, cols
    return None


def _match_projects(db: Session, rows: list[Row], mapping: dict) -> list[SheetProject]:
    projects = db.query(Project).all()
    by_id = {p.id: p for p in projects}
    by_name = {norm(p.name): p for p in projects}
    code_owner = {norm(c): pid for c, pid in db.query(SubProject.code, SubProject.project_id)
                  .filter(SubProject.code.isnot(None))}
    chosen = {norm(k): v for k, v in mapping.items()}

    out: dict[str, SheetProject] = {}
    for row in rows:
        out.setdefault(norm(row.project), SheetProject(row.project)).rows.append(row)
    for key, sp in out.items():
        choice = chosen.get(key)
        owners = {code_owner[norm(r.code)] for r in sp.rows if r.code and norm(r.code) in code_owner}
        if choice == SKIP or (choice == NEW and key not in by_name):
            sp.choice = choice
        elif choice not in (None, NEW, SKIP):
            sp.project = by_id.get(choice) if isinstance(choice, int) else None
            if sp.project is None:
                raise HTTPException(422, f"The project chosen for '{sp.name}' doesn't exist.")
            sp.matched_by = "user"
        elif key in by_name:
            sp.project, sp.matched_by = by_name[key], "name"
        elif len(owners) == 1:
            sp.project, sp.matched_by = by_id[owners.pop()], "code"
        else:
            sp.choice = NEW
    return list(out.values())


def _plan(db: Session, rows: list[Row], mapping: dict) -> list[SheetProject]:
    """Decides every row's action. Changes nothing in the database."""
    sheet = _match_projects(db, rows, mapping)
    subs = db.query(SubProject).all()
    by_code = {norm(s.code): s for s in subs if s.code}
    names: dict[int, dict[str, SubProject]] = {}
    for s in subs:
        names.setdefault(s.project_id, {})[norm(s.name)] = s
    active = {pid: sum(s.status == ACTIVE for s in group.values()) for pid, group in names.items()}

    seen_codes: set[str] = set()
    # two sheet projects can go to one app project, so names are checked per target
    seen_names: set[tuple] = set()
    seen_subs: set[int] = set()

    def conflict(row: Row, note: str) -> None:
        row.action, row.note = "conflict", note

    for sp in sheet:
        pid = sp.project.id if sp.project else None
        key = pid if pid is not None else norm(sp.name)
        mine = names.get(pid, {}) if pid is not None else {}
        live_names = {norm(r.name) for r in sp.rows if not r.deleted}
        # deleted rows last: a project may only lose a sub-project while another stays active
        for row in sorted(sp.rows, key=lambda r: r.deleted):
            # the one named after the project carries the app's name for that project
            whole = norm(row.name) == norm(sp.name)
            row.final_name = sp.project.name if whole and sp.project else row.name
            if sp.choice == SKIP:
                row.action, row.note = "skip", "Project not imported"
                continue
            code_hit = by_code.get(norm(row.code)) if row.code else None
            name_hit = mine.get(norm(row.final_name))
            if row.deleted:
                hit = None
                if code_hit and code_hit.project_id == pid:
                    hit = code_hit
                elif (name_hit and not (row.code and name_hit.code)
                      and norm(row.name) not in live_names):
                    hit = name_hit  # by name only when no other code or row claims that name
                if hit is None or hit.status == ARCHIVED:
                    row.action, row.note = "skip", "Deleted in the ERP"
                elif active.get(pid, 0) <= 1:
                    conflict(row, "Deleted in the ERP, but it is the project's only active sub-project")
                else:
                    row.action, row.target, row.note = "archive", hit, "Deleted in the ERP"
                    active[pid] -= 1
                continue

            if row.code and norm(row.code) in seen_codes:
                conflict(row, f"Code {row.code} is in this file twice")
            elif (key, norm(row.final_name)) in seen_names:
                conflict(row, "This sub-project is in this file twice")
            elif code_hit and code_hit.project_id != pid:
                conflict(row, f"Code {row.code} is already used in another project")
            elif code_hit and name_hit and code_hit is not name_hit:
                conflict(row, f"Code {row.code} belongs to '{code_hit.name}' in the app")
            elif (code_hit or name_hit) and (code_hit or name_hit).id in seen_subs:
                conflict(row, "Another row of this file already updates this sub-project")
            if row.action:
                continue
            if row.code:
                seen_codes.add(norm(row.code))
            seen_names.add((key, norm(row.final_name)))

            hit = code_hit or name_hit
            if hit is None:
                row.action = "create"
                if pid is not None:
                    active[pid] = active.get(pid, 0) + 1
                continue
            row.target = hit
            seen_subs.add(hit.id)
            notes = []
            if norm(hit.name) != norm(row.final_name):
                notes.append(f"Renamed from '{hit.name}'")
            if row.code and hit.code != row.code:
                notes.append(f"Code changed from {hit.code}" if hit.code else "Code added")
            row.action, row.note = ("update", "; ".join(notes)) if notes else ("unchanged", None)
    return sheet


def _summary(sheet: list[SheetProject]) -> dict:
    counts = dict.fromkeys(("create", "update", "archive", "unchanged", "skip", "conflict"), 0)
    for sp in sheet:
        for r in sp.rows:
            counts[r.action] += 1
    return {
        "counts": counts,
        "new_projects": sum(_makes_project(sp) for sp in sheet),
        "projects": [{
            "name": sp.name,
            "project_id": sp.project.id if sp.project else None,
            "project_name": sp.project.name if sp.project else None,
            "matched_by": sp.matched_by,
            "choice": sp.choice,
            "rows": [{"line": r.line, "name": r.final_name, "code": r.code,
                      "action": r.action, "note": r.note} for r in sp.rows],
        } for sp in sheet],
    }


def _makes_project(sp: SheetProject) -> bool:
    return sp.project is None and any(r.action == "create" for r in sp.rows)


def preview(db: Session, data: bytes, mapping: dict) -> dict:
    return _summary(_plan(db, read_rows(data), mapping))


def commit(db: Session, data: bytes, mapping: dict, user: AuthUser) -> dict:
    sheet = _plan(db, read_rows(data), mapping)
    result = _summary(sheet)
    who = user.display_name or user.email
    for sp in sheet:
        project = sp.project
        if _makes_project(sp):
            project = Project(name=sp.name, status="active", created_by=who)
            db.add(project)
            db.flush()
            db.add(ProjectMember(project_id=project.id, user_id=user.id, role=OWNER, created_by_id=user.id))
        for r in sp.rows:
            if r.action == "create":
                db.add(SubProject(project_id=project.id, name=r.final_name, code=r.code,
                                  status=ACTIVE, created_by=who))
            elif r.action == "update":
                r.target.name = r.final_name
                r.target.code = r.code or r.target.code
            elif r.action == "archive":
                r.target.status = ARCHIVED
    db.commit()
    return result
