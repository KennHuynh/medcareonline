from conftest import PASSWORD, appointments_for, new_client, register, slot

from app.database import SessionLocal
from app.models import Message, User


def test_dashboard_shows_next_appointment_and_messages(client):
    register(client, name="Jamie Rivera")
    home = client.get("/").text
    assert "Hi, Jamie" in home and "Nothing scheduled" in home

    client.post("/appointments", data={"doctor_id": 3, "starts_at": slot(7), "reason": "Heart"})
    client.post("/messages/5", data={"body": "Do you see teenagers?"})
    home = client.get("/").text
    assert "Dr. Priya Nair" in home and "Heart" in home
    assert "Dr. Lena Park" in home


def test_guests_see_landing_page(client):
    assert "Create a free account" in client.get("/").text


def test_update_profile_name(client):
    register(client)
    r = client.post("/account/profile", data={"name": "  New Name  "})
    assert "Profile updated" in r.text and 'value="New Name"' in r.text
    assert client.post("/account/profile", data={"name": " "}).status_code == 400


def test_change_password(client):
    email, _ = register(client)
    wrong = client.post("/account/password", data={
        "current_password": "nope-nope", "new_password": "brand-new-pass",
        "confirm_password": "brand-new-pass"})
    assert wrong.status_code == 400 and "current password is incorrect" in wrong.text

    mismatch = client.post("/account/password", data={
        "current_password": PASSWORD, "new_password": "brand-new-pass",
        "confirm_password": "different-pass"})
    assert mismatch.status_code == 400

    ok = client.post("/account/password", data={
        "current_password": PASSWORD, "new_password": "brand-new-pass",
        "confirm_password": "brand-new-pass"})
    assert "Password changed" in ok.text

    client.post("/logout")
    assert client.post("/login", data={"email": email, "password": PASSWORD}).status_code == 400
    assert client.post(
        "/login", data={"email": email, "password": "brand-new-pass"}
    ).status_code == 200


def test_delete_account_removes_all_data(client):
    email, _ = register(client)
    client.post("/appointments", data={"doctor_id": 1, "starts_at": slot(7), "reason": "x"})
    client.post("/messages/1", data={"body": "hello"})
    assert appointments_for(email)

    assert client.post("/account/delete", data={"password": "wrong"}).status_code == 400
    r = client.post("/account/delete", data={"password": PASSWORD})
    assert "were deleted" in r.text
    with SessionLocal() as db:
        assert db.query(User).filter_by(email=email).first() is None
        assert db.query(Message).count() == 0
    assert client.get("/appointments", follow_redirects=False).status_code == 303

    # the freed slot is bookable again by someone else
    other = new_client()
    register(other)
    ok = other.post("/appointments", data={"doctor_id": 1, "starts_at": slot(7), "reason": "y"})
    assert "Appointment booked" in ok.text
