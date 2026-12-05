from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware

from app.config import COOKIE_SECURE, SECRET_KEY
from app.database import SessionLocal, engine
from app.deps import LoginRequired
from app.migrate import run_migrations
from app.routers import account, admin, appointments, auth, doctors, google, messages
from app.security import verify_csrf
from app.seed import seed_doctors
from app.templating import render
from app.tracking import purge_old_events, record_page_view


@asynccontextmanager
async def lifespan(app: FastAPI):
    run_migrations(engine)
    purge_old_events()
    with SessionLocal() as db:
        seed_doctors(db)
    yield


app = FastAPI(title="MedCare", lifespan=lifespan, dependencies=[Depends(verify_csrf)])

SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
        "form-action 'self' https://accounts.google.com; frame-ancestors 'none'; base-uri 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(self)",
}


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    await record_page_view(request, response)
    response.headers.update(SECURITY_HEADERS)
    if not request.url.path.startswith("/static"):
        # Pages can show health details; keep them out of shared caches and the back cache.
        response.headers.setdefault("Cache-Control", "no-store")
    return response

app.add_middleware(
    SessionMiddleware,
    secret_key=SECRET_KEY,
    same_site="lax",
    https_only=COOKIE_SECURE,
    max_age=14 * 24 * 3600,
)
app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")

app.include_router(auth.router)
app.include_router(doctors.router)
app.include_router(appointments.router)
app.include_router(messages.router)
app.include_router(account.router)
app.include_router(google.router)
app.include_router(admin.router)


@app.exception_handler(LoginRequired)
async def login_required_handler(request: Request, exc: LoginRequired):
    if request.method == "GET":
        query = f"?{request.url.query}" if request.url.query else ""
        request.session["next"] = request.url.path + query
    return RedirectResponse("/login", status_code=303)


@app.exception_handler(StarletteHTTPException)
async def http_error_handler(request: Request, exc: StarletteHTTPException):
    message = "We couldn't find that page." if exc.status_code == 404 else str(exc.detail)
    return render(request, "error.html", status_code=exc.status_code, message=message)


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError):
    """A malformed link or form (e.g. /doctors/abc) gets a normal page, not raw JSON."""
    if any(err.get("loc", ("",))[0] == "path" for err in exc.errors()):
        return render(request, "error.html", status_code=404, message="We couldn't find that page.")
    return render(request, "error.html", status_code=400,
                  message="Something in that link or form wasn't quite right. "
                          "Go back and try again.")


@app.get("/health")
def health():
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
    return {"status": "ok"}
