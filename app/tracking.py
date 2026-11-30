"""Record page views and logins for the admin analytics page, privately.

- Only successful HTML page loads (GET, 200) by browsers are counted: no static files, health
  checks, admin pages, or obvious bots.
- The path is the route template (/doctors/{doctor_id}), never the real URL: query strings
  can hold search terms and symptom descriptions.
- Anonymous visitors are counted with a hash of (day, IP, browser) keyed by SECRET_KEY. The
  day is part of the hash, so the same visitor gets a different code every day and can't be
  followed across days. No IP address or browser string is stored, and no cookie is set.
- Signed-in activity is attributed to the user ID (to count active users exactly). Deleting
  an account removes that link (see app/routers/account.py).
- Events older than RETENTION_DAYS are deleted at startup.
"""

import hashlib
import hmac
import logging
from datetime import timedelta

from fastapi import Request
from sqlalchemy import delete
from starlette.concurrency import run_in_threadpool

from app.config import SECRET_KEY, clinic_now
from app.database import SessionLocal
from app.models import Event, utcnow

RETENTION_DAYS = 400
SKIP_PREFIXES = ("/static", "/admin", "/health", "/auth/google/callback")
BOT_MARKERS = ("bot", "crawl", "spider", "slurp", "preview", "headless", "monitor", "uptime")
log = logging.getLogger(__name__)


def client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:  # Render's proxy puts the original client first
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else ""


def visitor_code(request: Request) -> str:
    day = clinic_now().date().isoformat()
    raw = f"{day}|{client_ip(request)}|{request.headers.get('user-agent', '')}"
    return hmac.new(SECRET_KEY.encode(), raw.encode(), hashlib.sha256).hexdigest()[:32]


def is_bot(request: Request) -> bool:
    ua = request.headers.get("user-agent", "").lower()
    return not ua or any(marker in ua for marker in BOT_MARKERS)


def _save(event: Event) -> None:
    try:
        with SessionLocal() as db:
            db.add(event)
            db.commit()
    except Exception:  # analytics must never break a page
        log.exception("could not record analytics event")


async def record_page_view(request: Request, response) -> None:
    route = request.scope.get("route")
    path = getattr(route, "path", None)
    if (
        request.method != "GET"
        or response.status_code != 200
        or not path
        or path.startswith(SKIP_PREFIXES)
        or not response.headers.get("content-type", "").startswith("text/html")
        or is_bot(request)
    ):
        return
    session = request.scope.get("session") or {}
    await run_in_threadpool(_save, Event(
        kind="page_view", path=path[:120], visitor=visitor_code(request),
        user_id=session.get("user_id"), created_at=utcnow(),
    ))


def record_login(request: Request, user_id: int, method: str) -> None:
    """Call from a sync route after a successful sign-in (method: password | google)."""
    _save(Event(kind="login", user_id=user_id, detail=method, visitor=visitor_code(request),
                created_at=utcnow()))


def purge_old_events() -> None:
    with SessionLocal() as db:
        db.execute(delete(Event).where(Event.created_at < utcnow() - timedelta(RETENTION_DAYS)))
        db.commit()
