"""Google ID-token verification, user provisioning and JWT session tokens."""

import json
import logging
import secrets
from datetime import datetime, timedelta, timezone

import jwt
import requests
from google.auth import exceptions as google_auth_exceptions
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token as google_id_token
from sqlalchemy.orm import Session

from app.db.models import AuthRole, AuthUser
from app.services.app_config import env, is_development, is_production
from dotenv import load_dotenv

TOKEN_TTL_DAYS = 7
JWT_ALGORITHM = "HS256"
_FALLBACK_SECRET: str | None = None
_FALLBACK_SECRET_WARNED = False

load_dotenv()

class AuthError(Exception):
    """Raised for any authentication failure; routers map it to 401."""


class AuthConfigError(Exception):
    """Raised when required auth configuration is missing or invalid."""


def google_client_id() -> str:
    return env("GOOGLE_CLIENT_ID")


def _load_admin_allowlist() -> set[str]:
    """Emails made global admins on first sign-in, from the ADMIN_EMAILS env var.

    Comma- (or semicolon-) separated; set in backend/.env locally, in SSM
    /gbe/ADMIN_EMAILS on AWS and with `fly secrets set` on Fly."""
    raw = env("ADMIN_EMAILS").replace(";", ",")
    return {email.strip().lower() for email in raw.split(",") if email.strip()}


def admin_allowlist() -> set[str]:
    return _load_admin_allowlist()


def admin_emails() -> set[str]:
    return admin_allowlist()


def normalize_email(email: str | None) -> str:
    return (email or "").strip().lower()


def is_allowlisted(email: str | None) -> bool:
    return normalize_email(email) in admin_allowlist()


ACCESS_DENIED_CODE = "ACCESS_NOT_GRANTED"
ACCESS_DENIED_MESSAGE = (
    "Your Google account does not currently have access to Global Buildestate. "
    "Please contact your administrator to request access."
)


class AccessDeniedError(Exception):
    """Verified Google identity is not present in the admin allowlist."""


def dev_login_email() -> str:
    return (env("DEV_LOGIN_EMAIL") or "dev@local").lower()


def dev_login_enabled() -> bool:
    """Dev login is off unless explicitly enabled in a development environment."""
    if env("DISABLE_DEV_LOGIN") == "1":
        return False
    if env("ENABLE_DEV_LOGIN") != "1":
        return False
    return is_development()


def auth_secret_key() -> str:
    key = env("AUTH_SECRET_KEY")
    if key:
        if is_production() and len(key) < 32:
            raise AuthConfigError("AUTH_SECRET_KEY must be at least 32 characters in production.")
        return key
    if is_production():
        raise AuthConfigError("AUTH_SECRET_KEY is required in production-like environments.")

    global _FALLBACK_SECRET, _FALLBACK_SECRET_WARNED
    if _FALLBACK_SECRET is None:
        _FALLBACK_SECRET = secrets.token_hex(32)
        if not _FALLBACK_SECRET_WARNED:
            logging.getLogger(__name__).warning(
                "AUTH_SECRET_KEY is not set: using a random development-only key, "
                "so every restart signs all users out."
            )
            _FALLBACK_SECRET_WARNED = True
    return _FALLBACK_SECRET


GOOGLE_TIMEOUT_SECONDS = 5


class _IPv4Adapter(requests.adapters.HTTPAdapter):
    """Connects over IPv4 only: binding to an IPv4 address makes IPv6 attempts fail at once."""

    def init_poolmanager(self, *args, **kwargs):
        super().init_poolmanager(*args, source_address=("0.0.0.0", 0), **kwargs)


class _GoogleRequest(google_requests.Request):
    """Google transport that tries IPv4 first, with a short timeout.

    Python tries addresses one by one, so on a network with broken IPv6 the default transport
    waits minutes before reaching a working IPv4 address. If IPv4 fails, the default is used."""

    def __call__(self, url, method="GET", body=None, headers=None,
                 timeout=GOOGLE_TIMEOUT_SECONDS, **kwargs):
        with requests.Session() as session:
            session.mount("https://", _IPv4Adapter())
            try:
                return google_requests.Request(session)(url, method, body, headers, timeout, **kwargs)
            except google_auth_exceptions.TransportError:
                pass
        return super().__call__(url, method, body, headers, timeout, **kwargs)


def verify_google_token(id_token_str: str) -> dict:
    """Verify a Google ID token and return {email, name, picture}."""
    client_id = google_client_id()
    if not client_id:
        raise AuthError("Server is missing GOOGLE_CLIENT_ID configuration.")
    try:
        info = google_id_token.verify_oauth2_token(
            id_token_str, _GoogleRequest(), audience=client_id
        )
    except google_auth_exceptions.TransportError as e:
        logging.getLogger(__name__).warning("Could not fetch Google's certificates: %s", e)
        raise AuthError("Could not reach Google to verify the sign-in. Please try again.")
    except (ValueError, google_auth_exceptions.GoogleAuthError) as e:
        raise AuthError(f"Invalid Google token: {e}")
    email = (info.get("email") or "").lower()
    if not email or not info.get("email_verified", False):
        raise AuthError("Google account has no verified email.")
    return {
        "email": email,
        "name": info.get("name") or email,
        "picture": info.get("picture"),
    }


