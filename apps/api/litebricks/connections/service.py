"""Connection objects in the catalog: privileges, encrypted secrets, audit.

Layout of a row: non-secret ``options`` as JSON (host, port, database, user, ...) and the password in
``secret`` encrypted with a Fernet key kept in ``<home>/secret.key``. API responses never contain the password.
"""

from __future__ import annotations

import json
import re
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..catalog.models import Principal
from ..catalog.store import INTEGRITY, utcnow
from ..config import norm_ident
from ..errors import AlreadyExists, BadRequest, Conflict, NotFound, PermissionDenied
from .client import TYPE_INFO, ConnConfig, ConnectionHandle

if TYPE_CHECKING:
    from ..runtime import Runtime

_HOST_RE = re.compile(r"^[A-Za-z0-9._\-:\[\]]{1,253}$")
_BOOL_EXTRAS = {"encrypt", "trust_server_certificate"}
_SSLMODES = {"disable", "allow", "prefer", "require", "verify-ca", "verify-full"}


class SecretBox:
    """Fernet encryption with a key file created on first use."""

    def __init__(self, key_path: Path, has_secrets, shared: bool = False):
        self.shared = shared
        self.key_path = key_path
        self._has_secrets = has_secrets
        self._f = None

    def _fernet(self):
        if self._f is None:
            from cryptography.fernet import Fernet

            if not self.key_path.exists():
                if self._has_secrets():
                    raise Conflict(
                        f"Encryption key {self.key_path} is missing but encrypted secrets exist; "
                        "restore the key from backup (secrets cannot be recovered without it)"
                    )
                if self.shared:  # a new key here would not be known to the other machines
                    raise Conflict(f"The file with the encryption key does not exist: {self.key_path}")
                self.key_path.write_bytes(Fernet.generate_key())
                with suppress(OSError):
                    self.key_path.chmod(0o600)
            self._f = Fernet(self.key_path.read_bytes())
        return self._f

    def encrypt(self, value: str) -> str:
        return self._fernet().encrypt(value.encode()).decode()

    def decrypt(self, token: str) -> str:
        from cryptography.fernet import InvalidToken

        try:
            return self._fernet().decrypt(token.encode()).decode()
        except InvalidToken:
            raise Conflict("Cannot decrypt the stored secret: the encryption key does not match") from None


