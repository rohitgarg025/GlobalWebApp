from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.routers.reports import router
from app.routers.quantity_sheet import router as qs_router
from app.routers.auth import router as auth_router
from app.routers.users import router as users_router
from app.routers.projects import router as projects_router
from app.routers.project_schedule import router as schedule_router
from app.routers.hindrance_register import router as hindrance_router
from app.routers.quantity_takeoff import router as takeoff_router
from app.routers.bbs import router as bbs_router
from app.routers.drawing_register import router as drawing_router
from app.routers.release_notes import router as release_notes_router
from app.services.app_config import resolve_allowed_origins, validate_production_config
from app.services.auth_deps import require_module
from app.services.modules import MODULE_REPORT_TRANSFORMER, MODULE_QUANTITY_SHEET
from app.db.database import init_db


@asynccontextmanager
async def lifespan(app: FastAPI):
    validate_production_config()
    base = Path(__file__).parent.parent / "temp"
    (base / "outputs").mkdir(parents=True, exist_ok=True)
    init_db()
    from app.db.database import SessionLocal
    from app.services.auth_service import sync_env_admins
    with SessionLocal() as db:
        sync_env_admins(db)
    from app.services.bbs.tasks import recover_interrupted
    recover_interrupted()
    yield


app = FastAPI(
    title="Global Buildestate Report API",
    description="Excel report generation API for Global Buildestate ERP data",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=resolve_allowed_origins(),
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Accept"],
    allow_credentials=False,
)


@app.get("/api/health")
async def health():
    return {"status": "ok", "version": "1.0.0"}


app.include_router(auth_router)
app.include_router(users_router)
app.include_router(projects_router)
app.include_router(router, dependencies=[Depends(require_module(MODULE_REPORT_TRANSFORMER))])
app.include_router(qs_router, dependencies=[Depends(require_module(MODULE_QUANTITY_SHEET))])
app.include_router(schedule_router)
app.include_router(hindrance_router)
app.include_router(takeoff_router)
app.include_router(bbs_router)
app.include_router(drawing_router)
app.include_router(release_notes_router)