def get_role_modules(role: AuthRole) -> list:
    try:
        return json.loads(role.modules or "[]")
    except (ValueError, TypeError):
        return []



def login(db: Session, id_token_str: str) -> dict:
    """Verify the Google token, find-or-create the user, return token + profile.

    Signup is open: any verified Google account gets an account on first sign-in, with the
    guest role and no projects, until an admin adds them to projects. Emails in
    the ADMIN_EMAILS env var are made global admins on their first sign-in."""
    profile = verify_google_token(id_token_str)
    user = provision_user(db, profile["email"], profile["name"], profile["picture"])
    return issue_session(db, user)


def provision_user(
    db: Session,
    email: str,
    name: str = None,
    picture: str = None,
    *,
    bootstrap_admin: bool = True,
) -> AuthUser:
    email = email.lower()
    user = db.query(AuthUser).filter(AuthUser.email == email).first()

    admin_role = db.query(AuthRole).filter(AuthRole.name == "admin").first()
    guest_role = db.query(AuthRole).filter(AuthRole.name == "guest").first()

    if user is None:
        admins = admin_emails()
        role = (
            admin_role
            if bootstrap_admin and email in admins and admin_role is not None
            else guest_role
        )
        if role is None:
            raise AuthConfigError("Required auth role is missing.")
        user = AuthUser(email=email, role_id=role.id)
        db.add(user)
    elif bootstrap_admin and email in admin_emails() and admin_role is not None:
        # ADMIN_EMAILS users are always admin, even if their role was changed earlier.
        user.role_id = admin_role.id

    if name:
        user.display_name = name
    if picture:
        user.picture_url = picture
    user.last_login_at = datetime.utcnow()
    db.commit()
    db.refresh(user)
    return user


def ensure_env_admin(db: Session, user: AuthUser) -> bool:
    """Give an ADMIN_EMAILS user the admin role if they lack it. Returns True if changed."""
    if not is_allowlisted(user.email):
        return False
    admin_role = db.query(AuthRole).filter(AuthRole.name == "admin").first()
    if admin_role is None or user.role_id == admin_role.id:
        return False
    user.role_id = admin_role.id
    db.commit()
    db.refresh(user)
    return True


def sync_env_admins(db: Session) -> int:
    """Make every existing user listed in ADMIN_EMAILS an admin. Returns how many changed."""
    admins = admin_allowlist()
    admin_role = db.query(AuthRole).filter(AuthRole.name == "admin").first()
    if not admins or admin_role is None:
        return 0
    users = (
        db.query(AuthUser)
        .filter(AuthUser.role_id != admin_role.id)
        .all()
    )
    changed = 0
    for user in users:
        if normalize_email(user.email) in admins:
            user.role_id = admin_role.id
            changed += 1
    if changed:
        db.commit()
        logging.getLogger(__name__).info("ADMIN_EMAILS: promoted %d existing user(s) to admin", changed)
    return changed


def issue_session(db: Session, user: AuthUser) -> dict:
    role = db.query(AuthRole).filter(AuthRole.id == user.role_id).first()
    modules = get_role_modules(role)
    now = datetime.now(timezone.utc)
    token = jwt.encode(
        {
            "sub": str(user.id),
            "email": user.email,
            "iat": now,
            "exp": now + timedelta(days=TOKEN_TTL_DAYS),
        },
        auth_secret_key(),
        algorithm=JWT_ALGORITHM,
    )
    from app.services.project_access import user_projects

    return {
        "token": token,
        "user": user_out(user, role, modules, projects=user_projects(db, user)),
    }


def decode_session_token(token: str) -> dict:
    try:
        return jwt.decode(token, auth_secret_key(), algorithms=[JWT_ALGORITHM])
    except jwt.ExpiredSignatureError:
        raise AuthError("Session expired. Please sign in again.")
    except jwt.InvalidTokenError:
        raise AuthError("Invalid session token.")


def user_out(user: AuthUser, role: AuthRole, modules: list = None, projects: list = None) -> dict:
    """projects ([{id, name, role}]) is included only where the caller looked it up."""
    if modules is None:
        modules = get_role_modules(role)
    return {
        "projects": projects,
        "id": user.id,
        "email": user.email,
        "name": user.display_name,
        "picture": user.picture_url,
        "role": role.name,
        "admin_locked": is_allowlisted(user.email),
        "modules": modules,
        "last_login_at": user.last_login_at.isoformat() if user.last_login_at else None,
    }
