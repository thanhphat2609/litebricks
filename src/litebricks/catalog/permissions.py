"""Privilege model (Unity-Catalog style).

Rules
-----
* Securables form a hierarchy:  METASTORE > CATALOG > SCHEMA > (TABLE | VOLUME); METASTORE > CONNECTION.
* A grant on a parent is inherited by every descendant (``GRANT SELECT ON CATALOG c`` => all tables in c).
* ``ALL PRIVILEGES`` expands to every privilege valid on the securable it is granted on.
* To touch a table you need ``USE CATALOG`` on its catalog, ``USE SCHEMA`` on its schema AND the object
  privilege (``SELECT`` / ``MODIFY``). Usage privileges are checked at their own level, so owning a child
  does not bypass a missing ``USE CATALOG``.
* LiteBricks rule (documented, simpler than UC): the owner of an object, or of any ancestor, holds every
  privilege on that object. Admins bypass all checks.
"""
from __future__ import annotations

import re

from ..errors import BadRequest, PermissionDenied
from .models import Principal
from .store import Metastore

ALL_PRIVILEGES = "ALL PRIVILEGES"
METASTORE_NAME = "metastore"

VALID_PRIVILEGES: dict[str, set[str]] = {
    "METASTORE": {"CREATE CATALOG", "CREATE CONNECTION"},
    "CONNECTION": {"USE CONNECTION", ALL_PRIVILEGES},
    "CATALOG": {"USE CATALOG", "CREATE SCHEMA", "USE SCHEMA", "CREATE TABLE", "CREATE VOLUME",
                "SELECT", "MODIFY", "READ VOLUME", "WRITE VOLUME", ALL_PRIVILEGES},
    "SCHEMA": {"USE SCHEMA", "CREATE TABLE", "CREATE VOLUME", "SELECT", "MODIFY",
               "READ VOLUME", "WRITE VOLUME", ALL_PRIVILEGES},
    "TABLE": {"SELECT", "MODIFY", ALL_PRIVILEGES},
    "VOLUME": {"READ VOLUME", "WRITE VOLUME", ALL_PRIVILEGES},
}

_OWNER_SQL = {
    "CATALOG": "SELECT name AS k, owner FROM catalogs",
    "SCHEMA": "SELECT catalog || '.' || name AS k, owner FROM schemas",
    "TABLE": "SELECT catalog || '.' || schema_name || '.' || name AS k, owner FROM tables",
    "VOLUME": "SELECT catalog || '.' || schema_name || '.' || name AS k, owner FROM volumes",
    "CONNECTION": "SELECT name AS k, owner FROM connections",
}


def normalize_privilege(value: str) -> str:
    return re.sub(r"\s+", " ", value.strip().upper())


def chain(stype: str, name: str) -> list[tuple[str, str]]:
    """The securable followed by its ancestors, ending in the metastore."""
    parts = name.split(".")
    out: list[tuple[str, str]] = [(stype, name)]
    if stype in ("TABLE", "VOLUME"):
        out.append(("SCHEMA", ".".join(parts[:2])))
    if stype in ("TABLE", "VOLUME", "SCHEMA"):
        out.append(("CATALOG", parts[0]))
    if stype != "METASTORE":
        out.append(("METASTORE", METASTORE_NAME))
    return out


class Evaluator:
    """Privilege checks for one principal. Loads that principal's grants once."""

    def __init__(self, store: Metastore, principal: Principal):
        self.store = store
        self.p = principal
        self._grants: dict[tuple[str, str], set[str]] | None = None
        self._owners: dict[str, dict[str, str]] = {}

    # -- data loading ---------------------------------------------------------
    @property
    def grants(self) -> dict[tuple[str, str], set[str]]:
        if self._grants is None:
            names = sorted(self.p.names)
            marks = ",".join("?" * len(names))
            rows = self.store.query(
                f"SELECT securable_type, securable_name, privilege FROM grants WHERE principal IN ({marks})",
                names,
            )
            g: dict[tuple[str, str], set[str]] = {}
            for r in rows:
                g.setdefault((r["securable_type"], r["securable_name"]), set()).add(r["privilege"])
            self._grants = g
        return self._grants

    def owner_of(self, stype: str, name: str) -> str | None:
        if stype not in self._owners:
            self._owners[stype] = {r["k"]: r["owner"] for r in self.store.query(_OWNER_SQL[stype])}
        return self._owners[stype].get(name)

    # -- checks ---------------------------------------------------------------
    def owns_chain(self, stype: str, name: str) -> bool:
        """True if the principal owns the securable or any ancestor."""
        for t, n in chain(stype, name):
            if t == "METASTORE":
                continue
            owner = self.owner_of(t, n)
            if owner is not None and owner in self.p.names:
                return True
        return False

    def has(self, privilege: str, stype: str, name: str) -> bool:
        privilege = normalize_privilege(privilege)
        if self.p.is_admin:
            return True
        if self.owns_chain(stype, name):
            return True
        for key in chain(stype, name):
            privs = self.grants.get(key)
            if privs and (privilege in privs or ALL_PRIVILEGES in privs):
                return True
        return False

    def can_manage(self, stype: str, name: str) -> bool:
        """May grant/revoke/alter ownership: admin or owner of the object or an ancestor."""
        return self.p.is_admin or self.owns_chain(stype, name)

    # -- composite gates ------------------------------------------------------
    def can_use_catalog(self, catalog: str) -> bool:
        return self.has("USE CATALOG", "CATALOG", catalog)

    def can_use_schema(self, catalog: str, schema: str) -> bool:
        return self.can_use_catalog(catalog) and self.has("USE SCHEMA", "SCHEMA", f"{catalog}.{schema}")

    def can_access(self, privilege: str, stype: str, full_name: str) -> bool:
        parts = full_name.split(".")
        return self.can_use_schema(parts[0], parts[1]) and self.has(privilege, stype, full_name)

    # -- raising variants -----------------------------------------------------
    def require(self, privilege: str, stype: str, name: str) -> None:
        if not self.has(privilege, stype, name):
            raise PermissionDenied(
                f"User '{self.p.name}' does not have {normalize_privilege(privilege)} on {stype.lower()} '{name}'"
            )

    def require_manage(self, stype: str, name: str) -> None:
        if not self.can_manage(stype, name):
            raise PermissionDenied(
                f"User '{self.p.name}' is not an owner of {stype.lower()} '{name}' and cannot manage its privileges"
            )

    def require_usage(self, catalog: str, schema: str | None = None) -> None:
        self.require("USE CATALOG", "CATALOG", catalog)
        if schema is not None:
            self.require("USE SCHEMA", "SCHEMA", f"{catalog}.{schema}")

    def require_access(self, privilege: str, stype: str, full_name: str) -> None:
        parts = full_name.split(".")
        self.require_usage(parts[0], parts[1])
        self.require(privilege, stype, full_name)


def validate_grant(stype: str, privilege: str) -> str:
    priv = normalize_privilege(privilege)
    if stype not in VALID_PRIVILEGES:
        raise BadRequest(f"Unknown securable type '{stype}'")
    if priv not in VALID_PRIVILEGES[stype]:
        raise BadRequest(
            f"Privilege '{priv}' cannot be granted on {stype.lower()}; "
            f"valid: {', '.join(sorted(VALID_PRIVILEGES[stype]))}"
        )
    return priv
