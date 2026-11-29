"""Clinic hours and slot availability. All times are clinic-local naive datetimes."""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.config import clinic_now
from app.models import Appointment

SLOT_FORMAT = "%Y-%m-%dT%H:%M"
OPEN_HOUR, CLOSE_HOUR = 9, 17
SLOT_MINUTES = 30
SLOT_TIMES = [
    time(h, m) for h in range(OPEN_HOUR, CLOSE_HOUR) for m in range(0, 60, SLOT_MINUTES)
]
MAX_WEEKS_AHEAD = 12


def parse_slot(raw: str) -> tuple[datetime | None, str | None]:
    """Validate a requested appointment time (clinic-local)."""
    try:
        dt = datetime.strptime(raw, SLOT_FORMAT)
    except ValueError:
        return None, "Choose a valid date and time."
    if dt <= clinic_now():
        return None, "Pick a time in the future."
    if dt.weekday() >= 5:
        return None, "Appointments are available Monday through Friday."
    if dt.time() not in SLOT_TIMES:
        return None, "Appointments run 9:00 AM to 5:00 PM, on the hour or half hour."
    if dt.date() > clinic_now().date() + timedelta(weeks=MAX_WEEKS_AHEAD):
        return None, f"Appointments can be booked up to {MAX_WEEKS_AHEAD} weeks ahead."
    return dt, None


def week_start(offset: int) -> date:
    """Monday of the week `offset` weeks from now. Week 0 is this week, or next week once
    this week's clinic days are over (Friday after closing, or the weekend)."""
    now = clinic_now()
    today = now.date()
    monday = today - timedelta(days=today.weekday())
    if today.weekday() >= 5 or (today.weekday() == 4 and now.hour >= CLOSE_HOUR):
        monday += timedelta(weeks=1)
    return monday + timedelta(weeks=offset)


@dataclass
class Day:
    day: date
    slots: list[datetime]  # open slots only


def _booked(db: Session, doctor_id: int, user_id: int | None, start: datetime, end: datetime,
            exclude_id: int | None) -> set[datetime]:
    who = Appointment.doctor_id == doctor_id
    if user_id is not None:
        who = or_(who, Appointment.user_id == user_id)
    stmt = select(Appointment.starts_at).where(
        Appointment.status == "scheduled",
        Appointment.starts_at >= start,
        Appointment.starts_at < end,
        who,
    )
    if exclude_id is not None:
        stmt = stmt.where(Appointment.id != exclude_id)
    return set(db.scalars(stmt))


def open_days(db: Session, doctor_id: int, user_id: int | None, first: date, days: int,
              exclude_id: int | None = None) -> list[Day]:
    """Weekdays in [first, first+days) with the slots free for both doctor and patient."""
    start = datetime.combine(first, time.min)
    end = start + timedelta(days=days)
    taken = _booked(db, doctor_id, user_id, start, end, exclude_id)
    now = clinic_now()
    result = []
    for i in range(days):
        d = first + timedelta(days=i)
        if d.weekday() >= 5 or d < now.date():
            continue
        slots = [dt for t in SLOT_TIMES if (dt := datetime.combine(d, t)) > now
                 and dt not in taken]
        result.append(Day(d, slots))
    return result


def week(db: Session, doctor_id: int, user_id: int | None, offset: int,
         exclude_id: int | None = None) -> list[Day]:
    return open_days(db, doctor_id, user_id, week_start(offset), 7, exclude_id)


def next_open(db: Session, doctor_id: int, user_id: int | None, limit: int = 6) -> list[datetime]:
    """The earliest opening on each of the next `limit` days that have one (up to 4 weeks)."""
    found: list[datetime] = []
    for offset in range(4):
        for day in week(db, doctor_id, user_id, offset):
            if day.slots:
                found.append(day.slots[0])
                if len(found) >= limit:
                    return found
    return found


def find_conflict(db: Session, doctor_id: int, user_id: int, dt: datetime,
                  exclude_id: int | None = None) -> str | None:
    stmt = select(Appointment).where(
        Appointment.status == "scheduled",
        Appointment.starts_at == dt,
        or_(Appointment.doctor_id == doctor_id, Appointment.user_id == user_id),
    )
    if exclude_id is not None:
        stmt = stmt.where(Appointment.id != exclude_id)
    clash = db.scalars(stmt).first()
    if clash is None:
        return None
    if clash.doctor_id == doctor_id:
        return "That time is already booked with this doctor. Please pick another."
    return "You already have another appointment at that time."
