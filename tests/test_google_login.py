"""Sign in with Google, against a simulated Google.

The fake Google signs real ID tokens with a test RSA key and Authlib verifies them exactly
as it would Google's (signature, issuer, audience, expiry, nonce), so these tests exercise
the real security checks; only the network calls are replaced.
"""

import time
from urllib.parse import parse_qs, urlparse

import pytest
from authlib.jose import JsonWebKey, jwt
from conftest import PASSWORD, new_client, register
from sqlalchemy import select

from app import google_auth
from app.database import SessionLocal
from app.models import User

CLIENT_ID = "test-client.apps.googleusercontent.com"
ISSUER = "https://accounts.google.com"


class FakeGoogle:
    def __init__(self, monkeypatch):
        monkeypatch.setenv("GOOGLE_CLIENT_ID", CLIENT_ID)
        monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "test-secret")
        monkeypatch.setenv("PUBLIC_URL", "https://medcare.test")
        google_auth._client.cache_clear()
        self.key = JsonWebKey.generate_key("RSA", 2048, is_private=True)
        self.key_id = "test-key"
        self.app = google_auth.client()
        public = self.key.as_dict(is_private=False)
        public.update(kid=self.key_id, use="sig", alg="RS256")
        self.app.server_metadata = {
            "issuer": ISSUER,
            "authorization_endpoint": f"{ISSUER}/o/oauth2/v2/auth",
            "token_endpoint": "https://oauth2.googleapis.com/token",
            "jwks": {"keys": [public]},
            "id_token_signing_alg_values_supported": ["RS256"],
            "_loaded_at": time.time(),
        }
        self.token = {}
        self.token_requests = []

        async def fetch_access_token(**params):
            self.token_requests.append(params)
            return dict(self.token)

        monkeypatch.setattr(self.app, "fetch_access_token", fetch_access_token)

    def id_token(self, nonce, key=None, **claims):
        now = int(time.time())
        body = {"iss": ISSUER, "aud": CLIENT_ID, "iat": now, "exp": now + 600, "nonce": nonce,
                "sub": "google-123", "email": "grace@gmail.com", "email_verified": True,
                "name": "Grace Hopper"}
        body.update(claims)
        header = {"alg": "RS256", "kid": self.key_id}
        return jwt.encode(header, body, key or self.key).decode()

    def complete(self, c, start, key=None, nonce=None, state=None, **claims):
        """Finish a flow begun by `start` (the redirect to Google) as Google would."""
        assert start.status_code in (302, 303, 307), start.text
        query = parse_qs(urlparse(start.headers["location"]).query)
        self.token = {"access_token": "at", "token_type": "Bearer", "expires_in": 3600,
                      "id_token": self.id_token(nonce or query["nonce"][0], key=key, **claims)}
        return c.get("/auth/google/callback",
                     params={"code": "auth-code", "state": state or query["state"][0]})

    def sign_in(self, c, **claims):
        return self.complete(c, c.get("/auth/google", follow_redirects=False), **claims)


@pytest.fixture()
def google(monkeypatch):
    yield FakeGoogle(monkeypatch)
    google_auth._client.cache_clear()


def user_by_email(email):
    with SessionLocal() as db:
        return db.scalar(select(User).where(User.email == email))


# --- availability ----------------------------------------------------------------------

def test_hidden_when_not_configured(client, monkeypatch):
    monkeypatch.delenv("GOOGLE_CLIENT_ID", raising=False)
    monkeypatch.delenv("GOOGLE_CLIENT_SECRET", raising=False)
    assert "Continue with Google" not in client.get("/login").text
    assert client.get("/auth/google", follow_redirects=False).status_code == 404


def test_login_page_offers_google(client, google):
    assert 'href="/auth/google"' in client.get("/login").text
    assert 'href="/auth/google"' in client.get("/register").text


def test_redirect_to_google_is_well_formed(client, google):
    r = client.get("/auth/google", follow_redirects=False)
    url = urlparse(r.headers["location"])
    q = parse_qs(url.query)
    assert f"{url.scheme}://{url.netloc}{url.path}" == f"{ISSUER}/o/oauth2/v2/auth"
    assert q["client_id"] == [CLIENT_ID]
    assert q["redirect_uri"] == ["https://medcare.test/auth/google/callback"]
    assert set(q["scope"][0].split()) == {"openid", "email", "profile"}
    assert q["response_type"] == ["code"]
    assert q["code_challenge_method"] == ["S256"] and q["code_challenge"][0]  # PKCE
    assert q["state"][0] and q["nonce"][0]


