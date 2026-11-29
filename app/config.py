import os
from datetime import datetime
from zoneinfo import ZoneInfo

DEV_SECRET = "dev-only-change-me"

SECRET_KEY = os.getenv("SECRET_KEY", DEV_SECRET)
COOKIE_SECURE = os.getenv("COOKIE_SECURE", "0") == "1"
CLINIC_TZ = ZoneInfo(os.getenv("CLINIC_TZ", "America/Los_Angeles"))


def check_production_settings(secret_key: str, cookie_secure: bool) -> None:
    """Refuse to run over HTTPS (i.e. in production) with a guessable session secret."""
    if cookie_secure and (secret_key in (DEV_SECRET, "change-me") or len(secret_key) < 16):
        raise RuntimeError(
            "SECRET_KEY must be set to a long random value when COOKIE_SECURE=1. Generate one "
            'with: python -c "import secrets; print(secrets.token_urlsafe(32))"'
        )


check_production_settings(SECRET_KEY, COOKIE_SECURE)


def _database_url() -> str:
    url = os.getenv("DATABASE_URL", "sqlite:///./dev.db")
    # Hosts like Neon give "postgres://" or "postgresql://". Pin the driver we install
    # (psycopg2): SQLAlchemy 2.1 would otherwise default to psycopg 3, which isn't installed.
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg2://" + url[len(prefix):]
    return url


DATABASE_URL = _database_url()


def clinic_now() -> datetime:
    """Current wall-clock time in the clinic's timezone, as a naive datetime."""
    return datetime.now(CLINIC_TZ).replace(tzinfo=None)
