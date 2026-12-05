from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, ForeignKey, String, Text, false
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(120))
    password_hash: Mapped[str | None] = mapped_column(String(255))  # None: Google sign-in only
    # Google's permanent account ID ("sub"). Accounts are matched on this, never on email.
    google_sub: Mapped[str | None] = mapped_column(String(255), unique=True, index=True)
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Doctor(Base):
    __tablename__ = "doctors"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    specialty: Mapped[str] = mapped_column(String(80), index=True)
    location: Mapped[str] = mapped_column(String(120))
    bio: Mapped[str] = mapped_column(Text, default="")


class Appointment(Base):
    __tablename__ = "appointments"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    doctor_id: Mapped[int] = mapped_column(ForeignKey("doctors.id"), index=True)
    starts_at: Mapped[datetime] = mapped_column(DateTime, index=True)  # clinic-local time
    reason: Mapped[str] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(20), default="scheduled")  # scheduled | cancelled
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    doctor: Mapped[Doctor] = relationship(lazy="joined")


class Message(Base):
    __tablename__ = "messages"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    doctor_id: Mapped[int] = mapped_column(ForeignKey("doctors.id"), index=True)
    sender: Mapped[str] = mapped_column(String(10))  # patient | system
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)  # UTC
    read_at: Mapped[datetime | None] = mapped_column(DateTime)  # replies only; None = unread

    doctor: Mapped[Doctor] = relationship(lazy="joined")


class Event(Base):
    """Privacy-conscious usage analytics: one row per page view or login.

    No IP addresses, browser strings, query strings, or page contents are stored. `path` is
    the route template (/doctors/{doctor_id}, never /doctors/3?q=...), and `visitor` is a
    hash that changes every day, so anonymous visitors can be counted per day but not
    followed across days. See app/tracking.py.
    """

    __tablename__ = "events"

    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)  # UTC
    kind: Mapped[str] = mapped_column(String(20), index=True)  # page_view | login
    path: Mapped[str | None] = mapped_column(String(120))
    visitor: Mapped[str | None] = mapped_column(String(32))
    user_id: Mapped[int | None] = mapped_column(index=True)  # no FK: kept, anonymized, on delete
    detail: Mapped[str | None] = mapped_column(String(20))  # login method: password | google
