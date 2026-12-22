"""Google Sign-In: the round trip with a stand-in for Google, and everything that must be refused."""

import base64
import json
import time
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from litebricks.api.app import create_app
from litebricks.catalog import google as g
from litebricks.config import load_settings
from litebricks.errors import Unauthenticated
from litebricks.runtime import Runtime

START, CALLBACK, LOGIN = "/api/2.0/auth/google/start", g.CALLBACK, "/api/2.0/auth/google"


@pytest.fixture
def web(tmp_path, monkeypatch):
    rt = Runtime.open(
        tmp_path / "home",
        auth_mode="google",
        public_url="http://localhost:8000",
        google_client_id="id-1",
        google_client_secret="s3cret",
        admin_email="boss@example.com",
        allowed_emails=("an.nguyen@gmail.com",),
        allowed_email_domains=("team.example",),
    )
    client = TestClient(create_app(rt, run_scheduler=False), base_url="http://localhost:8000", follow_redirects=False)
    client.claims = {}
    client.sent = {}

    def exchange(self, code, verifier):
        client.sent = {"code": code, "verifier": verifier}
        claims = {"iss": "https://accounts.google.com", "aud": "id-1", "exp": time.time() + 60, "email_verified": True}
        body = base64.urlsafe_b64encode(json.dumps({**claims, **client.claims}).encode()).rstrip(b"=").decode()
        return f"x.{body}.x"

    monkeypatch.setattr(g.GoogleSignIn, "_exchange", exchange)
    yield client
    rt.close()


def google_page(web):
    r = web.get(START)
    url = urlparse(r.headers["location"])
    assert r.status_code == 302 and url.netloc == "accounts.google.com"
    return {k: v[0] for k, v in parse_qs(url.query).items()}


def come_back(web, email, **claims):
    q = google_page(web)
    web.claims = {"email": email, "nonce": q["nonce"], **claims}
    return web.get(CALLBACK, params={"code": "c1", "state": q["state"]}).headers["location"]


def test_first_and_second_sign_in(web):
    q = google_page(web)
    assert q["redirect_uri"] == "http://localhost:8000" + CALLBACK and q["code_challenge_method"] == "S256"
    assert "s3cret" not in str(q)
    assert come_back(web, "An.Nguyen@gmail.com", name="An Nguyen") == "/#google"
    assert web.sent["code"] == "c1" and len(web.sent["verifier"]) > 43
    first = web.post(LOGIN, json={}).json()
    assert first == {"status": "NEEDS_NAME", "email": "annguyen@gmail.com", "suggested_name": "An Nguyen"}
    done = web.post(LOGIN, json={"name": "An Nguyen"}).json()
    assert done["user"]["name"] == "an_nguyen" and not done["user"]["is_admin"]
    assert web.get("/api/2.0/me", headers={"Authorization": f"Bearer {done['token']}"}).json()["name"] == "an_nguyen"
    assert web.post(LOGIN, json={}).status_code == 401  # a ticket works once
    come_back(web, "annguyen@gmail.com")
    assert web.post(LOGIN, json={}).json()["user"]["name"] == "an_nguyen"
    come_back(web, "boss@example.com")
    assert web.post(LOGIN, json={}).json()["user"]["is_admin"]
    come_back(web, "someone@team.example")
    assert web.post(LOGIN, json={}).json()["status"] == "NEEDS_NAME"
    come_back(web, "stranger@gmail.com")
    r = web.post(LOGIN, json={"name": "Stranger"})
    assert r.status_code == 403 and "may not sign in" in r.json()["message"]


@pytest.mark.parametrize(
    "claims",
    [{"aud": "other"}, {"iss": "https://evil.example"}, {"exp": 1}, {"nonce": "x"}, {"email_verified": False}],
)
def test_wrong_claims(web, claims):
    assert come_back(web, "boss@example.com", **claims).startswith("/#error=")
    assert web.post(LOGIN, json={}).status_code == 401


def test_a_sign_in_stays_in_its_browser(web):
    q = google_page(web)
    web.claims = {"email": "boss@example.com", "nonce": q["nonce"]}
    web.cookies.clear()  # a link that was sent to somebody else
    assert web.get(CALLBACK, params={"code": "c", "state": q["state"]}).headers["location"].startswith("/#error=")
    q = google_page(web)
    web.claims["nonce"] = q["nonce"]
    assert web.get(CALLBACK, params={"code": "c", "state": q["state"]}).headers["location"] == "/#google"
    again = web.get(CALLBACK, params={"code": "c", "state": q["state"]}).headers["location"]
    assert again.startswith("/#error=")  # each attempt counts once
    assert "canceled" in web.get(CALLBACK, params={"error": "access_denied"}).headers["location"]


def test_cookies_and_other_modes(web, rt):
    cookie = web.get(START).headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=lax" in cookie and "Secure" not in cookie  # http://localhost
    assert web.post("/api/2.0/auth/email", json={"email": "boss@example.com"}).status_code == 404
    other = TestClient(create_app(rt, run_scheduler=False), follow_redirects=False)
    assert other.get(START).status_code == 404 and other.post(LOGIN, json={}).status_code == 404


def test_unreadable_answers():
    for bad in ("", "a.b.c", "a." + base64.urlsafe_b64encode(b"[]").decode() + ".c"):
        with pytest.raises(Unauthenticated):
            g.GoogleSignIn._claims(bad)


def test_settings_must_be_complete(tmp_path, monkeypatch):
    monkeypatch.setenv("LITEBRICKS_AUTH_MODE", "google")
    with pytest.raises(ValueError, match="LITEBRICKS_ADMIN_EMAIL.*GOOGLE_CLIENT_SECRET.*LITEBRICKS_ALLOWED_EMAILS"):
        load_settings(tmp_path)
    for k, v in {
        "LITEBRICKS_ADMIN_EMAIL": "a@b.co",
        "LITEBRICKS_PUBLIC_URL": "http://lb.example",
        "GOOGLE_CLIENT_ID": "i",
        "GOOGLE_CLIENT_SECRET": "hidden",
        "LITEBRICKS_ALLOWED_EMAILS": "x@y.co, Z@y.co",
    }.items():
        monkeypatch.setenv(k, v)
    with pytest.raises(ValueError, match="https://"):
        load_settings(tmp_path)
    monkeypatch.setenv("LITEBRICKS_PUBLIC_URL", "https://lb.example/")
    s = load_settings(tmp_path)
    assert (s.public_url, s.allowed_emails, s.allowed_email_domains) == ("https://lb.example", ("x@y.co", "z@y.co"), ())
    assert "hidden" not in repr(s)
