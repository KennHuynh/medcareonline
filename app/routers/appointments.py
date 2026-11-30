from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select

from app import scheduling
from app.config import clinic_now
from app.deps import DB, CurrentUser
from app.models import Appointment, Doctor
from app.scheduling import find_conflict, parse_slot
from app.templating import flash, render

router = APIRouter(prefix="/appointments")

MAX_NOTES = 2000
MAX_REASON = 255


def get_owned(db, user, appointment_id: int) -> Appointment:
    appt = db.scalar(
        select(Appointment).where(Appointment.id == appointment_id, Appointment.user_id == user.id)
    )
    if appt is None:
        raise HTTPException(status_code=404)
    return appt


def clamp_week(week: int) -> int:
    return max(0, min(week, scheduling.MAX_WEEKS_AHEAD))


def is_upcoming(appt: Appointment) -> bool:
    return appt.status == "scheduled" and appt.starts_at >= clinic_now()


@router.get("")
def list_appointments(request: Request, db: DB, user: CurrentUser):
    appts = db.scalars(select(Appointment).where(Appointment.user_id == user.id)).all()
    upcoming = sorted((a for a in appts if is_upcoming(a)), key=lambda a: a.starts_at)
    past = sorted(
        (a for a in appts if not is_upcoming(a)), key=lambda a: a.starts_at, reverse=True
    )
    return render(request, "appointments.html", user=user, upcoming=upcoming, past=past)


def booking_page(request, db, user, *, doctor_id: int, week: int, starts_at: str = "",
                 reason: str = "", errors=(), status_code: int = 200):
    doctors = db.scalars(select(Doctor).order_by(Doctor.name)).all()
    doctor = db.get(Doctor, doctor_id) if doctor_id else None
    days = scheduling.week(db, doctor.id, user.id, week) if doctor else []
    return render(
        request, "new_appointment.html", status_code=status_code, user=user, doctors=doctors,
        doctor=doctor, doctor_id=doctor.id if doctor else 0, week=week, days=days,
        max_week=scheduling.MAX_WEEKS_AHEAD, starts_at=starts_at, reason=reason,
        errors=list(errors),
    )


def _int(raw: str, default: int = 0) -> int:
    """Query values from forms: the "Choose a doctor" option submits an empty string."""
    try:
        return int(raw)
    except ValueError:
        return default


@router.get("/new")
def new_form(
    request: Request, db: DB, user: CurrentUser, doctor_id: str = "", week: str = "",
    starts_at: str = "",
):
    doctor_id = _int(doctor_id)
    week = clamp_week(_int(week))
    if starts_at and not week:  # jump to the week of a preselected slot (from a doctor page)
        dt, error = parse_slot(starts_at)
        if dt and not error:
            week = clamp_week((dt.date() - scheduling.week_start(0)).days // 7)
    return booking_page(request, db, user, doctor_id=doctor_id, week=week, starts_at=starts_at)


@router.post("")
def create(
    request: Request,
    db: DB,
    user: CurrentUser,
    doctor_id: int = Form(0),
    starts_at: str = Form(""),
    reason: str = Form(""),
    week: int = Form(0),
):
    reason = reason.strip()
    errors = []
    doctor = db.get(Doctor, doctor_id)
    if doctor is None:
        errors.append("Choose a doctor.")
    if not starts_at:
        errors.append("Choose an open time.")
        dt = None
    else:
        dt, slot_error = parse_slot(starts_at)
        if slot_error:
            errors.append(slot_error)
    if not reason or len(reason) > MAX_REASON:
        errors.append(f"Enter a reason for the visit (up to {MAX_REASON} characters).")
    if not errors:
        conflict = find_conflict(db, doctor_id, user.id, dt)
        if conflict:
            errors.append(conflict)
            starts_at = ""  # the slot is gone; don't keep it selected

    if errors:
        return booking_page(request, db, user, doctor_id=doctor_id, week=clamp_week(week),
                            starts_at=starts_at, reason=reason, errors=errors, status_code=400)

    db.add(Appointment(user_id=user.id, doctor_id=doctor_id, starts_at=dt, reason=reason))
    db.commit()
    flash(request, f"Appointment booked with {doctor.name}.")
    return RedirectResponse("/appointments", status_code=303)


@router.get("/{appointment_id}/reschedule")
def reschedule_form(request: Request, db: DB, user: CurrentUser, appointment_id: int,
                    week: int = 0):
    appt = get_owned(db, user, appointment_id)
    if not is_upcoming(appt):
        flash(request, "Only upcoming appointments can be rescheduled.", "error")
        return RedirectResponse("/appointments", status_code=303)
    week = clamp_week(week)
    days = scheduling.week(db, appt.doctor_id, user.id, week, exclude_id=appt.id)
    return render(request, "reschedule.html", user=user, appt=appt, days=days, week=week,
                  max_week=scheduling.MAX_WEEKS_AHEAD)


@router.post("/{appointment_id}/reschedule")
def reschedule(
    request: Request, db: DB, user: CurrentUser, appointment_id: int, starts_at: str = Form("")
):
    appt = get_owned(db, user, appointment_id)
    if not is_upcoming(appt):
        flash(request, "Only upcoming appointments can be rescheduled.", "error")
        return RedirectResponse("/appointments", status_code=303)

    dt, error = parse_slot(starts_at)
    error = error or find_conflict(db, appt.doctor_id, user.id, dt, exclude_id=appt.id)
    if error:
        flash(request, error, "error")
        return RedirectResponse(f"/appointments/{appt.id}/reschedule", status_code=303)

    appt.starts_at = dt
    db.commit()
    flash(request, "Appointment rescheduled.")
    return RedirectResponse("/appointments", status_code=303)


@router.post("/{appointment_id}/cancel")
def cancel(request: Request, db: DB, user: CurrentUser, appointment_id: int):
    appt = get_owned(db, user, appointment_id)
    if is_upcoming(appt):
        appt.status = "cancelled"
        db.commit()
        flash(request, "Appointment cancelled.")
    elif appt.status == "scheduled":
        flash(request, "Past appointments can't be cancelled.", "error")
    return RedirectResponse("/appointments", status_code=303)


@router.post("/{appointment_id}/notes")
def save_notes(
    request: Request, db: DB, user: CurrentUser, appointment_id: int, notes: str = Form("")
):
    appt = get_owned(db, user, appointment_id)
    if len(notes) > MAX_NOTES:
        flash(request, f"Notes can be up to {MAX_NOTES} characters.", "error")
    else:
        appt.notes = notes.strip()
        db.commit()
        flash(request, "Notes saved.")
    return RedirectResponse(f"/appointments#appt-{appt.id}", status_code=303)
