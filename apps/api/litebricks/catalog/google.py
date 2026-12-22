"""Google Sign-In (``LITEBRICKS_AUTH_MODE=google``), the OpenID Connect code flow with PKCE.

The browser goes to Google and comes back with a code. The server exchanges the code directly with Google over TLS, so
the identity token needs no signature check of its own (OpenID Connect Core 3.1.3.7); its claims are still checked. The
page then trades a one-time ticket for a session, so no token is ever in an address.
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import TYPE_CHECKING

from ..errors import Unauthenticated

if TYPE_CHECKING:
    from ..config import Settings

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
ISSUERS = ("https://accounts.google.com", "accounts.google.com")
CALLBACK = "/api/2.0/auth/google/callback"
ATTEMPT_SECONDS = 600
MAX_WAITING = 10_000


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


class _Waiting:
    """Values that can be used for ten minutes. In memory: there is one server process."""

    def __init__(self) -> None:
        self.items: dict[str, tuple[float, dict]] = {}
        self.lock = threading.Lock()

    def add(self, value: dict) -> str:
        key, now = secrets.token_urlsafe(32), time.monotonic()
        with self.lock:
            self.items = {k: v for k, v in self.items.items() if v[0] > now}
            while len(self.items) >= MAX_WAITING:
                self.items.pop(next(iter(self.items)))
            self.items[key] = (now + ATTEMPT_SECONDS, value)
        return key

    def get(self, key: str, remove: bool) -> dict | None:
        with self.lock:
            found = self.items.pop(key, None) if remove else self.items.get(key)
        return found[1] if found and found[0] > time.monotonic() else None


class GoogleSignIn:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.attempts, self.tickets = _Waiting(), _Waiting()

    @property
    def redirect_uri(self) -> str:
        return self.settings.public_url + CALLBACK

    def start(self) -> tuple[str, str]:
        """(Google's address to go to, state to keep in a cookie of this browser)"""
        attempt = {"nonce": secrets.token_urlsafe(16), "verifier": secrets.token_urlsafe(48)}
        state = self.attempts.add(attempt)
        query = {
            "client_id": self.settings.google_client_id,
            "redirect_uri": self.redirect_uri,
            "response_type": "code",
            "scope": "openid email profile",
            "state": state,
            "nonce": attempt["nonce"],
            "code_challenge": _b64(hashlib.sha256(attempt["verifier"].encode()).digest()),
            "code_challenge_method": "S256",
            "prompt": "select_account",
        }
        return f"{AUTH_URL}?{urllib.parse.urlencode(query)}", state

    def finish(self, code: str, state: str, cookie: str) -> str:
        """Check what Google sent back. Returns a ticket for the address that Google has verified."""
        attempt = self.attempts.get(state, remove=True) if state else None
        if attempt is None or not secrets.compare_digest(state.encode(), cookie.encode()):
            raise Unauthenticated("This sign-in is too old or was started in another browser. Please try again")
        claims = self._claims(self._exchange(code, attempt["verifier"]))
        if claims.get("iss") not in ISSUERS or claims.get("aud") != self.settings.google_client_id:
            raise Unauthenticated("Google's answer is for another application")
        if claims.get("nonce") != attempt["nonce"] or float(claims.get("exp") or 0) < time.time():
            raise Unauthenticated("Google's answer is not valid any more. Please try again")
        if claims.get("email_verified") is not True or not claims.get("email"):
            raise Unauthenticated("Google has not verified this email address")
        return self.tickets.add({"email": claims["email"], "name": str(claims.get("name") or "")[:60]})

    def _exchange(self, code: str, verifier: str) -> str:
        form = {
            "code": code,
            "client_id": self.settings.google_client_id,
            "client_secret": self.settings.google_client_secret,
            "redirect_uri": self.redirect_uri,
            "grant_type": "authorization_code",
            "code_verifier": verifier,
        }
        request = urllib.request.Request(TOKEN_URL, urllib.parse.urlencode(form).encode())
        try:
            with urllib.request.urlopen(request, timeout=15) as r:
                return str(json.load(r)["id_token"])
        except urllib.error.HTTPError as e:
            raise Unauthenticated(f"Google refused the sign-in (HTTP {e.code}). Please try again") from None
        except (OSError, ValueError, KeyError):
            raise Unauthenticated("Google could not be reached. Please try again") from None

    @staticmethod
    def _claims(token: str) -> dict:
        try:
            part = token.split(".")[1]
            claims = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
        except (IndexError, ValueError):
            claims = None
        if not isinstance(claims, dict):
            raise Unauthenticated("Google's answer could not be read")
        return claims
