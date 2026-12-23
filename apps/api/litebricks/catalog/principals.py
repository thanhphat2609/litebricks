"""Users, groups and access tokens."""

from __future__ import annotations

import hashlib
import secrets
from datetime import UTC, datetime, timedelta

from ..errors import AlreadyExists, BadRequest, InvalidName, NotFound, PermissionDenied, Unauthenticated
from .models import ACCOUNT_USERS, Principal
from .names import norm_principal
from .permissions import Evaluator
from .store import INTEGRITY, utcnow


class Principals:
    TOKEN_PREFIX = "lbt_"

    def create_user(self, name: str, is_admin: bool = False, exist_ok: bool = False) -> Principal:
        return self._create_principal(name, "USER", is_admin, exist_ok)

    def create_group(self, name: str, exist_ok: bool = False) -> Principal:
        return self._create_principal(name, "GROUP", False, exist_ok)

    def _create_principal(self, name: str, kind: str, is_admin: bool, exist_ok: bool) -> Principal:
        n = norm_principal(name)
        if n == ACCOUNT_USERS:
            raise InvalidName(f"'{ACCOUNT_USERS}' is a reserved principal")
        try:
            self.store.execute(
                "INSERT INTO principals(name, kind, is_admin, created_at) VALUES (?,?,?,?)",
                (n, kind, int(is_admin), utcnow()),
            )
        except INTEGRITY:
            if not exist_ok:
                raise AlreadyExists(f"Principal '{n}' already exists") from None
        return self.get_principal(n)

    def add_group_member(self, group: str, member: str) -> None:
        g, m = norm_principal(group), norm_principal(member)
        row = self.store.query_one("SELECT kind FROM principals WHERE name=?", (g,))
        if row is None or row["kind"] != "GROUP":
            raise NotFound(f"Group '{g}' does not exist")
        if self.store.query_one("SELECT 1 FROM principals WHERE name=?", (m,)) is None:
            raise NotFound(f"Principal '{m}' does not exist")
        if g == m:
            raise BadRequest("A group cannot contain itself")
        self.store.execute("INSERT INTO group_members(group_name, member) VALUES (?,?) ON CONFLICT DO NOTHING", (g, m))

    def remove_group_member(self, group: str, member: str) -> None:
        g, m = norm_principal(group), norm_principal(member)
        if not self.store.execute("DELETE FROM group_members WHERE group_name=? AND member=?", (g, m)):
            raise NotFound(f"'{m}' is not in group '{g}'")

    def list_groups(self) -> dict[str, list[str]]:
        """Every group with its direct members."""
        groups = {
            r["name"]: [] for r in self.store.query("SELECT name FROM principals WHERE kind='GROUP' ORDER BY name")
        }
        for r in self.store.query("SELECT group_name, member FROM group_members ORDER BY member"):
            groups[r["group_name"]].append(r["member"])
        return groups

    def get_principal(self, name: str) -> Principal:
        n = norm_principal(name)
        row = self.store.query_one("SELECT name, is_admin FROM principals WHERE name=?", (n,))
        if row is None:
            raise NotFound(f"Principal '{n}' does not exist")
        # transitive group membership
        groups: set[str] = set()
        frontier = {n}
        while frontier:
            marks = ",".join("?" * len(frontier))
            rows = self.store.query(f"SELECT group_name FROM group_members WHERE member IN ({marks})", sorted(frontier))
            frontier = {r["group_name"] for r in rows} - groups
            groups |= frontier
        return Principal(name=n, is_admin=bool(row["is_admin"]), groups=frozenset(groups))

    def list_principals(self) -> list[dict]:
        return [
            dict(r) for r in self.store.query("SELECT name, kind, is_admin, created_at FROM principals ORDER BY name")
        ]

    def _principal_exists(self, name: str) -> str:
        n = norm_principal(name)
        if n != ACCOUNT_USERS and self.store.query_one("SELECT 1 FROM principals WHERE name=?", (n,)) is None:
            raise NotFound(f"Principal '{n}' does not exist")
        return n

    def authz(self, p: Principal) -> Evaluator:
        return Evaluator(self.store, p)

    @staticmethod
    def _hash_token(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    def create_token(
        self, actor: Principal, user: str, comment: str | None = None, lifetime_seconds: int | None = None
    ) -> str:
        """Mint a personal access token. Admins can mint for anyone; users only for themselves."""
        target = norm_principal(user)
        if not (actor.is_admin or actor.name == target):
            raise PermissionDenied("Only admins can create tokens for other users")
        row = self.store.query_one("SELECT kind FROM principals WHERE name=?", (target,))
        if row is None or row["kind"] != "USER":
            raise NotFound(f"User '{target}' does not exist")
        if lifetime_seconds is not None and lifetime_seconds <= 0:
            raise BadRequest("lifetime_seconds must be positive")
        token = self.TOKEN_PREFIX + secrets.token_urlsafe(32)
        expires = (
            (datetime.now(UTC) + timedelta(seconds=lifetime_seconds)).isoformat(timespec="seconds")
            if lifetime_seconds
            else None
        )
        self.store.execute(
            "INSERT INTO tokens(token_hash, principal, comment, created_at, expires_at) VALUES (?,?,?,?,?)",
            (self._hash_token(token), target, comment, utcnow(), expires),
        )
        self.store.audit(actor.name, "CREATE_TOKEN", target)
        return token  # shown once; only the hash is stored

    def authenticate(self, token: str | None) -> Principal:
        if not token or not token.startswith(self.TOKEN_PREFIX):
            raise Unauthenticated("Missing or malformed access token")
        row = self.store.query_one(
            "SELECT principal, expires_at FROM tokens WHERE token_hash=?", (self._hash_token(token),)
        )
        if row is None:
            raise Unauthenticated("Invalid access token")
        if row["expires_at"] and datetime.fromisoformat(row["expires_at"]) < datetime.now(UTC):
            raise Unauthenticated("Access token has expired")
        return self.get_principal(row["principal"])

    def list_tokens(self, actor: Principal) -> list[dict]:
        rows = self.store.query(
            "SELECT principal, comment, created_at, expires_at, substr(token_hash,1,8) AS id "
            "FROM tokens ORDER BY created_at DESC"
        )
        return [dict(r) for r in rows if actor.is_admin or r["principal"] == actor.name]

    def revoke_token(self, actor: Principal, token_id: str) -> None:
        row = self.store.query_one(
            "SELECT principal, token_hash FROM tokens WHERE substr(token_hash,1,8)=?", (token_id,)
        )
        if row is None:
            raise NotFound("Token does not exist")
        if not (actor.is_admin or row["principal"] == actor.name):
            raise PermissionDenied("Cannot revoke another user's token")
        self.store.execute("DELETE FROM tokens WHERE token_hash=?", (row["token_hash"],))
