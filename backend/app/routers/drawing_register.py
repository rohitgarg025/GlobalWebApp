from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, Response
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.db.models import AuthUser
from app.services import drawing_report
from app.services import drawing_service as svc
from app.db.models import Drawing, DrawingRevision
from app.services.auth_deps import require_module
from app.services.modules import MODULE_DRAWING_REGISTER, MODULE_DRAWING_REGISTER_DELETE
from app.services.project_access import project_guard, via

router = APIRouter(
    prefix="/api/drawing-register",
    tags=["drawing-register"],
    dependencies=[
        Depends(require_module(MODULE_DRAWING_REGISTER)),
        Depends(project_guard(resolvers={
            "drawing_id": via(Drawing),
            "revision_id": via(DrawingRevision, parent=("drawing_id", Drawing)),
        })),
    ],
)

_MEDIA = {"PDF": "application/pdf", "DWG": "application/acad"}


@router.get("/projects/{project_id}/drawings")
def list_drawings(project_id: int, db: Session = Depends(get_db)):
    return svc.list_drawings(db, project_id)


@router.get("/projects/{project_id}/report")
def project_report(
    project_id: int,
    format: Literal["xlsx", "csv"] = Query("xlsx"),
    db: Session = Depends(get_db),
    user: AuthUser = Depends(require_module(MODULE_DRAWING_REGISTER)),
):
    """Every live drawing and revision of the project, as Excel (default) or CSV."""
    report = drawing_report.build_report(db, project_id, user.display_name or user.email)
    if format == "csv":
        data, filename = drawing_report.to_csv(report)
        media = drawing_report.CSV_MIME
    else:
        data, filename = drawing_report.to_xlsx(report)
        media = drawing_report.XLSX_MIME
    return Response(content=data, media_type=media,
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@router.post("/projects/{project_id}/drawings", status_code=201)
async def create_drawing(
    project_id: int,
    background: BackgroundTasks,
    file: UploadFile = File(...),
    number: str = Form(...),
    title: str = Form(...),
    discipline: str = Form(...),
    remarks: str | None = Form(None),
    issue_type: str | None = Form(None),  # GFC | ADVANCE; required, checked by the service
    db: Session = Depends(get_db),
    user: AuthUser = Depends(require_module(MODULE_DRAWING_REGISTER)),
):
    drawing, rev = await svc.create_drawing(
        db, project_id, file, number, title, discipline, remarks, user.display_name or user.email, issue_type,
    )
    if rev.preview_status == "pending":
        background.add_task(svc.render_preview, rev.id)
    return drawing


@router.post("/drawings/{drawing_id}/revisions", status_code=201)
async def add_revision(
    drawing_id: int,
    background: BackgroundTasks,
    file: UploadFile = File(...),
    remarks: str | None = Form(None),
    issue_type: str | None = Form(None),  # GFC | ADVANCE; required, checked by the service
    db: Session = Depends(get_db),
    user: AuthUser = Depends(require_module(MODULE_DRAWING_REGISTER)),
):
    drawing, rev = await svc.add_revision(
        db, drawing_id, file, remarks, user.display_name or user.email, issue_type,
    )
    if rev.preview_status == "pending":
        background.add_task(svc.render_preview, rev.id)
    return drawing


@router.get("/drawings/{drawing_id}")
def get_drawing(drawing_id: int, db: Session = Depends(get_db)):
    return svc.get_drawing(db, drawing_id)


@router.delete("/drawings/{drawing_id}", status_code=204)
def delete_drawing(
    drawing_id: int,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(require_module(MODULE_DRAWING_REGISTER_DELETE)),
):
    svc.delete_drawing(db, drawing_id, user.display_name or user.email)


@router.delete("/revisions/{revision_id}")
def delete_revision(
    revision_id: int,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(require_module(MODULE_DRAWING_REGISTER_DELETE)),
):
    """Returns the drawing without the deleted revision."""
    return svc.delete_revision(db, revision_id, user.display_name or user.email)


@router.get("/revisions/{revision_id}/file")
def revision_file(revision_id: int, inline: bool = False, db: Session = Depends(get_db)):
    rev = svc.get_revision(db, revision_id)
    path = svc.revision_path(rev)
    if not path.exists():
        raise HTTPException(404, "The file for this revision is missing on the server.")
    return FileResponse(
        path,
        media_type=_MEDIA.get(rev.fmt, "application/octet-stream"),
        filename=rev.filename,
        content_disposition_type="inline" if inline else "attachment",
    )


@router.get("/revisions/{revision_id}/preview")
def revision_preview(revision_id: int, db: Session = Depends(get_db)):
    rev = svc.get_revision(db, revision_id)
    path = svc.preview_path(rev)
    if rev.preview_status != "ready" or not path.exists():
        raise HTTPException(404, "No preview for this revision.")
    return FileResponse(path, media_type="image/png")
