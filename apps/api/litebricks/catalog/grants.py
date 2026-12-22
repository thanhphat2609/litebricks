"""Who may do what: grants, sharing and owners."""

from __future__ import annotations

from ..config import norm_ident
from ..errors import BadRequest, NotFound
from .models import ACCOUNT_USERS, GrantInfo, Principal
from .names import norm_principal, split_name
from .permissions import METASTORE_NAME, validate_grant
from .store import utcnow


class Grants:
    def grant(self, p: Principal, stype: str, name: str, principal: str, privileges: list[str]) -> None:
        stype, fn = self._securable(stype, name)
        self.authz(p).require_manage(stype, fn)
        grantee = self._principal_exists(principal)
        privs = [validate_grant(stype, x) for x in privileges]
        now = utcnow()
        with self.store.tx() as conn:
            conn.executemany(
                "INSERT INTO grants(securable_type, securable_name, principal, privilege,"
                " granted_by, granted_at) VALUES (?,?,?,?,?,?) ON CONFLICT DO NOTHING",
                [(stype, fn, grantee, x, p.name, now) for x in privs],
            )
        self.store.audit(p.name, "GRANT", fn, detail={"to": grantee, "privileges": privs})

    def share(self, p: Principal, stype: str, name: str, principal: str, write: bool = False) -> list[GrantInfo]:
        """Let someone read (or also change) a catalog, schema, table or volume: grants everything that needs in one
        step.
        """
        stype, fn = self._securable(stype, name)
        parts = fn.split(".")
        data = {"TABLE": ["SELECT"] + ["MODIFY"] * write, "VOLUME": ["READ VOLUME"] + ["WRITE VOLUME"] * write}
        both = data["TABLE"] + data["VOLUME"] + ["CREATE TABLE", "CREATE VOLUME"] * write
        steps = {
            "CATALOG": [("CATALOG", fn, ["USE CATALOG", "USE SCHEMA", *both])],
            "SCHEMA": [("CATALOG", parts[0], ["USE CATALOG"]), ("SCHEMA", fn, ["USE SCHEMA", *both])],
        }
        if stype in data:
            steps[stype] = [
                ("CATALOG", parts[0], ["USE CATALOG"]),
                ("SCHEMA", ".".join(parts[:2]), ["USE SCHEMA"]),
                (stype, fn, data[stype]),
            ]
        if stype not in steps:
            raise BadRequest("Only catalogs, schemas, tables and volumes can be shared")
        grantee = self.get_principal(principal) if norm_principal(principal) != ACCOUNT_USERS else None
        if grantee and grantee.name == p.name:
            raise BadRequest("You already have access to your own data")
        for t, n, _ in steps[stype]:  # check all first, so a refusal leaves nothing half shared
            self.authz(p).require_manage(t, n)
        for t, n, privileges in steps[stype]:
            self.grant(p, t, n, principal, privileges)
        return self.list_grants(p, stype, fn)

    def revoke(self, p: Principal, stype: str, name: str, principal: str, privileges: list[str]) -> None:
        stype, fn = self._securable(stype, name)
        self.authz(p).require_manage(stype, fn)
        grantee = norm_principal(principal)
        privs = [validate_grant(stype, x) for x in privileges]
        with self.store.tx() as conn:
            conn.executemany(
                "DELETE FROM grants WHERE securable_type=? AND securable_name=? AND principal=? AND privilege=?",
                [(stype, fn, grantee, x) for x in privs],
            )
        self.store.audit(p.name, "REVOKE", fn, detail={"from": grantee, "privileges": privs})

    def list_grants(self, p: Principal, stype: str, name: str) -> list[GrantInfo]:
        stype, fn = self._securable(stype, name)
        ev = self.authz(p)
        rows = self.store.query(
            "SELECT * FROM grants WHERE securable_type=? AND securable_name=? ORDER BY principal, privilege",
            (stype, fn),
        )
        if not ev.can_manage(stype, fn):
            mine = p.names
            rows = [r for r in rows if r["principal"] in mine]
        return [GrantInfo(**dict(r)) for r in rows]

    def set_owner(self, p: Principal, stype: str, name: str, new_owner: str) -> None:
        stype, fn = self._securable(stype, name)
        self.authz(p).require_manage(stype, fn)
        owner = self._principal_exists(new_owner)
        table = {
            "CATALOG": ("catalogs", "name = ?"),
            "SCHEMA": ("schemas", "catalog = ? AND name = ?"),
            "CONNECTION": ("connections", "name = ?"),
            "TABLE": ("tables", "catalog = ? AND schema_name = ? AND name = ?"),
            "VOLUME": ("volumes", "catalog = ? AND schema_name = ? AND name = ?"),
        }.get(stype)
        if table is None:
            raise BadRequest("The metastore has no owner")
        self._update(table[0], table[1], tuple(fn.split(".")), None, owner)
        self.store.audit(p.name, "SET_OWNER", fn, detail={"owner": owner})

    def _connection_exists(self, name: str) -> None:
        if self.store.query_one("SELECT 1 FROM connections WHERE name=?", (name,)) is None:
            raise NotFound(f"Connection '{name}' does not exist")

    def _securable(self, stype: str, name: str) -> tuple[str, str]:
        stype = stype.strip().upper()
        if stype == "METASTORE":
            return stype, METASTORE_NAME
        parts = {"CATALOG": 1, "SCHEMA": 2, "TABLE": 3, "VOLUME": 3, "CONNECTION": 1}.get(stype)
        if parts is None:
            raise BadRequest(f"Unknown securable type '{stype}'")
        segs = split_name(name, parts, stype.lower()) if parts > 1 else [norm_ident(name, "catalog name")]
        fn = ".".join(segs)
        exists = {
            "CATALOG": lambda: self._catalog(segs[0]),
            "SCHEMA": lambda: self._schema(*segs),
            "TABLE": lambda: self._table(*segs),
            "VOLUME": lambda: self._volume(*segs),
            "CONNECTION": lambda: self._connection_exists(segs[0]),
        }[stype]
        exists()
        return stype, fn

    def drop_grants(self, stype: str, full_name: str) -> None:
        self._drop_grants(stype, full_name)

    def _drop_grants(self, stype: str, full_name: str) -> None:
        prefix = full_name + "."
        self.store.execute(
            "DELETE FROM grants WHERE (securable_type=? AND securable_name=?) OR substr(securable_name, 1, ?) = ?",
            (stype, full_name, len(prefix), prefix),
        )
