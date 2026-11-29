"""Sign in with Google (OpenID Connect), via Authlib.

Security rules this module and app/routers/google.py follow:
- Accounts are matched on Google's permanent account ID (`sub`), never on email. MedCare
  doesn't verify emails at sign-up, so matching on email would let someone who registered
  your address first take over your account when you later sign in with Google.
- A Google sign-in never links itself to an existing password account. Linking happens only
  from Account settings, after entering that account's password.
- Authlib checks the state parameter, PKCE, the ID token's signature, audience, issuer,
  expiry, and nonce. Only verified Google emails are accepted.
"""

import os
import time
from functools import cache

from authlib.integrations.starlette_client import OAuth
from fastapi import Request

METADATA_URL = "https://accounts.google.com/.well-known/openid-configuration"
REAUTH_SECONDS = 5 * 60  # how long a Google re-confirmation unlocks sensitive settings


def client_id() -> str:
    return os.getenv("GOOGLE_CLIENT_ID", "")


def client_secret() -> str:
    return os.getenv("GOOGLE_CLIENT_SECRET", "")


def enabled() -> bool:
    return bool(client_id() and client_secret())


@cache
def _client(cid: str, secret: str):
    oauth = OAuth()
    oauth.register(
        "google",
        client_id=cid,
        client_secret=secret,
        server_metadata_url=METADATA_URL,
        # PKCE must be set here: as a top-level register() option Authlib ignores it.
        client_kwargs={"scope": "openid email profile", "code_challenge_method": "S256"},
    )
    return oauth.google


def client():
    return _client(client_id(), client_secret())


def redirect_uri(request: Request) -> str:
    """The callback URL registered in Google Cloud. Behind Render's proxy the request looks
    like plain http, so prefer the configured public URL (Render sets RENDER_EXTERNAL_URL)."""
    base = os.getenv("PUBLIC_URL") or os.getenv("RENDER_EXTERNAL_URL") or str(request.base_url)
    return base.rstrip("/") + "/auth/google/callback"


def mark_reauthenticated(request: Request) -> None:
    request.session["reauth_at"] = time.time()


def recently_reauthenticated(request: Request) -> bool:
    return time.time() - request.session.get("reauth_at", 0) < REAUTH_SECONDS