class ConnectionService:
    def __init__(self, rt: Runtime):
        self.rt = rt
        self.store = rt.store
        self.catalog = rt.catalog
        self.box = SecretBox(
            rt.settings.secret_key_path,
            lambda: self.store.query_one("SELECT 1 FROM connections WHERE secret IS NOT NULL") is not None,
            shared=bool(rt.settings.secret_key_file),
        )

    # ------------------------------------------------------------------ validation
    @staticmethod
    def _clean_options(ctype: str, opts: dict[str, Any]) -> dict[str, Any]:
        if ctype not in TYPE_INFO:
            raise BadRequest(f"Unknown connection type '{ctype}'. Supported: {', '.join(TYPE_INFO)}")
        o = {k.lower(): v for k, v in (opts or {}).items()}
        allowed = {"host", "port", "database", "user", "path", *TYPE_INFO[ctype]["extras"]}
        unknown = sorted(set(o) - allowed)
        if unknown:
            raise BadRequest(f"Unknown option(s) {unknown} for {ctype}; allowed: {sorted(allowed)}")
        out: dict[str, Any] = {}
        if ctype == "sqlite":
            if not o.get("path"):
                raise BadRequest("sqlite connections need a 'path'")
            out["path"] = str(Path(str(o["path"])).expanduser().resolve())
            return out
        host = str(o.get("host") or "").strip()
        if not _HOST_RE.match(host):
            raise BadRequest("A valid 'host' is required (letters, digits, '.', '-', ':' only)")
        out["host"] = host
        try:
            port = int(o.get("port") or TYPE_INFO[ctype]["port"])
        except (TypeError, ValueError):
            raise BadRequest("port must be a number") from None
        if not 1 <= port <= 65535:
            raise BadRequest("port must be between 1 and 65535")
        out["port"] = port
        db = str(o.get("database") or "").strip()
        if not db or len(db) > 128 or any(ord(c) < 32 for c in db):
            raise BadRequest("A 'database' name is required")
        out["database"] = db
        user = str(o.get("user") or "").strip()
        if not user or len(user) > 128 or any(ord(c) < 32 for c in user):
            raise BadRequest("A 'user' is required")
        out["user"] = user
        for k in TYPE_INFO[ctype]["extras"]:
            if k in o and o[k] not in (None, ""):
                if k in _BOOL_EXTRAS:
                    out[k] = o[k] if isinstance(o[k], bool) else str(o[k]).lower() in ("1", "true", "yes", "on")
                elif k == "sslmode":
                    if str(o[k]) not in _SSLMODES:
                        raise BadRequest(f"sslmode must be one of {sorted(_SSLMODES)}")
                    out[k] = str(o[k])
        return out

    @classmethod
    def adhoc(
        cls,
        ctype: str,
        host: str,
        user: str,
        password: str | None,
        database: str,
        port: int | None = None,
        **extras: Any,
    ) -> ConnectionHandle:
        """A handle built from literal credentials (not stored, no privilege needed)."""
        o = cls._clean_options(
            ctype,
            {
                "host": host,
                "user": user,
                "database": database,
                "port": port,
                **{k: v for k, v in extras.items() if v is not None},
            },
        )
        return ConnectionHandle(
            ConnConfig(
                type=ctype,
                host=o["host"],
                port=o["port"],
                database=o["database"],
                user=o["user"],
                password=password or None,
                extras={k: v for k, v in o.items() if k in ("encrypt", "trust_server_certificate", "sslmode")},
            )
        )

    # ------------------------------------------------------------------ rows
    def _row(self, name: str) -> Any:
        row = self.store.query_one("SELECT * FROM connections WHERE name=?", (name,))
        if row is None:
            raise NotFound(f"Connection '{name}' does not exist")
        return row

    @staticmethod
    def _public(row: Any) -> dict:
        return {
            "name": row["name"],
            "connection_type": row["connection_type"],
            "options": json.loads(row["options"]),
            "password_set": bool(row["secret"]),
            "owner": row["owner"],
            "comment": row["comment"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    # ------------------------------------------------------------------ CRUD
    def create(
        self,
        p: Principal,
        name: str,
        connection_type: str,
        options: dict,
        password: str | None = None,
        comment: str | None = None,
        if_not_exists: bool = False,
    ) -> dict:
        n = norm_ident(name, "connection name")
        self.catalog.authz(p).require("CREATE CONNECTION", "METASTORE", "metastore")
        ctype = (connection_type or "").lower()
        if ctype == "sqlite" and not p.is_admin:
            raise PermissionDenied("Only admins can create sqlite connections (they point at server files)")
        opts = self._clean_options(ctype, options)
        secret = self.box.encrypt(password) if password else None
        now = utcnow()
        try:
            self.store.execute(
                "INSERT INTO connections(name, connection_type, options, secret, owner, comment, created_at,"
                " updated_at) VALUES (?,?,?,?,?,?,?,?)",
                (n, ctype, json.dumps(opts), secret, p.name, comment, now, now),
            )
        except INTEGRITY:
            if if_not_exists:
                return self._public(self._row(n))
            raise AlreadyExists(f"Connection '{n}' already exists") from None
        self.store.audit(p.name, "CREATE_CONNECTION", n, detail={"type": ctype, "host": opts.get("host")})
        return self._public(self._row(n))

    def get(self, p: Principal, name: str) -> dict:
        n = norm_ident(name, "connection name")
        self.catalog.authz(p).require("USE CONNECTION", "CONNECTION", n)
        return self._public(self._row(n))

    def list(self, p: Principal) -> list[dict]:
        ev = self.catalog.authz(p)
        return [
            self._public(r)
            for r in self.store.query("SELECT * FROM connections ORDER BY name")
            if ev.has("USE CONNECTION", "CONNECTION", r["name"])
        ]

    def update(
        self,
        p: Principal,
        name: str,
        options: dict | None = None,
        password: str | None = None,
        comment: str | None = None,
        owner: str | None = None,
    ) -> dict:
        n = norm_ident(name, "connection name")
        self.catalog.authz(p).require_manage("CONNECTION", n)
        row = self._row(n)
        sets, vals = ["updated_at=?"], [utcnow()]
        if options is not None:
            merged = {**json.loads(row["options"]), **{k.lower(): v for k, v in options.items()}}
            sets.append("options=?")
            vals.append(json.dumps(self._clean_options(row["connection_type"], merged)))
        if password is not None:
            sets.append("secret=?")
            vals.append(self.box.encrypt(password) if password else None)
        if comment is not None:
            sets.append("comment=?")
            vals.append(comment)
        if owner is not None:
            sets.append("owner=?")
            vals.append(self.catalog._principal_exists(owner))
        self.store.execute(f"UPDATE connections SET {', '.join(sets)} WHERE name=?", (*vals, n))
        self.store.audit(
            p.name,
            "UPDATE_CONNECTION",
            n,
            detail={
                "fields": [
                    k
                    for k, v in (("options", options), ("password", password), ("comment", comment), ("owner", owner))
                    if v is not None
                ]
            },
        )
        return self._public(self._row(n))

    def delete(self, p: Principal, name: str) -> None:
        n = norm_ident(name, "connection name")
        self.catalog.authz(p).require_manage("CONNECTION", n)
        self._row(n)
        self.store.execute("DELETE FROM connections WHERE name=?", (n,))
        self.catalog.drop_grants("CONNECTION", n)
        self.store.audit(p.name, "DELETE_CONNECTION", n)

    # ------------------------------------------------------------------ use
    def open(self, p: Principal, name: str) -> ConnectionHandle:
        """Resolve a stored connection into a handle. Needs USE CONNECTION; the use is audited."""
        n = norm_ident(name, "connection name")
        self.catalog.authz(p).require("USE CONNECTION", "CONNECTION", n)
        row = self._row(n)
        o = json.loads(row["options"])
        cfg = ConnConfig(
            type=row["connection_type"],
            host=o.get("host"),
            port=o.get("port"),
            database=o.get("database"),
            user=o.get("user"),
            path=o.get("path"),
            password=self.box.decrypt(row["secret"]) if row["secret"] else None,
            extras={k: v for k, v in o.items() if k in ("encrypt", "trust_server_certificate", "sslmode")},
        )
        self.store.audit(p.name, "USE_CONNECTION", n)
        return ConnectionHandle(cfg, n)

    def test(self, p: Principal, name: str) -> dict:
        return self.open(p, name).test()
