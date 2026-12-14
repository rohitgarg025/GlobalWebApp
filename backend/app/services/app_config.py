"""Environment helpers shared by auth, CORS and startup validation."""

import os

_DEV_ENVS = {"development", "dev", "local", "test"}
_PROD_ENVS = {"production", "prod", "staging", "stage"}

_LOCAL_ORIGINS = [
    "http://localhost:8080",
    "http://127.0.0.1:8080",
    "http://localhost:7357",
    "http://127.0.0.1:7357",
]


def env(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def app_env() -> str:
    return (env("APP_ENV") or env("ENVIRONMENT")).lower()


def is_production() -> bool:
    """Production-like when APP_ENV/ENVIRONMENT says so or on Fly.

    Fly always sets FLY_APP_NAME, so a Fly app is production-like even when
    APP_ENV is unset or mistakenly set to development. AWS deployments set
    APP_ENV=production in run.sh.
    """
    if app_env() in _PROD_ENVS or env("FLY_APP_NAME"):
        return True
    return False


def is_development() -> bool:
    """Explicit development mode only; never true for production-like deploys."""
    explicit_dev = app_env() in _DEV_ENVS or env("AUTH_ALLOW_INSECURE_DEV") == "1"
    return explicit_dev and not is_production()


def csv_env(name: str) -> list[str]:
    return [part.strip() for part in env(name).split(",") if part.strip()]


def resolve_allowed_origins() -> list[str]:
    raw = env("ALLOWED_ORIGINS")
    if raw:
        origins = [origin for origin in (part.strip() for part in raw.split(",")) if origin]
        if "*" in origins:
            if is_production():
                raise RuntimeError(
                    "Wildcard ALLOWED_ORIGINS is not allowed when APP_ENV is "
                    "production/staging or on Fly."
                )
            return ["*"]
        return origins
    if is_production():
        raise RuntimeError(
            "ALLOWED_ORIGINS is required when APP_ENV is production/staging "
            "or on Fly."
        )
    return list(_LOCAL_ORIGINS)


def validate_production_config() -> None:
    if is_production() and not env("AUTH_SECRET_KEY"):
        raise RuntimeError(
            "AUTH_SECRET_KEY is required when APP_ENV is production/staging "
            "or on Fly."
        )
