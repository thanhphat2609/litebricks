"""People who sign in: one email address = one account; the display name becomes the storage name.

``LITEBRICKS_AUTH_MODE=google``: Google verifies the address (``google.py``).
``LITEBRICKS_AUTH_MODE=email``: a demo with **no verification that the person owns the address**, so anyone who types
the admin address becomes admin: use it only on a private demo (a private Codespace port, localhost).

Rules
* The configured admin email (default ``admin@gmail.com``) signs in as the ``admin`` user (admin pages).
* Any other allowed address is asked once "What should we call you?"; the answer is saved with the email, and later
  sign-ins with the same email recognise the user without asking.
* The storage name is the display name in lower case with spaces as underscores (``Thanh Phat`` -> ``thanh_phat``): it
  is the principal name, the workspace folder ``Users/thanh_phat`` and therefore the blob path. Names must be unique: if
  another account already uses the name (``Thanh Phat`` and ``thanh  phat`` are the same name) the user is told to
  choose another one.
* The first sign-in also creates the user's own database, a catalog with that name (see ``personal.py``).
"""

from __future__ import annotations

import re
import unicodedata

from ..errors import BadRequest, LiteBricksError, NotFound, PermissionDenied, Unauthenticated
from .google import GoogleSignIn
from .models import Principal
from .store import INTEGRITY, utcnow

SESSION_SECONDS = 12 * 3600
RESERVED_NAMES = {
    "admin",
    "system",
    "root",
    "users",
    "user",
    "public",
    "default",
    "account_users",
    "everyone",
    "anonymous",
}
_EMAIL_RE = re.compile(r"^[a-z0-9._%+\-]+@[a-z0-9\-]+(\.[a-z0-9\-]+)*\.[a-z]{2,}$")

DDL = """
CREATE TABLE IF NOT EXISTS user_profiles (
    email         TEXT PRIMARY KEY,
    principal     TEXT NOT NULL UNIQUE REFERENCES principals(name) ON DELETE CASCADE,
    display_name  TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    last_login_at TEXT
);
"""


class NameTaken(LiteBricksError):
    status_code = 409
    error_code = "NAME_TAKEN"


class RateLimited(LiteBricksError):
    status_code = 429
    error_code = "RATE_LIMITED"


def canonical_email(email: str, allowed_domains: tuple[str, ...] = ()) -> str:
    """Lower-case the address and fold Gmail aliases (dots and +tags are ignored by Gmail) into one identity."""
    e = (email or "").strip().lower()
    if len(e) > 254 or not _EMAIL_RE.match(e):
        raise BadRequest("Please enter a valid email address")
    local, domain = e.rsplit("@", 1)
    if domain == "googlemail.com":
        domain = "gmail.com"
    if domain == "gmail.com":
        local = local.split("+", 1)[0].replace(".", "")
        if not local:
            raise BadRequest("Please enter a valid email address")
    if allowed_domains and domain not in allowed_domains:
        raise BadRequest(f"Sign-in is limited to these email domains: {', '.join(allowed_domains)}")
    return f"{local}@{domain}"


def slugify_name(name: str) -> str:
    """'Thanh Phat' -> 'thanh_phat'; accents are removed ('Nguyễn Thành' -> 'nguyen_thanh')."""
    s = unicodedata.normalize("NFKD", (name or "").strip())
    s = "".join(c for c in s if not unicodedata.combining(c)).replace("đ", "d").replace("Đ", "D")
    s = re.sub(r"[\s\-]+", "_", s.lower())
    s = re.sub(r"[^a-z0-9_]", "", s)
    s = re.sub(r"_+", "_", s).strip("_")
    if not (2 <= len(s) <= 40) or not s[0].isalpha():
        raise BadRequest("Please use 2-40 characters made of letters, numbers and spaces, starting with a letter")
    return s


