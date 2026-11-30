from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import delete, update

from app import google_auth
from app.deps import DB, CurrentUser
from app.models import Appointment, Event, Message
from app.security import MAX_PASSWORD_BYTES, MIN_PASSWORD_LEN, hash_password, verify_password
from app.templating import flash, render

router = APIRouter(prefix="/account")


def page(request, user, status_code=200, **errors):
    return render(request, "account.html", status_code=status_code, user=user,
                  errors=errors, google_enabled=google_auth.enabled(),
                  confirmed=google_auth.recently_reauthenticated(request))


GOOGLE_CONFIRM = "For your security, confirm with Google first (button below), then try again."


@router.get("")
def account(request: Request, user: CurrentUser):
    return page(request, user)


@router.post("/profile")
def update_profile(request: Request, db: DB, user: CurrentUser, name: str = Form("")):
    name = name.strip()
    if not name or len(name) > 120:
        return page(request, user, 400, profile="Enter your name (up to 120 characters).")
    user.name = name
    db.commit()
    flash(request, "Profile updated.")
    return RedirectResponse("/account", status_code=303)


@router.post("/password")
def change_password(
    request: Request,
    db: DB,
    user: CurrentUser,
    current_password: str = Form(""),
    new_password: str = Form(""),
    confirm_password: str = Form(""),
):
    error = None
    if user.password_hash and not verify_password(current_password, user.password_hash):
        error = "Your current password is incorrect."
    elif not user.password_hash and not google_auth.recently_reauthenticated(request):
        error = GOOGLE_CONFIRM  # Google-only account setting its first password
    elif not (MIN_PASSWORD_LEN <= len(new_password)
              and len(new_password.encode()) <= MAX_PASSWORD_BYTES):
        error = f"New password must be {MIN_PASSWORD_LEN}–{MAX_PASSWORD_BYTES} characters."
    elif new_password != confirm_password:
        error = "The new passwords don't match."
    if error:
        return page(request, user, 400, password=error)

    had_password = bool(user.password_hash)
    user.password_hash = hash_password(new_password)
    db.commit()
    flash(request, "Password changed." if had_password else
          "Password set. You can now sign in with Google or with your email and password.")
    return RedirectResponse("/account", status_code=303)


@router.post("/delete")
def delete_account(request: Request, db: DB, user: CurrentUser, password: str = Form("")):
    if user.password_hash:
        if not verify_password(password, user.password_hash):
            return page(request, user, 400, delete="Enter your password to delete your account.")
    elif not google_auth.recently_reauthenticated(request):
        return page(request, user, 400, delete=GOOGLE_CONFIRM)
    db.execute(update(Event).where(Event.user_id == user.id).values(user_id=None))
    db.execute(delete(Message).where(Message.user_id == user.id))
    db.execute(delete(Appointment).where(Appointment.user_id == user.id))
    db.delete(user)
    db.commit()
    request.session.clear()
    flash(request, "Your account and all of its data were deleted.")
    return RedirectResponse("/", status_code=303)
