"""Volumes: folders for files, reached as ``/Volumes/<catalog>/<schema>/<volume>/...``."""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

from ..config import is_within, norm_ident
from ..errors import AlreadyExists, BadRequest, NotFound, PermissionDenied
from ..storage import is_remote
from .models import Principal, VolumeInfo
from .names import split_name
from .store import utcnow


class Volumes:
    def create_volume(
        self, p: Principal, full_name: str, storage_location: str | None = None, comment: str | None = None
    ) -> VolumeInfo:
        c, s, v = split_name(full_name, 3, "volume")
        ev = self.authz(p)
        ev.require_usage(c, s)
        ev.require("CREATE VOLUME", "SCHEMA", f"{c}.{s}")
        self._schema(c, s)
        if storage_location:
            if not p.is_admin:
                raise PermissionDenied("Only admins can create external volumes")
            if is_remote(storage_location):
                raise BadRequest(
                    "External volumes on Azure storage are not supported; omit storage_location for a managed volume"
                )
            vtype, location = "EXTERNAL", str(Path(storage_location).expanduser().resolve())
        else:
            vtype, location = "MANAGED", self.settings.storage.volume_location(c, s, v)
        now = utcnow()
        try:
            self.store.execute(
                "INSERT INTO volumes(catalog, schema_name, name, volume_type, storage_location, owner,"
                " comment, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (c, s, v, vtype, location, p.name, comment, now, now),
            )
        except sqlite3.IntegrityError:
            raise AlreadyExists(f"Volume '{c}.{s}.{v}' already exists") from None
        if is_remote(location):
            self.settings.storage.fs("volumes").mkdirs(self.settings.storage.volume_relative(location))
        else:
            Path(location).mkdir(parents=True, exist_ok=True)
        self.store.audit(p.name, "CREATE_VOLUME", f"{c}.{s}.{v}")
        return self._volume(c, s, v)

    def _volume(self, c: str, s: str, v: str) -> VolumeInfo:
        row = self.store.query_one("SELECT * FROM volumes WHERE catalog=? AND schema_name=? AND name=?", (c, s, v))
        if row is None:
            raise NotFound(f"Volume '{c}.{s}.{v}' does not exist")
        return VolumeInfo(full_name=f"{c}.{s}.{v}", **dict(row))

    def list_volumes(self, p: Principal, catalog: str, schema: str) -> list[VolumeInfo]:
        c, s = norm_ident(catalog, "catalog name"), norm_ident(schema, "schema name")
        ev = self.authz(p)
        ev.require_usage(c, s)
        rows = self.store.query("SELECT * FROM volumes WHERE catalog=? AND schema_name=? ORDER BY name", (c, s))
        out = []
        for r in rows:
            fn = f"{c}.{s}.{r['name']}"
            if ev.has("READ VOLUME", "VOLUME", fn) or ev.has("WRITE VOLUME", "VOLUME", fn):
                out.append(VolumeInfo(full_name=fn, **dict(r)))
        return out

    def delete_volume(self, p: Principal, full_name: str) -> None:
        c, s, v = split_name(full_name, 3, "volume")
        fn = f"{c}.{s}.{v}"
        ev = self.authz(p)
        ev.require_usage(c, s)
        info = self._volume(c, s, v)
        ev.require_manage("VOLUME", fn)
        self.store.execute("DELETE FROM volumes WHERE catalog=? AND schema_name=? AND name=?", (c, s, v))
        self._drop_grants("VOLUME", fn)
        if info.volume_type == "MANAGED":
            if is_remote(info.storage_location):
                self.settings.storage.rm_managed(info.storage_location)
            else:
                self._rmtree(Path(info.storage_location), self.settings.volumes_dir)
        self.store.audit(p.name, "DELETE_VOLUME", fn)

    def volume_target(self, p: Principal, volume_path: str, write: bool = False) -> tuple[VolumeInfo, str]:
        """The volume and the path inside it for ``/Volumes/<cat>/<schema>/<vol>/<rel>``, after a privilege check."""
        raw = volume_path.replace("\\", "/")
        m = re.match(r"^/Volumes/([^/]+)/([^/]+)/([^/]+)(?:/(.*))?$", raw, re.IGNORECASE)
        if not m:
            raise BadRequest(f"Not a volume path: '{volume_path}' (expected /Volumes/<catalog>/<schema>/<volume>/...)")
        c, s, v = (norm_ident(x, "volume path part") for x in m.group(1, 2, 3))
        rel = m.group(4) or ""
        fn = f"{c}.{s}.{v}"
        ev = self.authz(p)
        ev.require_usage(c, s)
        info = self._volume(c, s, v)
        ev.require("WRITE VOLUME" if write else "READ VOLUME", "VOLUME", fn)
        if ".." in rel.split("/"):
            raise PermissionDenied("Path escapes the volume root")
        return info, rel

    def resolve_volume_path(self, p: Principal, volume_path: str, write: bool = False) -> Path:
        """Map a ``/Volumes/...`` path to a real local path. Raises if it escapes the volume root."""
        info, rel = self.volume_target(p, volume_path, write)
        if is_remote(info.storage_location):  # blob volume: work on a local mirror (uploaded back after writes)
            return self.settings.storage.volume_local(info.storage_location, rel, write=write)
        root = Path(info.storage_location)
        target = (root / rel).resolve() if rel else root.resolve()
        if not is_within(target, root):
            raise PermissionDenied("Path escapes the volume root")
        return target