class AccountService:
    def __init__(self, rt):
        self.rt = rt
        self.store = rt.store
        self.settings = rt.settings
        self.store.register_ddl(DDL)
        self.google = GoogleSignIn(rt.settings)
        self._hits: dict[str, list[float]] = {}

    def throttle(self, key: str, limit: int = 30, window: float = 60.0) -> None:
        """Slow down hammering of the unauthenticated sign-in endpoint (per client address)."""
        import time

        now = time.monotonic()
        hits = [t for t in self._hits.get(key, []) if now - t < window]
        if len(hits) >= limit:
            raise RateLimited("Too many sign-in attempts; please wait a minute")
        hits.append(now)
        self._hits[key] = hits

    def _canon(self, email: str) -> str:
        """The address as one identity, when it may sign in. The admin always may."""
        s, canon = self.settings, canonical_email(email)
        known = {canonical_email(e) for e in (s.admin_email, *s.allowed_emails)}
        if canon in known or canon.rsplit("@", 1)[1] in s.allowed_email_domains:
            return canon
        if s.auth_mode == "google":
            raise PermissionDenied(f"{canon} may not sign in here. Ask the admin to add it")
        raise BadRequest(f"Sign-in is limited to these email domains: {', '.join(s.allowed_email_domains)}")

    def profile(self, principal_name: str) -> dict | None:
        row = self.store.query_one("SELECT email, display_name FROM user_profiles WHERE principal=?", (principal_name,))
        return dict(row) if row else None

    def _session(self, principal: str, display: str, email: str, is_new: bool) -> dict:
        p = self.rt.catalog.get_principal(principal)
        token = self.rt.catalog.create_token(
            Principal.system(), principal, "web session", lifetime_seconds=SESSION_SECONDS
        )
        self.rt.workspace.ensure_home(p)  # Users/<name>/ exists (in blob when blob storage is on)
        database = self.rt.databases.ensure(p)
        self.store.execute("UPDATE user_profiles SET last_login_at=? WHERE email=?", (utcnow(), email))
        return {
            "status": "OK",
            "token": token,
            "is_new": is_new,
            "user": {
                "name": principal,
                "display_name": display,
                "email": email,
                "is_admin": p.is_admin,
                "database": database,
            },
        }

    def login(self, email: str, name: str | None = None) -> dict:
        """Demo sign-in: believes the address."""
        if self.settings.auth_mode != "email":
            raise NotFound("Email sign-in is not enabled on this server")
        return self._sign_in(email, name)

    def google_login(self, ticket: str, name: str | None = None) -> dict:
        """The last step of Google Sign-In: ``ticket`` stands for an address that Google has verified."""
        who = self.google.tickets.get(ticket, remove=False)
        if who is None:
            raise Unauthenticated("This sign-in is too old. Please try again")
        result = self._sign_in(who["email"], name)
        if result["status"] == "OK":
            self.google.tickets.get(ticket, remove=True)
            return result
        return {**result, "suggested_name": who["name"]}

    def _sign_in(self, email: str, name: str | None) -> dict:
        """Sign in (or register). Returns ``{"status": "NEEDS_NAME"}`` when the email is new and no name was given."""
        canon = self._canon(email)
        admin_canon = canonical_email(self.settings.admin_email)
        if canon == admin_canon:
            self.rt.catalog.create_user("admin", is_admin=True, exist_ok=True)
            self.store.execute(
                "INSERT INTO user_profiles(email, principal, display_name, created_at) VALUES (?,?,?,?)"
                " ON CONFLICT DO NOTHING",
                (canon, "admin", "Admin", utcnow()),
            )
            self.store.audit("admin", "SIGN_IN", "admin")
            return self._session("admin", "Admin", canon, False)

        row = self.store.query_one("SELECT principal, display_name FROM user_profiles WHERE email=?", (canon,))
        if row:
            self.store.audit(row["principal"], "SIGN_IN", row["principal"])
            return self._session(row["principal"], row["display_name"], canon, False)

        if not (name or "").strip():
            return {"status": "NEEDS_NAME", "email": canon}
        display = " ".join(name.split())[:60]
        slug = slugify_name(display)
        if slug in RESERVED_NAMES:
            raise NameTaken(f"The name '{display}' is reserved. Please choose another name.")
        try:
            with self.store.tx() as c:
                if c.execute("SELECT 1 FROM principals WHERE name=?", (slug,)).fetchone():
                    raise NameTaken(
                        f"The name '{display}' is already used by another account. Please choose another name."
                    )
                c.execute(
                    "INSERT INTO principals(name, kind, is_admin, created_at) VALUES (?, 'USER', 0, ?)",
                    (slug, utcnow()),
                )
                c.execute(
                    "INSERT INTO user_profiles(email, principal, display_name, created_at) VALUES (?,?,?,?)",
                    (canon, slug, display, utcnow()),
                )
        except INTEGRITY:
            raise NameTaken(
                f"The name '{display}' is already used by another account. Please choose another name."
            ) from None
        self.store.audit(slug, "REGISTER", slug, detail={"display_name": display})
        return self._session(slug, display, canon, True)
