"""Quarterly Plan (head office): Summary Sheet across projects. Phase 2 adds Create PQS."""
from datetime import date

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.db.models import AuthUser
from app.services import quarterly_plan_service as svc
from app.services.auth_deps import require_module
from app.services.modules import MODULE_QUARTERLY_PLAN

router = APIRouter(prefix="/api/quarterly-plan", tags=["quarterly-plan"])
_user = require_module(MODULE_QUARTERLY_PLAN)


@router.get("/items")
def list_items(_: AuthUser = Depends(_user)):
    return svc.items()


@router.get("/filters")
def filter_options(db: Session = Depends(get_db), user: AuthUser = Depends(_user)):
    return svc.filters(db, user)


def _summary(db, user, project_ids, quarters, fy_years):
    return svc.summary(db, user, project_ids or None, quarters or None, fy_years or None)


@router.get("/summary")
def summary(
    project_ids: list[int] = Query(default=[]),
    quarters: list[int] = Query(default=[]),
    fy_years: list[int] = Query(default=[]),
    db: Session = Depends(get_db),
    user: AuthUser = Depends(_user),
):
    """Projects outside the user's access are silently left out."""
    return _summary(db, user, project_ids, quarters, fy_years)


@router.get("/summary/export")
def export_summary(
    project_ids: list[int] = Query(default=[]),
    quarters: list[int] = Query(default=[]),
    fy_years: list[int] = Query(default=[]),
    db: Session = Depends(get_db),
    user: AuthUser = Depends(_user),
):
    data = _summary(db, user, project_ids, quarters, fy_years)
    name = f"Quarterly_Plan_Summary_{date.today().isoformat()}.xlsx"
    return Response(
        content=svc.summary_xlsx(data),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )
