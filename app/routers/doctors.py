import math

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import or_, select

from app import gemini, geo, npi, scheduling
from app.deps import DB
from app.models import Doctor
from app.security import gemini_limiter
from app.templating import render

router = APIRouter()


@router.get("/doctors")
def doctors(request: Request, db: DB, q: str = "", specialty: str = ""):
    stmt = select(Doctor).order_by(Doctor.name)
    q = q.strip()[:100]
    if q:
        escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        like = f"%{escaped}%"
        stmt = stmt.where(
            or_(
                Doctor.name.ilike(like, escape="\\"),
                Doctor.specialty.ilike(like, escape="\\"),
                Doctor.location.ilike(like, escape="\\"),
                Doctor.bio.ilike(like, escape="\\"),
            )
        )
    if specialty:
        stmt = stmt.where(Doctor.specialty == specialty)

    specialties = db.scalars(select(Doctor.specialty).distinct().order_by(Doctor.specialty)).all()
    return render(
        request,
        "doctors.html",
        doctors=db.scalars(stmt).all(),
        specialties=specialties,
        q=q,
        specialty=specialty,
    )


RADII = (5, 10, 25, 50)


def _coord(raw: str) -> float | None:
    """Parse a coordinate from the form; the hidden fields are empty unless geolocation ran."""
    try:
        value = float(raw)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


@router.get("/doctors/nearby")
def nearby(
    request: Request,
    specialty: str = "",
    location: str = "",
    lat: str = "",
    lon: str = "",
    radius: str = "10",
    describe: str = "",
):
    user_id = request.session.get("user_id")
    lat_f, lon_f = _coord(lat), _coord(lon)
    radius = int(radius) if radius.isdigit() and int(radius) in RADII else 10
    location, describe = location.strip()[:60], describe.strip()[:gemini.MAX_INPUT]
    specialty = specialty if specialty in npi.SPECIALTIES else ""
    ai_available = gemini.enabled() and user_id is not None
    errors: list[str] = []
    intent = None

    if describe and ai_available:
        key = f"user:{user_id}"
        if gemini_limiter.blocked(key):
            errors.append("You've used the assistant a lot this hour. Pick a specialty below.")
        else:
            gemini_limiter.hit(key)
            try:
                intent = gemini.interpret(describe)
            except gemini.GeminiError:
                errors.append("The assistant isn't available right now. Pick a specialty below.")
        if intent:
            specialty = specialty or (intent.specialty or "")
            if not location and lat_f is None and intent.location:
                location = intent.location

    place = None
    if lat_f is not None and lon_f is not None:
        place = geo.nearest_zip(lat_f, lon_f)
        if place is None:
            errors.append("Your location doesn't look like it's in the US. Enter a ZIP code.")
        else:
            place = geo.Place(place.zip, lat_f, lon_f, f"your location (near {place.zip})")
            location = place.zip
    elif location:
        place = geo.resolve(location)
        if place is None:
            errors.append("We couldn't find that location. Enter a 5-digit ZIP or City, ST.")

    results, searched = [], False
    if place and specialty:
        try:
            results = npi.search(specialty, place, radius)
            searched = True
        except npi.RegistryError:
            errors.append("The national doctor registry isn't responding. Try again shortly.")
    elif (place or location) and not specialty and not errors and not (intent and intent.urgent):
        errors.append("Choose a specialty to search for.")

    return render(
        request, "nearby.html",
        specialties=npi.SPECIALTIES, specialty=specialty, location=location, radius=radius,
        radii=RADII, describe=describe, ai_available=ai_available, ai_configured=gemini.enabled(),
        intent=intent, place=place, results=results, searched=searched, errors=errors,
        max_results=npi.MAX_RESULTS,
    )


@router.get("/doctors/{doctor_id}")
def doctor_profile(request: Request, db: DB, doctor_id: int):
    doctor = db.get(Doctor, doctor_id)
    if doctor is None:
        raise HTTPException(status_code=404)
    user_id = request.session.get("user_id")
    return render(
        request,
        "doctor.html",
        doctor=doctor,
        next_slots=scheduling.next_open(db, doctor.id, user_id),
    )
