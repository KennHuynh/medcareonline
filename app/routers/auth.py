import re

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.config import clinic_now
from app.deps import DB
from app.models import Appointment, Message, User
from app.security import (
    MAX_PASSWORD_BYTES,
    MIN_PASSWORD_LEN,
    hash_password,
    login_throttle,
    verify_or_dummy,
)
from app.templating import flash, render
from app.tracking import record_login

router = APIRouter()

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _safe_next(path: str | None) -> str:
    if path and path.startswith("/") and not path.startswith("//"):
        return path
    return "/"


@router.get("/")
def index(request: Request, db: DB):
    user_id = request.session.get("user_id")
    user = db.get(User, user_id) if user_id else None
    if user is None:
        return render(request, "index.html", user=None)
    return render(request, "dashboard.html", user=user, **dashboard_data(db, user))


def dashboard_data(db, user: User) -> dict:
    now = clinic_now()
    appts = db.scalars(
        select(Appointment).where(Appointment.user_id == user.id).order_by(Appointment.starts_at)
    ).all()
    upcoming = [a for a in appts if a.status == "scheduled" and a.starts_at >= now]
    completed = [a for a in appts if a.status == "scheduled" and a.starts_at < now]
    msgs = db.scalars(
        select(Message)
        .where(Message.user_id == user.id)
        .order_by(Message.created_at.desc(), Message.id.desc())
    ).all()
    latest: dict[int, Message] = {}
    for m in msgs:
        latest.setdefault(m.doctor_id, m)
    return {
        "next_appt": upcoming[0] if upcoming else None,
        "upcoming_count": len(upcoming),
        "visits_this_year": sum(a.starts_at.year == now.year for a in completed),
        "doctor_count": len({a.doctor_id for a in appts if a.status == "scheduled"}),
        "needs_notes": [a for a in reversed(completed) if not a.notes][:3],
        "conversations": list(latest.values())[:3],
    }


@router.get("/register")
def register_form(request: Request):
    return render(request, "register.html", errors=[], name="", email="")


@router.post("/register")
def register(
    request: Request,
    db: DB,
    name: str = Form(""),
    email: str = Form(""),
    password: str = Form(""),
):
    name, email = name.strip(), email.strip().lower()
    errors = []
    if not name or len(name) > 120:
        errors.append("Enter your name (up to 120 characters).")
    if not EMAIL_RE.match(email) or len(email) > 255:
        errors.append("Enter a valid email address.")
    if not (MIN_PASSWORD_LEN <= len(password) and len(password.encode()) <= MAX_PASSWORD_BYTES):
        errors.append(f"Password must be {MIN_PASSWORD_LEN}–{MAX_PASSWORD_BYTES} characters.")
    if not errors and db.scalar(select(User).where(User.email == email)):
        errors.append("An account with that email already exists.")
    if errors:
        return render(request, "register.html", status_code=400, errors=errors, name=name,
                      email=email)

    user = User(name=name, email=email, password_hash=hash_password(password))
    db.add(user)
    try:
        db.commit()
    except IntegrityError:  # two sign-ups with the same email at once
        db.rollback()
        return render(request, "register.html", status_code=400, name=name, email=email,
                      errors=["An account with that email already exists."])

    request.session.clear()
    request.session["user_id"] = user.id
    record_login(request, user.id, "password")
    flash(request, f"Welcome, {user.name}! Find a doctor or book your first appointment.")
    return RedirectResponse("/", status_code=303)


@router.get("/login")
def login_form(request: Request):
    return render(request, "login.html", error=None, email="")


@router.post("/login")
def login(request: Request, db: DB, email: str = Form(""), password: str = Form("")):
    email = email.strip().lower()
    if login_throttle.blocked(email):
        return render(request, "login.html", status_code=429, email=email,
                      error="Too many failed attempts. Wait 15 minutes and try again.")
    user = db.scalar(select(User).where(User.email == email))
    if not verify_or_dummy(password, user.password_hash if user else None):
        login_throttle.hit(email)
        return render(request, "login.html", status_code=400, email=email,
                      error="Invalid email or password.")
    login_throttle.reset(email)

    next_url = _safe_next(request.session.get("next"))
    request.session.clear()
    request.session["user_id"] = user.id
    record_login(request, user.id, "password")
    return RedirectResponse(next_url, status_code=303)


@router.post("/logout")
def logout(request: Request, db: DB):
    user_id = request.session.get("user_id")
    user = db.get(User, user_id) if user_id else None
    request.session.clear()
    if user is not None and user.google_sub:
        flash(request, "You're signed out of MedCare. On a shared computer, also sign out of "
              "Google, since this browser is still signed in there.")
    return RedirectResponse("/", status_code=303)
