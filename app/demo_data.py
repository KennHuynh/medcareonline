"""Fill the database with fictional demo patients, appointments, notes, and messages.

    python -m app.demo_data                 # add 200 demo patients
    python -m app.demo_data --users 50      # a different number
    python -m app.demo_data --remove        # delete every demo patient and their data

Every demo account uses an address at medcare-demo.example (a reserved domain that can
never receive mail), which is how --remove finds them. All demo accounts share one
password, printed when the script finishes. Uses DATABASE_URL like the app does.
"""

import argparse
import random
from datetime import date, datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.config import DATABASE_URL, clinic_now
from app.database import SessionLocal, engine
from app.migrate import run_migrations
from app.models import Appointment, Doctor, Message, User
from app.scheduling import SLOT_TIMES
from app.security import hash_password
from app.seed import seed_doctors

DEMO_DOMAIN = "medcare-demo.example"
DEMO_PASSWORD = "demo-password"

FIRST_NAMES = [
    "Olivia", "Liam", "Emma", "Noah", "Ava", "Mateo", "Sophia", "Elijah", "Isabella", "Lucas",
    "Mia", "Ethan", "Amelia", "Kai", "Harper", "Aiden", "Evelyn", "Leo", "Camila", "Jayden",
    "Priya", "Arjun", "Mei", "Hiro", "Fatima", "Omar", "Zara", "Diego", "Lucia", "Tariq",
    "Grace", "Samuel", "Nia", "Malik", "Hana", "Minh", "Ana", "Jonah", "Leila", "Ravi",
]
LAST_NAMES = [
    "Garcia", "Nguyen", "Smith", "Johnson", "Patel", "Kim", "Martinez", "Brown", "Lee", "Chen",
    "Lopez", "Williams", "Okafor", "Khan", "Rodriguez", "Davis", "Tanaka", "Hernandez", "Wilson",
    "Ali", "Anderson", "Cohen", "Moore", "Singh", "Taylor", "Thomas", "Jackson", "White",
    "Harris", "Clark", "Lewis", "Walker", "Young", "Allen", "Wright", "Scott", "Torres", "Hill",
]

REASONS = {
    "Primary Care": ["Annual physical", "Follow-up on blood pressure", "Flu-like symptoms",
                     "Medication refill", "Fatigue and low energy"],
    "Cardiology": ["Heart palpitations", "Cholesterol follow-up", "Chest tightness on exertion",
                   "Post-procedure check"],
    "Dermatology": ["Skin check", "Rash on forearm", "Acne treatment", "Mole evaluation"],
    "Pediatrics": ["Well-child visit", "Vaccinations", "Ear infection", "Sports physical"],
    "Orthopedics": ["Knee pain after running", "Sprained ankle", "Lower back pain",
                    "Shoulder stiffness"],
    "Neurology": ["Recurring migraines", "Trouble sleeping", "Numbness in hands"],
    "Psychiatry": ["Anxiety check-in", "Medication review", "Trouble concentrating"],
    "Ophthalmology": ["Eye exam", "Blurry vision", "Glaucoma screening"],
    "Endocrinology": ["Thyroid follow-up", "Diabetes management", "Hormone testing results"],
    "Gynecology": ["Annual exam", "Family planning consult", "Follow-up visit"],
    "ENT": ["Seasonal allergies", "Sinus pressure", "Hearing check"],
}
DEFAULT_REASONS = ["Consultation", "Follow-up visit", "New patient visit"]

NOTES = [
    "Doctor recommended more water and 30 minutes of walking daily.",
    "Follow up in 3 months. Get bloodwork done a week before.",
    "Prescribed a new medication. Take with food, once a day.",
    "Everything looked normal. Next check-up next year.",
    "Ask about physical therapy options at the next visit.",
    "Bring the list of current medications next time.",
    "Try the stretching routine twice a day and ice after activity.",
    "Referred for an X-ray. Results should be in within a week.",
]

QUESTIONS = [
    "Do I need to fast before my blood test?",
    "Can I take ibuprofen with my current medication?",
    "Is it normal to feel a bit tired after starting the new prescription?",
    "Could I get a copy of my last lab results?",
    "Should I still come in if I have a mild cold?",
    "How long should I wait before exercising again?",
    "Is there parking near the office?",
    "Can I bring my child to the appointment?",
]


def _slot(rng: random.Random, start: date, end: date) -> datetime | None:
    """A random weekday clinic slot between two dates."""
    days = (end - start).days
    for _ in range(20):
        d = start + timedelta(days=rng.randrange(max(days, 1)))
        if d.weekday() < 5:
            return datetime.combine(d, rng.choice(SLOT_TIMES))
    return None


def demo_users(db: Session) -> list[User]:
    return db.scalars(select(User).where(User.email.like(f"%@{DEMO_DOMAIN}"))).all()


