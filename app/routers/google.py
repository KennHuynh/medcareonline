from authlib.integrations.base_client.errors import OAuthError
from authlib.jose.errors import JoseError
from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from app import google_auth
from app.database import SessionLocal
from app.deps import DB, CurrentUser
from app.models import User
from app.routers.auth import _safe_next
from app.security import verify_password
from app.templating import flash
from app.tracking import record_login

router = APIRouter()

PURPOSES = {"login", "link", "reauth"}


def _require_enabled() -> None:
    if not google_auth.enabled():
        raise HTTPException(status_code=404)


async def _start(request: Request, purpose: str, user_id: int | None = None):
    request.session["google_purpose"] = purpose
    if user_id is None:
        request.session.pop("google_user", None)
    else:
        request.session["google_user"] = user_id
    return await google_auth.client().authorize_redirect(
        request, google_auth.redirect_uri(request)
    )


@router.get("/auth/google")
async def google_login(request: Request):
    _require_enabled()
    if request.session.get("user_id"):
        return RedirectResponse("/", status_code=303)
    return await _start(request, "login")


@router.post("/account/google/link")
async def google_link(request: Request, user: CurrentUser, password: str = Form("")):
    _require_enabled()
    if user.google_sub:
        return RedirectResponse("/account", status_code=303)
    if not user.password_hash or not verify_password(password, user.password_hash):
        flash(request, "Enter your password to connect Google.", "error")
        return RedirectResponse("/account", status_code=303)
    return await _start(request, "link", user.id)


@router.post("/account/google/reauth")
async def google_reauth(request: Request, user: CurrentUser):
    _require_enabled()
    if not user.google_sub:
        return RedirectResponse("/account", status_code=303)
    return await _start(request, "reauth", user.id)


@router.post("/account/google/unlink")
def google_unlink(request: Request, db: DB, user: CurrentUser, password: str = Form("")):
    if not user.google_sub:
        return RedirectResponse("/account", status_code=303)
    if not user.password_hash:
        flash(request, "Set a password first, so you can still sign in without Google.",
              "error")
    elif not verify_password(password, user.password_hash):
        flash(request, "Enter your password to disconnect Google.", "error")
    else:
        user.google_sub = None
        db.commit()
        flash(request, "Google disconnected. Sign in with your email and password from now on.")
    return RedirectResponse("/account", status_code=303)


@router.get("/auth/google/callback")
async def google_callback(request: Request):
    _require_enabled()
    purpose = request.session.pop("google_purpose", "login")
    target_user = request.session.pop("google_user", None)
    purpose = purpose if purpose in PURPOSES else "login"
    back = "/login" if purpose == "login" else "/account"

    try:
        token = await google_auth.client().authorize_access_token(request)
    except (OAuthError, JoseError):
        # OAuthError: cancelled at Google, or a missing/forged/replayed state. JoseError: the
        # ID token failed verification (signature, issuer, audience, expiry, nonce).
        # All look the same to the user.
        flash(request, "Google sign-in didn't complete. Please try again.", "error")
        return RedirectResponse(back, status_code=303)

    info = token.get("userinfo") or {}
    sub, email = str(info.get("sub") or ""), str(info.get("email") or "").strip().lower()
    if not sub or not email or info.get("email_verified") is not True:
        flash(request, "Your Google account needs a verified email address.", "error")
        return RedirectResponse(back, status_code=303)

    return await run_in_threadpool(_finish, request, purpose, target_user, sub, email, info)


def _finish(request: Request, purpose: str, target_user: int | None, sub: str, email: str,
            info: dict):
    with SessionLocal() as db:
        if purpose == "link":
            return _link(request, db, target_user, sub)
        if purpose == "reauth":
            return _reauth(request, db, target_user, sub)
        return _login(request, db, sub, email, info)


def _signed_in_as(request: Request, user_id: int | None) -> bool:
    return user_id is not None and request.session.get("user_id") == user_id


def _link(request, db, target_user, sub):
    if not _signed_in_as(request, target_user):
        return RedirectResponse("/login", status_code=303)
    owner = db.scalar(select(User).where(User.google_sub == sub))
    if owner is not None and owner.id != target_user:
        flash(request, "That Google account is already connected to another MedCare account.",
              "error")
        return RedirectResponse("/account", status_code=303)
    user = db.get(User, target_user)
    user.google_sub = sub
    db.commit()
    google_auth.mark_reauthenticated(request)
    flash(request, "Google connected. You can now sign in with Google.")
    return RedirectResponse("/account", status_code=303)


def _reauth(request, db, target_user, sub):
    if not _signed_in_as(request, target_user):
        return RedirectResponse("/login", status_code=303)
    user = db.get(User, target_user)
    if user is None or user.google_sub != sub:
        flash(request, "That's a different Google account from the one connected here.",
              "error")
        return RedirectResponse("/account", status_code=303)
    google_auth.mark_reauthenticated(request)
    flash(request, "Confirmed. For the next 5 minutes you can change these settings.")
    return RedirectResponse("/account", status_code=303)


def _login(request, db, sub, email, info):
    user = db.scalar(select(User).where(User.google_sub == sub))
    welcome = None
    if user is None:
        if db.scalar(select(User.id).where(User.email == email)) is not None:
            # Never attach Google to an existing account by email; see app/google_auth.py.
            flash(request, f"An account for {email} already exists. Log in with your password, "
                  "then connect Google from your Account page.", "error")
            return RedirectResponse("/login", status_code=303)
        name = str(info.get("name") or info.get("given_name") or email.split("@")[0])
        user = User(name=name.strip()[:120] or "MedCare patient", email=email[:255],
                    password_hash=None, google_sub=sub)
        db.add(user)
        db.commit()
        welcome = f"Welcome, {user.name}! Find a doctor or book your first appointment."

    next_url = _safe_next(request.session.get("next"))
    request.session.clear()
    request.session["user_id"] = user.id
    google_auth.mark_reauthenticated(request)
    record_login(request, user.id, "google")
    if welcome:
        flash(request, welcome)
    return RedirectResponse(next_url, status_code=303)
