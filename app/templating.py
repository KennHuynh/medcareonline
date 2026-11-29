import hashlib
from datetime import date, datetime, timezone
from functools import cache
from pathlib import Path

from fastapi import Request
from fastapi.templating import Jinja2Templates
from markupsafe import Markup
from sqlalchemy import func, select

from app.config import CLINIC_TZ
from app.database import SessionLocal
from app.models import Message, User
from app.scheduling import SLOT_FORMAT
from app.security import CSRF_FIELD, csrf_token

templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
STATIC_DIR = Path(__file__).parent / "static"


@cache
def static_url(name: str) -> str:
    """URL for a static file with a content hash, so browsers refetch it only when it changes."""
    digest = hashlib.sha256((STATIC_DIR / name).read_bytes()).hexdigest()[:10]
    return f"/static/{name}?v={digest}"


templates.env.globals["static_url"] = static_url
templates.env.globals["google_enabled"] = lambda: _google_enabled()


def _google_enabled() -> bool:
    from app import google_auth

    return google_auth.enabled()


def clock(dt: datetime) -> str:
    hour12 = dt.hour % 12 or 12
    suffix = "AM" if dt.hour < 12 else "PM"
    return f"{hour12}:{dt:%M} {suffix}"


def pretty_dt(dt: datetime) -> str:
    return f"{dt:%a, %b} {dt.day} · {clock(dt)}"


def day_label(d: date) -> str:
    return f"{d:%a, %b} {d.day}"


def msg_time(dt: datetime) -> str:
    local = dt.replace(tzinfo=timezone.utc).astimezone(CLINIC_TZ).replace(tzinfo=None)
    return pretty_dt(local)


templates.env.filters["pretty_dt"] = pretty_dt
templates.env.filters["clock"] = clock
templates.env.filters["day_label"] = day_label
templates.env.filters["slot_value"] = lambda dt: dt.strftime(SLOT_FORMAT)
templates.env.filters["msg_time"] = msg_time


def flash(request: Request, text: str, kind: str = "ok") -> None:
    request.session["flash"] = {"text": text, "kind": kind}


def _session_user(request: Request) -> User | None:
    cached = getattr(request.state, "user", None)
    if cached is not None:
        return cached
    user_id = request.session.get("user_id")
    if not user_id:
        return None
    with SessionLocal() as db:
        return db.get(User, user_id)


def _unread_total(user: User | None) -> int:
    if user is None:
        return 0
    with SessionLocal() as db:
        return db.scalar(
            select(func.count()).select_from(Message).where(
                Message.user_id == user.id, Message.sender != "patient",
                Message.read_at.is_(None),
            )
        ) or 0


def render(request: Request, template: str, status_code: int = 200, **context):
    context.setdefault("user", _session_user(request))
    context.setdefault("unread_total", _unread_total(context["user"]))
    context["flash"] = request.session.pop("flash", None)
    token = csrf_token(request)
    context["csrf_token"] = token
    context["csrf"] = Markup(f'<input type="hidden" name="{CSRF_FIELD}" value="{token}">')
    return templates.TemplateResponse(request, template, context, status_code=status_code)
