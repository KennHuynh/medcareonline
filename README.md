# MedCare

A web app for managing your medical needs in one place: find a doctor, book and manage appointments, message your doctors, and keep notes from each visit.

CS4800 Software Engineering with AI, final project (MVP).

> **Demo only.** All doctors are fictional. Don't enter real medical information.

## Features (MVP)

- **Accounts:** sign up, log in, log out (bcrypt password hashing, signed session cookies)
- **Dashboard:** next appointment, quick stats, recent messages, and visits still missing notes
- **Doctors near you (real):** search licensed US clinicians from the official CMS NPI Registry by specialty, a ZIP code or "City, ST", or the browser's location, sorted by distance, with phone, directions, and registry links. An optional Gemini helper turns a plain description ("my knee hurts after running") into a specialty; it only classifies the request and never supplies doctors
- **MedCare doctors (demo):** search by name, specialty, or location; each doctor has a profile page with their next openings
- **Appointments:** pick from a week-by-week grid of open slots (Mon–Fri 9:00–5:00, up to 12 weeks ahead) that hides times already taken by the doctor or by you; reschedule the same way; cancel; upcoming vs. past view
- **Messaging:** message any doctor, with unread badges for office replies; each conversation is private to the patient (an automated reply acknowledges the first message, since doctors don't have accounts yet)
- **Visit notes:** keep your own notes on each appointment
- **Account:** change your name or password, or delete your account and all its data
- **Security:** CSRF tokens on every form, login throttling (5 failures per 15 minutes per email), CSP and other security headers, and a startup check that refuses the default `SECRET_KEY` in production

## Tech stack

| Layer | Choice |
| --- | --- |
| Backend | Python, FastAPI |
| Frontend | Server-rendered Jinja2 templates + plain CSS |
| Database | PostgreSQL in production (Neon), SQLite for local dev and tests, via SQLAlchemy |
| CI | GitHub Actions (lint with Ruff, tests with pytest) |
| Hosting | Render (web service) |

## Project structure

```
app/
  main.py            app setup, middleware, error handlers, /health
  config.py          environment-based settings
  database.py        SQLAlchemy engine and session
  migrate.py         runs Alembic migrations at startup
  migrations/        Alembic migration scripts
  models.py          User, Doctor, Appointment, Message
  security.py        password hashing, CSRF, rate limiting
  geo.py             ZIP code coordinates and distances (bundled data)
  npi.py             NPI Registry search and specialty mapping
  gemini.py          optional Gemini helper that suggests a specialty
  scheduling.py      clinic hours and open-slot availability
  deps.py            DB session + current-user dependencies
  seed.py            fictional demo doctors
  demo_data.py       optional fictional demo patients (python -m app.demo_data)
  templating.py      template rendering helpers
  routers/           auth (+ dashboard), account, doctors, appointments, messages
  templates/         Jinja2 pages
  static/            CSS, a little progressive-enhancement JS, favicon
tests/               pytest suite (auth, booking rules, privacy, messaging)
.github/workflows/   CI pipeline
render.yaml          Render deployment blueprint
```

## Run locally

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000. With no configuration it uses a local SQLite file (`dev.db`); tables and demo doctors are created on startup.

## Demo data

Fill the database with 200 fictional patients, with past and upcoming appointments, visit notes, and messages (some unread), so the app looks lived-in for a demo:

```bash
python -m app.demo_data
```

- Every demo account has an address at `medcare-demo.example` (a reserved domain that can't receive mail) and the password `demo-password`. The script prints a summary when it finishes
- Bookings follow the app's rules: weekdays 9:00–5:00 only, with no double-booking of doctors or patients, including around real patients' appointments
- Running it again adds nothing; `--users 50` picks a different number
- Remove every demo patient and their data, leaving real accounts untouched:

```bash
python -m app.demo_data --remove
```

It uses `DATABASE_URL` like the app. To fill the production database, run it from your computer with `DATABASE_URL` set to the Neon connection string.

## Database migrations

The schema is managed with Alembic, and the app upgrades the database automatically on startup. A database created before migrations existed is detected and adopted without losing data.

After changing `app/models.py`, generate and review a migration:

```bash
alembic revision --autogenerate -m "describe the change"
```

Edit the generated file under `app/migrations/versions/` if needed (keep `render_as_batch` in mind for SQLite). Then run the tests: `tests/test_migrations.py` fails if models and migrations ever drift apart.

## Test and lint

```bash
ruff check .
pytest
```

## Deploy

1. **Database:** create a free Postgres project on [Neon](https://neon.tech) and copy its connection string.
2. **Push to GitHub:** create a repo and push this project to `main`. The CI workflow runs on every push and pull request.
3. **Web service:** on [Render](https://render.com), create a new Blueprint (or Web Service) from the GitHub repo. `render.yaml` provides the build and start commands.
4. **Environment variables** (Render dashboard → Environment):
   - `DATABASE_URL`: the Neon connection string
   - `SECRET_KEY`: a long random string (the blueprint generates one)
   - `COOKIE_SECURE`: `1`
   - `GEMINI_API_KEY` (optional): a key from [Google AI Studio](https://aistudio.google.com/apikey) to turn on the "describe what you need" helper
5. Render builds and deploys automatically on each push to `main`. The public URL looks like `https://medcare.onrender.com`.

Free Render instances typically sleep when idle, so the first request after a quiet period can be slow.

## Environment variables

See `.env.example`.

## Known limitations / next steps

- Doctors don't log in yet, so there are no real replies or doctor-authored visit notes
- No email or SMS notifications
- Single fixed set of appointment hours for every doctor
- No password reset (needs email delivery)
- Registry listings don't say whether a doctor is accepting new patients or which insurance they take, and distances are measured between ZIP code centers
- Real doctors from the registry can't be booked or messaged in MedCare, since they aren't users
- Login and assistant rate limits are in memory, so it resets on restart and isn't shared across multiple instances
