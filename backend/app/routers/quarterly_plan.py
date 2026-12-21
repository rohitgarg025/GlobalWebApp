"""Quarterly Plan (head office): Summary Sheet across projects. Phase 2 adds Create PQS."""
from datetime import date

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.db.models import AuthUser
from app.services import qp_bands
from app.services import qp_pqs_service as pqs
from app.services import quarterly_plan_service as svc
from app.services.auth_deps import require_module
from app.services.modules import MODULE_QUARTERLY_PLAN, MODULE_QUARTERLY_PLAN_BANDS
from app.services.project_access import has_all_projects

router = APIRouter(prefix="/api/quarterly-plan", tags=["quarterly-plan"])
_user = require_module(MODULE_QUARTERLY_PLAN)
_band_editor = require_module(MODULE_QUARTERLY_PLAN_BANDS)


def _all_projects_user(user: AuthUser = Depends(_user), db: Session = Depends(get_db)) -> AuthUser:
    """The Summary Sheet compares every project: only roles with all-project access see it."""
    if not has_all_projects(db, user):
        raise HTTPException(403, "The Summary Sheet needs all-project access. Ask an administrator.")
    return user


@router.get("/items")
def list_items(_: AuthUser = Depends(_user)):
    return svc.items()


class BandsUpdate(BaseModel):
    """Lower limits (%, up to 2 decimals) of the editable bands; leave Orange (or Yellow and Orange) out for fewer levels."""
    green: float
    yellow: float | None = None
    orange: float | None = None


@router.get("/bands")
def get_bands(db: Session = Depends(get_db), _: AuthUser = Depends(_user)):
    """The company-wide achievement colour bands, top (Blue) to bottom (Red)."""
    return qp_bands.get(db)


@router.put("/bands")
def save_bands(body: BandsUpdate, db: Session = Depends(get_db),
               user: AuthUser = Depends(_band_editor), _: AuthUser = Depends(_user)):
    return qp_bands.save(db, body.model_dump(), user.display_name or user.email)


@router.delete("/bands")
def reset_bands(db: Session = Depends(get_db),
                _e: AuthUser = Depends(_band_editor), _: AuthUser = Depends(_user)):
    """Back to the default bands (Blue >= 101, Green 75-100, Yellow 50-74, Red <= 49)."""
    return qp_bands.reset(db)


# ─── Create PQS ──────────────────────────────────────────────────────────────────────────

@router.get("/pqs/options")
def pqs_options(db: Session = Depends(get_db), user: AuthUser = Depends(_user)):
    """Projects the user can open, period choices and the high-level work items."""
    return pqs.options(db, user)


@router.get("/pqs")
def get_pqs(project_id: int, fy_year: int, quarter: int,
            db: Session = Depends(get_db), user: AuthUser = Depends(_user)):
    return pqs.get_sheet(db, user, project_id, fy_year, quarter)


@router.put("/pqs")
def save_pqs(project_id: int, fy_year: int, quarter: int, body: dict = Body(...),
             db: Session = Depends(get_db), user: AuthUser = Depends(_user)):
    """Head office sets the high-level work items; the project team the rows under them."""
    return pqs.save_sheet(db, user, project_id, fy_year, quarter, body)


@router.delete("/pqs")
def delete_pqs(project_id: int, fy_year: int, quarter: int, version: str | None = None,
               db: Session = Depends(get_db), user: AuthUser = Depends(_user)):
    """Delete the quarter's planning data (sheet and Summary Sheet numbers). Head office / admin."""
    return pqs.delete_sheet(db, user, project_id, fy_year, quarter, version)


@router.get("/filters")
def filter_options(db: Session = Depends(get_db), user: AuthUser = Depends(_all_projects_user)):
    return svc.filters(db, user)


def _summary(db, user, project_ids, quarters, fy_years):
    return svc.summary(db, user, project_ids or None, quarters or None, fy_years or None)


@router.get("/summary")
def summary(
    project_ids: list[int] = Query(default=[]),
    quarters: list[int] = Query(default=[]),
    fy_years: list[int] = Query(default=[]),
    db: Session = Depends(get_db),
    user: AuthUser = Depends(_all_projects_user),
):
    """Projects outside the user's access are silently left out."""
    return _summary(db, user, project_ids, quarters, fy_years)


@router.get("/summary/export")
def export_summary(
    project_ids: list[int] = Query(default=[]),
    quarters: list[int] = Query(default=[]),
    fy_years: list[int] = Query(default=[]),
    db: Session = Depends(get_db),
    user: AuthUser = Depends(_all_projects_user),
):
    data = _summary(db, user, project_ids, quarters, fy_years)
    data["bands"] = qp_bands.current_mins(db)
    name = f"Quarterly_Plan_Summary_{date.today().isoformat()}.xlsx"
    return Response(
        content=svc.summary_xlsx(data),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )
