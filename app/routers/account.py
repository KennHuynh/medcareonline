from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import delete

from app.deps import DB, CurrentUser
from app.models import Appointment, Message
from app.security import MAX_PASSWORD_BYTES, MIN_PASSWORD_LEN, hash_password, verify_password
from app.templating import flash, render

router = APIRouter(prefix="/account")


def page(request, user, status_code=200, **errors):
    return render(request, "account.html", status_code=status_code, user=user,
                  errors=errors)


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
    if not verify_password(current_password, user.password_hash):
        error = "Your current password is incorrect."
    elif not (MIN_PASSWORD_LEN <= len(new_password)
              and len(new_password.encode()) <= MAX_PASSWORD_BYTES):
        error = f"New password must be {MIN_PASSWORD_LEN}–{MAX_PASSWORD_BYTES} characters."
    elif new_password != confirm_password:
        error = "The new passwords don't match."
    if error:
        return page(request, user, 400, password=error)

    user.password_hash = hash_password(new_password)
    db.commit()
    flash(request, "Password changed.")
    return RedirectResponse("/account", status_code=303)


@router.post("/delete")
def delete_account(request: Request, db: DB, user: CurrentUser, password: str = Form("")):
    if not verify_password(password, user.password_hash):
        return page(request, user, 400, delete="Enter your password to delete your account.")
    db.execute(delete(Message).where(Message.user_id == user.id))
    db.execute(delete(Appointment).where(Appointment.user_id == user.id))
    db.delete(user)
    db.commit()
    request.session.clear()
    flash(request, "Your account and all of its data were deleted.")
    return RedirectResponse("/", status_code=303)
