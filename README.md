# MedCare

A web app for managing your medical needs in one place: find a doctor, book and manage appointments, message your doctors, and keep notes from each visit.

CS4800 Software Engineering with AI, final project (MVP).

> **Demo only.** All doctors are fictional. Don't enter real medical information.

## Features (MVP)

- **Accounts:** sign up, log in, log out (bcrypt password hashing, signed session cookies), or sign in with Google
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
  google_auth.py     optional "Sign in with Google" (OpenID Connect)
  tracking.py        privacy-conscious page view and sign-in tracking
  analytics.py       numbers and chart layout for the admin page
  admin.py           grant/revoke admin access (python -m app.admin)
  scheduling.py      clinic hours and open-slot availability
  deps.py            DB session + current-user dependencies
  seed.py            fictional demo doctors
  templating.py      template rendering helpers
  routers/           auth (+ dashboard), account, doctors, appointments, messages, google, admin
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

## Sign in with Google (optional)

The Google button appears once `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` are set.

1. In [Google Cloud Console](https://console.cloud.google.com/), create a project (or reuse the one made for the Gemini key).
2. **APIs & Services → OAuth consent screen:** choose **External**, enter the app name and your email, and add only the default scopes (`openid`, `email`, `profile`). While the app is in **Testing**, only the test users you list can sign in; click **Publish app** when you're ready for everyone. These basic scopes need no Google review.
3. **APIs & Services → Credentials → Create credentials → OAuth client ID:** choose **Web application**. Under **Authorized redirect URIs**, add exactly `https://YOUR-SERVICE.onrender.com/auth/google/callback` (and `http://127.0.0.1:8000/auth/google/callback` for local testing, with `PUBLIC_URL=http://127.0.0.1:8000`).
4. In Render's **Environment** settings, add `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET`. Never commit the secret: this repository is public.

How it stays safe:

- Accounts are matched on Google's permanent account ID, never on email. Since MedCare doesn't verify emails at sign-up, matching on email would let someone who registered your address first take over your account
- A Google sign-in never attaches itself to an existing password account. Connecting Google happens from the Account page and requires that account's password
- Authlib verifies the state parameter, PKCE, and the ID token's signature, issuer, audience, expiry, and nonce; only verified Google emails are accepted
- Google-only accounts confirm with Google again before setting a password or deleting the account, and can't disconnect Google until they have a password
- Logging out of MedCare doesn't sign you out of Google, so Google users get a reminder on shared computers

## Admin analytics

`/admin` shows usage analytics to admins: average daily visitors, active users, new sign-ups, sign-ins (password vs Google), page views and top pages, returning users, and care activity (appointments booked, cancellation rate, patient messages), for the last 7, 30, or 90 days with changes from the previous period. Everyone else gets a 404, so the page's existence isn't revealed.

Grant admin access from the command line, against the database. Sign up in the app first, then run (with `DATABASE_URL` set to the production database to grant it there):

```bash
python -m app.admin grant you@example.com
```

`python -m app.admin revoke you@example.com` removes access and `python -m app.admin list` shows admins. There's deliberately no email-list setting: MedCare doesn't verify email addresses, so anyone could register an address on such a list and become an admin.

What's recorded, and what isn't (`app/tracking.py`):

- One row per page view (successful HTML pages only; no static files, health checks, admin pages, or bots) and per sign-in
- The page's route template, such as `/doctors/{doctor_id}`, never the real address: query strings can carry search terms and symptom descriptions
- No IP addresses, browser strings, or cookies. Anonymous visitors are counted with a keyed hash of the day, IP, and browser that changes daily, so a visitor can't be followed across days. That's also why the dashboard reports *visitor-days* and a daily average rather than "unique visitors this month"
- Signed-in activity is linked to the account so active users are counted exactly; deleting an account removes that link
- Events older than about 13 months are deleted at startup
- The dashboard shows aggregates only: no patient names, notes, or messages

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