def test_csp_allows_posting_to_google_only(client):
    csp = client.get("/").headers["content-security-policy"]
    assert "form-action 'self' https://accounts.google.com;" in csp


# --- signing in ------------------------------------------------------------------------

def test_new_user_signs_up_with_google(client, google):
    r = google.sign_in(client)
    assert r.status_code == 200 and "Hi, Grace" in r.text and "Welcome, Grace Hopper" in r.text
    user = user_by_email("grace@gmail.com")
    assert user.google_sub == "google-123" and user.password_hash is None
    assert google.token_requests[0]["code_verifier"]  # PKCE verifier sent with the code


def test_returning_user_is_matched_by_google_id_not_email(client, google):
    google.sign_in(client)
    client.post("/logout")
    r = google.sign_in(client, email="grace.new@gmail.com")  # changed address at Google
    assert "Hi, Grace" in r.text
    with SessionLocal() as db:
        assert len(db.scalars(select(User)).all()) == 1


def test_google_never_takes_over_an_existing_password_account(client, google):
    """Someone registers your Gmail address with a password before you ever join..."""
    register(client, email="grace@gmail.com", name="Attacker")
    client.post("/logout")
    # ...then you sign in with Google using that address.
    r = google.sign_in(client)
    assert "already exists" in r.text and "Log in with your password" in r.text
    assert client.get("/appointments", follow_redirects=False).status_code == 303  # not in
    assert user_by_email("grace@gmail.com").google_sub is None  # nothing linked


def test_password_login_fails_for_google_only_account(client, google):
    google.sign_in(client)
    client.post("/logout")
    r = client.post("/login", data={"email": "grace@gmail.com", "password": "anything-at-all"})
    assert r.status_code == 400 and "Invalid email or password" in r.text


def test_login_returns_to_requested_page(client, google):
    client.get("/messages")  # remembered as the destination
    assert "<h1>Messages</h1>" in google.sign_in(client).text


# --- rejected sign-ins -----------------------------------------------------------------

@pytest.mark.parametrize("claims", [
    {"email_verified": False},
    {"email": ""},
    {"sub": ""},
])
def test_unverified_or_incomplete_google_accounts_are_refused(client, google, claims):
    r = google.sign_in(client, **claims)
    assert "verified email" in r.text
    assert user_by_email("grace@gmail.com") is None


def test_forged_signature_is_refused(client, google):
    other_key = JsonWebKey.generate_key("RSA", 2048, is_private=True)
    r = google.sign_in(client, key=other_key)
    assert "didn&#39;t complete" in r.text and user_by_email("grace@gmail.com") is None


@pytest.mark.parametrize("claims", [
    {"aud": "someone-elses-app.apps.googleusercontent.com"},
    {"iss": "https://evil.example"},
    {"exp": int(time.time()) - 3600, "iat": int(time.time()) - 7200},
])
def test_tokens_for_other_apps_or_expired_are_refused(client, google, claims):
    r = google.sign_in(client, **claims)
    assert "didn&#39;t complete" in r.text and user_by_email("grace@gmail.com") is None


def test_wrong_nonce_is_refused(client, google):
    start = client.get("/auth/google", follow_redirects=False)
    r = google.complete(client, start, nonce="replayed-nonce")
    assert "didn&#39;t complete" in r.text and user_by_email("grace@gmail.com") is None


def test_state_must_match_and_cannot_be_replayed(client, google):
    start = client.get("/auth/google", follow_redirects=False)
    forged = google.complete(client, start, state="attacker-state")
    assert "didn&#39;t complete" in forged.text

    start = client.get("/auth/google", follow_redirects=False)
    assert "Hi, Grace" in google.complete(client, start).text
    client.post("/logout")
    replay = google.complete(client, start)  # same state again
    assert "didn&#39;t complete" in replay.text


def test_callback_from_another_browser_is_refused(client, google):
    start = client.get("/auth/google", follow_redirects=False)
    with new_client() as other:  # no session holding this state
        r = google.complete(other, start)
        assert "didn&#39;t complete" in r.text


def test_user_cancelling_at_google(client, google):
    client.get("/auth/google", follow_redirects=False)
    r = client.get("/auth/google/callback", params={"error": "access_denied"})
    assert "didn&#39;t complete" in r.text


# --- linking an existing account -------------------------------------------------------

