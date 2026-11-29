import hmac
import secrets
import time
from collections import defaultdict, deque

import bcrypt
from fastapi import HTTPException, Request

MIN_PASSWORD_LEN = 8
MAX_PASSWORD_BYTES = 72  # bcrypt's hard limit


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode(), password_hash.encode())
    except ValueError:
        return False


# A hash to check against when the email is unknown, so a failed login takes the same
# time whether or not the account exists (no account enumeration by timing).
_DUMMY_HASH = hash_password(secrets.token_urlsafe(16))


def verify_or_dummy(password: str, password_hash: str | None) -> bool:
    if password_hash is None:
        verify_password(password, _DUMMY_HASH)
        return False
    return verify_password(password, password_hash)


# --- CSRF -------------------------------------------------------------------------------

CSRF_FIELD = "csrf_token"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def csrf_token(request: Request) -> str:
    """The session's CSRF token, created on first use."""
    token = request.session.get(CSRF_FIELD)
    if not token:
        token = secrets.token_urlsafe(32)
        request.session[CSRF_FIELD] = token
    return token


async def verify_csrf(request: Request) -> None:
    """Router dependency: reject state-changing requests without the session's token."""
    if request.method in SAFE_METHODS:
        return
    expected = request.session.get(CSRF_FIELD)
    form = await request.form()  # cached by Starlette, so Form() params still work
    sent = form.get(CSRF_FIELD) or request.headers.get("x-csrf-token") or ""
    if not expected or not isinstance(sent, str) or not hmac.compare_digest(sent, expected):
        raise HTTPException(
            status_code=403,
            detail="Your session expired or the form was out of date. Go back, reload the "
            "page, and try again.",
        )


# --- Login throttling -------------------------------------------------------------------


class RateLimiter:
    """Sliding-window limit on events per key (in memory, per process)."""

    def __init__(self, max_events: int, window_seconds: int):
        self.max_events = max_events
        self.window = window_seconds
        self._failures: dict[str, deque[float]] = defaultdict(deque)

    def _prune(self, key: str, now: float) -> deque[float]:
        q = self._failures[key]
        while q and now - q[0] > self.window:
            q.popleft()
        if not q:
            self._failures.pop(key, None)
        return q

    def blocked(self, key: str) -> bool:
        return len(self._prune(key, time.monotonic())) >= self.max_events

    def hit(self, key: str) -> None:
        now = time.monotonic()
        self._prune(key, now)
        self._failures[key].append(now)

    def reset(self, key: str | None = None) -> None:
        if key is None:
            self._failures.clear()
        else:
            self._failures.pop(key, None)


login_throttle = RateLimiter(max_events=5, window_seconds=15 * 60)  # failed logins per email
gemini_limiter = RateLimiter(max_events=20, window_seconds=60 * 60)  # AI searches per user
