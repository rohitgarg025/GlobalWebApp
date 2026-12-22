from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.db.models import AuthRole, AuthUser
from app.models.schemas import GoogleLoginRequest, LoginResponse, AuthUserOut
from app.services import auth_service
from app.services.auth_deps import get_current_user
from app.services.project_access import user_projects
from app.services.rate_limit import rate_limit

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.get("/config")
async def auth_config():
    """Public sign-in settings for the web app, read from the environment
    (AWS: SSM /gbe/GOOGLE_CLIENT_ID; Fly: secret GOOGLE_CLIENT_ID).
    google_client_id is null when Google sign-in is not configured."""
    return {"google_client_id": auth_service.google_client_id() or None}


@router.post(
    "/google",
    response_model=LoginResponse,
    dependencies=[Depends(rate_limit("auth_google", limit=10, window_seconds=60))],
)
def google_login(body: GoogleLoginRequest, db: Session = Depends(get_db)):
    # Not async: this calls Google, and FastAPI runs plain functions in a worker thread,
    # so a slow reply doesn't block every other request.
    try:
        result = auth_service.login(db, body.id_token)
    except auth_service.AccessDeniedError as e:
        raise HTTPException(
            status_code=403,
            detail={"code": auth_service.ACCESS_DENIED_CODE, "message": str(e)},
        )
    except auth_service.AuthError as e:
        raise HTTPException(status_code=401, detail=str(e))
    return result


class DevLoginRequest(BaseModel):
    email: str | None = None


@router.post(
    "/dev-login",
    response_model=LoginResponse,
    dependencies=[Depends(rate_limit("auth_dev_login", limit=5, window_seconds=60))],
)
async def dev_login(body: DevLoginRequest | None = None, db: Session = Depends(get_db)):
    """Explicit local-development shortcut; disabled unless ENABLE_DEV_LOGIN=1
    is set in a development environment."""
    if not auth_service.dev_login_enabled():
        raise HTTPException(status_code=403, detail="Dev login is disabled.")

    configured_email = auth_service.dev_login_email()
    requested_email = ((body.email if body else "") or "").strip().lower()
    if requested_email and requested_email != configured_email:
        raise HTTPException(status_code=403, detail="Dev login email is fixed by configuration.")

    user = auth_service.provision_user(
        db, configured_email, name="Dev User", bootstrap_admin=False
    )
    return auth_service.issue_session(db, user)


@router.get("/me", response_model=AuthUserOut)
async def me(user: AuthUser = Depends(get_current_user), db: Session = Depends(get_db)):
    role = db.query(AuthRole).filter(AuthRole.id == user.role_id).first()
    return auth_service.user_out(user, role, projects=user_projects(db, user))