def test_link_requires_password_then_google(client, google):
    email, _ = register(client, name="Ada Lovelace")
    bad = client.post("/account/google/link", data={"password": "wrong"})
    assert "Enter your password to connect Google" in bad.text

    start = client.post("/account/google/link", data={"password": PASSWORD},
                        follow_redirects=False)
    r = google.complete(client, start, sub="google-ada", email="ada@gmail.com")
    assert "Google connected" in r.text
    assert user_by_email(email).google_sub == "google-ada"

    client.post("/logout")
    assert "Hi, Ada" in google.sign_in(client, sub="google-ada", email="ada@gmail.com").text


def test_cannot_link_a_google_account_used_elsewhere(client, google):
    google.sign_in(client)  # google-123 belongs to Grace
    client.post("/logout")
    email, _ = register(client)
    start = client.post("/account/google/link", data={"password": PASSWORD},
                        follow_redirects=False)
    r = google.complete(client, start)
    assert "already connected to another" in r.text
    assert user_by_email(email).google_sub is None


def test_unlink_needs_password_and_a_password_to_fall_back_on(client, google):
    email, _ = register(client)
    start = client.post("/account/google/link", data={"password": PASSWORD},
                        follow_redirects=False)
    google.complete(client, start, sub="google-x")
    assert "Enter your password" in client.post(
        "/account/google/unlink", data={"password": "nope"}).text
    assert "Google disconnected" in client.post(
        "/account/google/unlink", data={"password": PASSWORD}).text
    assert user_by_email(email).google_sub is None

    client.post("/logout")
    google.sign_in(client)  # a Google-only account can't remove its only sign-in method
    r = client.post("/account/google/unlink", data={"password": ""})
    assert "Set a password first" in r.text
    assert user_by_email("grace@gmail.com").google_sub == "google-123"


# --- sensitive settings for Google-only accounts ---------------------------------------

def expire_confirmation(monkeypatch):
    monkeypatch.setattr(google_auth, "REAUTH_SECONDS", 0)


def test_google_only_user_sets_a_password_after_confirming(client, google, monkeypatch):
    google.sign_in(client)
    expire_confirmation(monkeypatch)
    form = {"new_password": "brand-new-pass", "confirm_password": "brand-new-pass"}
    r = client.post("/account/password", data=form)
    assert r.status_code == 400 and "confirm with Google first" in r.text
    assert "Confirm with Google" in r.text

    monkeypatch.setattr(google_auth, "REAUTH_SECONDS", 300)
    wrong = google.complete(client, client.post("/account/google/reauth", follow_redirects=False),
                            sub="someone-else")
    assert "different Google account" in wrong.text
    expire_confirmation(monkeypatch)
    assert client.post("/account/password", data=form).status_code == 400

    monkeypatch.setattr(google_auth, "REAUTH_SECONDS", 300)
    ok = google.complete(client, client.post("/account/google/reauth", follow_redirects=False))
    assert "Confirmed" in ok.text
    assert "Password set" in client.post("/account/password", data=form).text

    client.post("/logout")
    r = client.post("/login", data={"email": "grace@gmail.com", "password": "brand-new-pass"})
    assert "Hi, Grace" in r.text


def test_google_only_user_deletes_account_after_confirming(client, google, monkeypatch):
    google.sign_in(client)
    expire_confirmation(monkeypatch)
    r = client.post("/account/delete", data={})
    assert r.status_code == 400 and user_by_email("grace@gmail.com") is not None

    monkeypatch.setattr(google_auth, "REAUTH_SECONDS", 300)
    google.complete(client, client.post("/account/google/reauth", follow_redirects=False))
    assert "were deleted" in client.post("/account/delete", data={}).text
    assert user_by_email("grace@gmail.com") is None


def test_signing_in_counts_as_a_fresh_confirmation(client, google):
    google.sign_in(client)  # just signed in with Google, so no second trip is needed
    r = client.post("/account/password", data={"new_password": "brand-new-pass",
                                               "confirm_password": "brand-new-pass"})
    assert "Password set" in r.text


def test_password_users_keep_using_their_password(client, google):
    register(client)
    page = client.get("/account").text
    assert "Change password" in page and "Connect Google" in page
    assert "Set a password" not in page


def test_logout_reminds_google_users_about_shared_computers(client, google):
    google.sign_in(client)
    assert "also sign out of Google" in client.post("/logout").text
    register(client)
    assert "also sign out of Google" not in client.post("/logout").text
