from collections import Counter

from conftest import PASSWORD, appointments_for, register, slot
from sqlalchemy import select

from app.database import SessionLocal
from app.demo_data import DEMO_DOMAIN, DEMO_PASSWORD, add_demo_data, demo_users, remove_demo_data
from app.models import Appointment, Message, User


def test_adds_realistic_demo_data_without_double_booking(client):
    with SessionLocal() as db:
        counts = add_demo_data(db, users=200)
        assert counts["users"] == 200
        assert counts["appointments"] > 200 and counts["messages"] > 0

        users = demo_users(db)
        assert len(users) == 200 and all(u.email.endswith("@" + DEMO_DOMAIN) for u in users)
        appts = db.scalars(select(Appointment)).all()
        live = [(a.doctor_id, a.starts_at) for a in appts if a.status == "scheduled"]
        assert len(live) == len(set(live)), "a doctor is double-booked"
        per_user = Counter((a.user_id, a.starts_at) for a in appts)
        assert max(per_user.values()) == 1, "a patient is double-booked"
        assert all(a.starts_at.weekday() < 5 for a in appts)
        # unread replies exist, so the badges have something to show
        assert db.scalar(select(Message).where(Message.read_at.is_(None),
                                               Message.sender == "system"))


def test_demo_accounts_can_log_in(client):
    with SessionLocal() as db:
        add_demo_data(db, users=5)
        email = demo_users(db)[0].email
    r = client.post("/login", data={"email": email, "password": DEMO_PASSWORD})
    assert r.status_code == 200 and "Hi, " in r.text


def test_running_twice_does_not_duplicate(client):
    with SessionLocal() as db:
        add_demo_data(db, users=20)
        again = add_demo_data(db, users=20)
        assert again["users"] == 0 and len(demo_users(db)) == 20
        more = add_demo_data(db, users=30)  # same seed: the first 20 are skipped
        assert more["users"] == 10 and len(demo_users(db)) == 30


def test_remove_deletes_only_demo_data(client):
    email, _ = register(client)  # a real account with its own booking
    client.post("/appointments", data={"doctor_id": 1, "starts_at": slot(7), "reason": "Real"})
    with SessionLocal() as db:
        add_demo_data(db, users=25)
        assert remove_demo_data(db) == 25
        assert demo_users(db) == []
        assert db.scalars(select(User)).all()[0].email == email
    assert [a.reason for a in appointments_for(email)] == ["Real"]
    client.post("/logout")
    assert client.post("/login", data={"email": email, "password": PASSWORD}).status_code == 200
