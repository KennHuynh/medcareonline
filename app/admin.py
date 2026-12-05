"""Grant or revoke access to the admin analytics page.

    python -m app.admin grant you@example.com
    python -m app.admin revoke you@example.com
    python -m app.admin list

Admins are granted here, against the database, rather than by an email list in settings:
MedCare doesn't verify email addresses, so an email-based rule would make anyone who
registers that address an admin. Create and use the account first, then grant it.
Uses DATABASE_URL like the app does.
"""

import argparse

from sqlalchemy import select

from app.database import SessionLocal, engine
from app.migrate import run_migrations
from app.models import User


def set_admin(email: str, is_admin: bool) -> str:
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == email.strip().lower()))
        if user is None:
            return f"No account for {email}. Sign up in the app first, then run this again."
        user.is_admin = is_admin
        db.commit()
        return f"{user.email} {'is now an admin' if is_admin else 'is no longer an admin'}."


def list_admins() -> list[str]:
    with SessionLocal() as db:
        return list(db.scalars(select(User.email).where(User.is_admin).order_by(User.email)))


def main() -> None:
    parser = argparse.ArgumentParser(description="Manage admin access.")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("grant", "revoke"):
        sub.add_parser(name).add_argument("email")
    sub.add_parser("list")
    args = parser.parse_args()
    run_migrations(engine)
    if args.command == "list":
        print("\n".join(list_admins()) or "No admins yet.")
    else:
        print(set_admin(args.email, args.command == "grant"))


if __name__ == "__main__":
    main()
