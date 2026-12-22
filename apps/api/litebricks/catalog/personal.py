"""Everyone's own database: a catalog named after the user, with the schemas ``raw``, ``silver`` and ``gold``.

It is made at the first sign-in, without an admin. The user owns it, so they can create tables in it and share them, and
nobody else (except admins) sees it. Admins use ``main``.
"""

from __future__ import annotations

import re

import duckdb

from .models import Principal
from .service import CatalogService
from .store import utcnow

SCHEMAS = ("raw", "silver", "gold")
ADMIN_DATABASE = "main"
_TAKEN_BY_DUCKDB = {"memory", "temp", "system", "main", "information_schema", "pg_catalog"}


class PersonalDatabases:
    def __init__(self, catalog: CatalogService):
        self.catalog = catalog
        self.store = catalog.store
        self.store.ensure_columns("principals", {"home_catalog": "TEXT"})

    def ensure(self, p: Principal) -> str:
        """The name of the user's database; creates it when it does not exist."""
        if p.is_admin:
            return ADMIN_DATABASE
        name = self._name(p)
        if name:
            return name
        with self.store.tx() as c:  # one writer at a time: two tabs signing in together make one database
            name = c.execute("SELECT home_catalog n FROM principals WHERE name=?", (p.name,)).fetchone()["n"]
            owners = {r["name"]: r["owner"] for r in c.execute("SELECT name, owner FROM catalogs")}
            if name is None or owners.get(name, p.name) != p.name:
                name = self._pick_name(p.name, owners)
            if name in owners:  # another request was faster, or the user made this catalog earlier
                c.execute("UPDATE principals SET home_catalog=? WHERE name=?", (name, p.name))
                return name
            now = utcnow()
            c.execute(
                "INSERT INTO catalogs(name, owner, comment, created_at, updated_at) VALUES (?,?,?,?,?)",
                (name, p.name, f"Database of {p.name}", now, now),
            )
            c.executemany(
                "INSERT INTO schemas(catalog, name, owner, comment, created_at, updated_at) VALUES (?,?,?,?,?,?)",
                [(name, s, p.name, None, now, now) for s in SCHEMAS],
            )
            c.execute("UPDATE principals SET home_catalog=? WHERE name=?", (name, p.name))
        for s in SCHEMAS:
            (self.catalog.settings.catalogs_dir / name / s).mkdir(parents=True, exist_ok=True)
        self.store.audit(p.name, "CREATE_CATALOG", name, detail={"personal": True})
        return name

    def _name(self, p: Principal) -> str | None:
        """Known and still there. A database that was given to someone else is no longer this user's."""
        row = self.store.query_one(
            "SELECT c.name FROM principals u JOIN catalogs c ON c.name=u.home_catalog"
            " WHERE u.name=? AND c.owner=u.name",
            (p.name,),
        )
        return row["name"] if row else None

    @staticmethod
    def _pick_name(user: str, owners: dict[str, str]) -> str:
        """The user's name as an identifier; ``_2``, ``_3``, ... when it is taken, and ``_db`` when it is an SQL
        keyword.
        """
        base = re.sub(r"[^a-z0-9_]+", "_", user.split("@")[0]).strip("_")[:60] or "user"
        if base[0].isdigit():
            base = f"u_{base}"
        with duckdb.connect() as con:
            reserved = {
                r[0]
                for r in con.execute(
                    "SELECT keyword_name FROM duckdb_keywords() WHERE keyword_category <> 'unreserved'"
                ).fetchall()
            }
        if base in reserved | _TAKEN_BY_DUCKDB:
            base = f"{base}_db"
        name, n = base, 1
        while owners.get(name, user) != user:
            n += 1
            name = f"{base}_{n}"
        return name
