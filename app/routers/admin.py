from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request

from app.analytics import RANGES, build_report
from app.deps import DB, current_user
from app.models import User
from app.templating import render

router = APIRouter(prefix="/admin")


def admin_user(user: Annotated[User, Depends(current_user)]) -> User:
    if not user.is_admin:
        raise HTTPException(status_code=404)  # don't reveal that the page exists
    return user


AdminUser = Annotated[User, Depends(admin_user)]


@router.get("")
def dashboard(request: Request, db: DB, user: AdminUser, days: str = "30"):
    days_n = int(days) if days.isdigit() else 30  # build_report snaps it to 7 / 30 / 90
    return render(request, "admin.html", user=user, report=build_report(db, days_n),
                  ranges=RANGES)
