import pytest
from conftest import PASSWORD, register

from app.config import DEV_SECRET, check_production_settings


def test_post_without_csrf_token_is_rejected(client):
    register(client)
    r = client.post("/messages/1", data={"body": "hello"}, csrf=False)
    assert r.status_code == 403
    assert "session expired" in r.text

    forged = client.post("/messages/1", data={"body": "hello", "csrf_token": "forged"}, csrf=False)
    assert forged.status_code == 403
    assert "hello" not in client.get("/messages/1").text


def test_logout_requires_csrf_token(client):
    register(client)
    assert client.post("/logout", csrf=False).status_code == 403
    assert client.get("/appointments", follow_redirects=False).status_code == 200


def test_login_is_throttled_after_repeated_failures(client):
    email, _ = register(client)
    client.post("/logout")
    for _ in range(5):
        r = client.post("/login", data={"email": email, "password": "wrong-password"})
        assert r.status_code == 400
    blocked = client.post("/login", data={"email": email, "password": PASSWORD})
    assert blocked.status_code == 429
    assert "Too many failed attempts" in blocked.text


def test_successful_login_clears_failures(client):
    email, _ = register(client)
    client.post("/logout")
    for _ in range(4):
        client.post("/login", data={"email": email, "password": "wrong-password"})
    assert "Your appointments" in client.post(
        "/login", data={"email": email, "password": PASSWORD}
    ).text
    client.post("/logout")
    for _ in range(4):  # the counter started over
        client.post("/login", data={"email": email, "password": "wrong-password"})
    assert client.post("/login", data={"email": email, "password": PASSWORD}).status_code == 200


def test_security_headers(client):
    r = client.get("/")
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["cache-control"] == "no-store"
    assert "no-store" not in client.get("/static/style.css").headers.get("cache-control", "")


@pytest.mark.parametrize("secret", [DEV_SECRET, "change-me", "short"])
def test_production_refuses_weak_secret(secret):
    with pytest.raises(RuntimeError):
        check_production_settings(secret, cookie_secure=True)


def test_weak_secret_is_fine_locally():
    check_production_settings(DEV_SECRET, cookie_secure=False)
    check_production_settings("x" * 32, cookie_secure=True)
