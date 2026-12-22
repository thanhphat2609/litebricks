"""Unity-Catalog-style metadata service (catalogs, schemas, tables, volumes, grants, lineage, audit).

This layer owns *metadata and permissions only*. Reading/writing table data lives in
``litebricks.engine.tables``; it calls back into here for checks and registration.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from ..config import Settings, is_within
from ..errors import PermissionDenied
from .containers import Containers
from .grants import Grants
from .models import Principal
from .principals import Principals
from .store import Metastore, utcnow
from .tables import Tables
from .volumes import Volumes


class CatalogService(Principals, Containers, Tables, Volumes, Grants):
    def __init__(self, settings: Settings, store: Metastore):
        self.settings = settings
        self.store = store

    def get_lineage(self, p: Principal, full_name: str) -> dict:
        info = self.get_table(p, full_name)
        ev = self.authz(p)
        fn = info.full_name

        def visible(name: str) -> bool:
            try:
                if name.startswith("connection:"):  # an external database a job read from
                    return ev.has("USE CONNECTION", "CONNECTION", name[len("connection:") :])
                if name.startswith("volume:"):  # files in a volume
                    return ev.can_access("READ VOLUME", "VOLUME", name[len("volume:") :])
                return ev.can_access("SELECT", "TABLE", name)
            except Exception:
                return False

        def edges(this: str, other: str) -> list[dict]:
            """The other side of every edge, with the notebook cell that wrote it last (if this user may open that
            notebook).
            """
            rows = self.store.query(
                f"SELECT {other} AS name, entity_type, path, cell FROM lineage WHERE id IN"
                f" (SELECT MAX(id) FROM lineage WHERE {this}=? AND {other} != '' GROUP BY {other}, entity_type)"
                " ORDER BY name",
                (fn,),
            )
            home = f"Users/{p.name}/"
            out = []
            for r in rows:
                show = r["path"] and (p.is_admin or r["path"].startswith(home))
                out.append(
                    {
                        "name": r["name"],
                        "entity_type": r["entity_type"],
                        "path": r["path"] if show else None,
                        "cell": r["cell"] if show else None,
                    }
                )
            return out

        return {
            "table": fn,
            "upstream": [r for r in edges("target", "source") if visible(r["name"])],
            "downstream": [r for r in edges("source", "target") if visible(r["name"])],
        }

    def list_audit(self, p: Principal, limit: int = 200) -> list[dict]:
        if not p.is_admin:
            raise PermissionDenied("Only admins can read the audit log")
        return [
            dict(r)
            for r in self.store.query("SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (max(1, min(limit, 5000)),))
        ]

    def list_query_history(self, p: Principal, limit: int = 100) -> list[dict]:
        limit = max(1, min(limit, 1000))
        if p.is_admin:
            rows = self.store.query("SELECT * FROM query_history ORDER BY started_at DESC LIMIT ?", (limit,))
        else:
            rows = self.store.query(
                "SELECT * FROM query_history WHERE principal=? ORDER BY started_at DESC LIMIT ?", (p.name, limit)
            )
        return [dict(r) for r in rows]

    def _update(self, table: str, where: str, key: tuple, comment: str | None, owner: str | None) -> None:
        sets, vals = ["updated_at = ?"], [utcnow()]
        if comment is not None:
            sets.append("comment = ?")
            vals.append(comment)
        if owner is not None:
            sets.append("owner = ?")
            vals.append(self._principal_exists(owner))
        self.store.execute(f"UPDATE {table} SET {', '.join(sets)} WHERE {where}", (*vals, *key))

    @staticmethod
    def _rmtree(path: Path, allowed_root: Path) -> None:
        """Delete a directory only if it lies strictly inside the allowed root."""
        if path.exists() and is_within(path, allowed_root) and path.resolve() != allowed_root.resolve():
            shutil.rmtree(path, ignore_errors=True)
