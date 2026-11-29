from datetime import datetime, timedelta

from conftest import appointments_for, new_client, register, slot

from app.config import clinic_now
from app.database import SessionLocal
from app.models import Appointment
from app.scheduling import week_start


def book(c, doctor_id, starts_at, reason="Checkup"):
    return c.post(
        "/appointments", data={"doctor_id": doctor_id, "starts_at": starts_at, "reason": reason}
    )


def week_of(starts_at: str) -> int:
    day = datetime.strptime(starts_at, "%Y-%m-%dT%H:%M").date()
    return (day - week_start(0)).days // 7


def picker(c, doctor_id, when):
    return c.get(f"/appointments/new?doctor_id={doctor_id}&week={week_of(when)}").text


def test_booking_page_lists_open_slots(client):
    register(client)
    assert "Pick a doctor" in client.get("/appointments/new").text
    when = slot(7)
    page = picker(client, 1, when)
    assert f'value="{when}"' in page
    assert "Dr. Maya Okafor" in page


def test_booked_slots_are_hidden_for_doctor_and_patient(client):
    register(client)
    when = slot(7)
    book(client, 1, when)
    assert f'value="{when}"' not in picker(client, 1, when)  # doctor is busy
    assert f'value="{when}"' not in picker(client, 2, when)  # I'm busy

    other = new_client()
    register(other)
    assert f'value="{when}"' not in picker(other, 1, when)  # still the doctor's slot
    assert f'value="{when}"' in picker(other, 2, when)  # free for someone else elsewhere


def test_missing_slot_shows_error_and_keeps_doctor(client):
    register(client)
    r = client.post("/appointments", data={"doctor_id": 3, "reason": "Follow-up"})
    assert r.status_code == 400
    assert "Choose an open time" in r.text
    assert "Dr. Priya Nair" in r.text and 'value="Follow-up"' in r.text


def test_booking_too_far_ahead_is_rejected(client):
    register(client)
    r = book(client, 1, slot(7 * 20))
    assert r.status_code == 400 and "weeks ahead" in r.text


def test_doctor_profile_shows_next_openings(client):
    page = client.get("/doctors/3")
    assert page.status_code == 200
    assert "Dr. Priya Nair" in page.text and "Next available" in page.text
    assert "/appointments/new?doctor_id=3&amp;starts_at=" in page.text
    assert client.get("/doctors/9999").status_code == 404


def test_preselected_slot_from_profile(client):
    register(client)
    when = slot(15)
    page = client.get(f"/appointments/new?doctor_id=1&starts_at={when}").text
    assert f'value="{when}" required checked' in page


def test_reschedule_page_and_conflicts(client):
    email, _ = register(client)
    first, second = slot(7), slot(7, 11)
    book(client, 1, first)
    book(client, 2, second)
    appt = next(a for a in appointments_for(email) if a.doctor_id == 1)

    page = client.get(f"/appointments/{appt.id}/reschedule?week={week_of(first)}").text
    assert f'value="{first}"' in page  # its own current slot is offered
    assert f'value="{second}"' not in page  # I'm busy with doctor 2 then

    r = client.post(f"/appointments/{appt.id}/reschedule", data={"starts_at": second})
    assert "already have another appointment" in r.text
    assert "<h1>Reschedule</h1>" in r.text  # sent back to the picker


def test_past_appointments_cannot_be_changed(client):
    email, _ = register(client)
    book(client, 1, slot(7))
    appt = appointments_for(email)[0]
    with SessionLocal() as db:  # pretend the visit already happened
        db.get(Appointment, appt.id).starts_at = clinic_now() - timedelta(days=3)
        db.commit()

    assert "Completed" in client.get("/appointments").text
    r = client.post(f"/appointments/{appt.id}/cancel")
    assert "Past appointments can&#39;t be cancelled" in r.text
    assert appointments_for(email)[0].status == "scheduled"
    r = client.get(f"/appointments/{appt.id}/reschedule")
    assert "Only upcoming appointments" in r.text


def test_week_zero_skips_a_finished_week(client, monkeypatch):
    from app import scheduling

    sunday = datetime(2030, 1, 6, 10, 0)  # a Sunday
    monkeypatch.setattr(scheduling, "clinic_now", lambda: sunday)
    assert scheduling.week_start(0).isoformat() == "2030-01-07"
    friday_evening = datetime(2030, 1, 4, 18, 0)
    monkeypatch.setattr(scheduling, "clinic_now", lambda: friday_evening)
    assert scheduling.week_start(0).isoformat() == "2030-01-07"
    wednesday = datetime(2030, 1, 2, 9, 0)
    monkeypatch.setattr(scheduling, "clinic_now", lambda: wednesday)
    assert scheduling.week_start(0).isoformat() == "2029-12-31"


def test_next_available_spreads_across_days(client):
    page = client.get("/doctors/1").text
    days = {line.split("·")[0] for line in page.split('class="slot"')[1:]}
    assert len(days) == 6