def add_demo_data(db: Session, users: int = 200, seed: int = 4800) -> dict[str, int]:
    """Add up to `users` demo patients (existing ones are kept). Returns counts added."""
    seed_doctors(db)
    doctors = db.scalars(select(Doctor).order_by(Doctor.id)).all()
    now = clinic_now()
    today = now.date()

    taken = set(db.execute(
        select(Appointment.doctor_id, Appointment.starts_at)
        .where(Appointment.status == "scheduled")
    ).all())
    existing = {u.email for u in demo_users(db)}
    password_hash = hash_password(DEMO_PASSWORD)  # one hash: bcrypt is slow by design
    counts = {"users": 0, "appointments": 0, "messages": 0}

    for i in range(1, users + 1):
        # Each patient gets their own generator, so patient #i is the same person on every
        # run and skipping existing ones doesn't change who comes after them.
        rng = random.Random(seed * 100_003 + i)
        first, last = rng.choice(FIRST_NAMES), rng.choice(LAST_NAMES)
        email = f"{first}.{last}.{i:03d}@{DEMO_DOMAIN}".lower()
        if email in existing:
            continue
        joined = now - timedelta(days=rng.randint(14, 365), minutes=rng.randint(0, 1440))
        user = User(name=f"{first} {last}", email=email, password_hash=password_hash,
                    created_at=joined)
        db.add(user)
        db.flush()
        counts["users"] += 1

        mine: set[datetime] = set()
        for _ in range(rng.choice([0, 1, 1, 2, 2, 3, 4, 5])):
            doctor = rng.choice(doctors)
            upcoming = rng.random() < 0.35
            start, end = ((today + timedelta(days=1), today + timedelta(weeks=8)) if upcoming
                          else (max(joined.date(), today - timedelta(days=240)),
                                today - timedelta(days=1)))
            if start >= end:
                continue
            dt = _slot(rng, start, end)
            if dt is None or (doctor.id, dt) in taken or dt in mine:
                continue  # keep the no-double-booking rule the app enforces
            cancelled = rng.random() < 0.12
            notes = "" if upcoming or cancelled or rng.random() < 0.4 else rng.choice(NOTES)
            db.add(Appointment(
                user_id=user.id, doctor_id=doctor.id, starts_at=dt,
                reason=rng.choice(REASONS.get(doctor.specialty, DEFAULT_REASONS)),
                status="cancelled" if cancelled else "scheduled", notes=notes,
                created_at=min(joined + timedelta(days=rng.randint(0, 10)), now),
            ))
            mine.add(dt)
            if not cancelled:
                taken.add((doctor.id, dt))
            counts["appointments"] += 1

        if rng.random() < 0.4:  # a conversation, shaped like the app's real flow
            doctor = rng.choice(doctors)
            sent = now - timedelta(days=rng.randint(0, 30), minutes=rng.randint(0, 1440))
            sent = max(sent, joined)
            reply_read = rng.random() < 0.7  # the rest show up as unread
            db.add_all([
                Message(user_id=user.id, doctor_id=doctor.id, sender="patient",
                        body=rng.choice(QUESTIONS), created_at=sent),
                Message(user_id=user.id, doctor_id=doctor.id, sender="system",
                        body=(f"Automated reply: your message was received. {doctor.name}'s "
                              "office typically responds within one business day. For "
                              "emergencies, call 911."),
                        created_at=sent + timedelta(seconds=1),
                        read_at=sent + timedelta(hours=2) if reply_read else None),
            ])
            counts["messages"] += 2

    db.commit()
    return counts


def remove_demo_data(db: Session) -> int:
    ids = [u.id for u in demo_users(db)]
    if ids:
        db.execute(delete(Message).where(Message.user_id.in_(ids)))
        db.execute(delete(Appointment).where(Appointment.user_id.in_(ids)))
        db.execute(delete(User).where(User.id.in_(ids)))
        db.commit()
    return len(ids)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--users", type=int, default=200, help="how many demo patients")
    parser.add_argument("--remove", action="store_true", help="delete all demo patients")
    parser.add_argument("--seed", type=int, default=4800, help="random seed (repeatable data)")
    args = parser.parse_args()

    target = DATABASE_URL.split("@")[-1]  # don't print credentials
    run_migrations(engine)
    with SessionLocal() as db:
        if args.remove:
            print(f"Removed {remove_demo_data(db)} demo patients from {target}.")
            return
        counts = add_demo_data(db, users=args.users, seed=args.seed)
    print(f"Added {counts['users']} demo patients, {counts['appointments']} appointments, "
          f"and {counts['messages']} messages to {target}.")
    print(f"Log in as any of them with the password: {DEMO_PASSWORD}")


if __name__ == "__main__":
    main()
