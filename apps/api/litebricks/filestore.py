"""File trees (workspace, run logs, volumes) on local disk or in Azure Blob, behind one small interface.

Paths are POSIX strings relative to the store root (``""`` is the root). Blob has no real directories, so a directory is
"some blob exists under ``<dir>/``"; an empty directory is kept alive by a hidden ``.lbkeep`` marker blob.
"""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from .config import is_within
from .errors import NotFound, PermissionDenied

if TYPE_CHECKING:
    from .storage import Storage

MARKER = ".lbkeep"
MAX_SYNC_FILES = 2000
MAX_SYNC_BYTES = 2 * 1024**3


@dataclass
class Entry:
    name: str
    is_dir: bool
    size: int | None
    mtime: float | None  # epoch seconds; None when unknown (blob directories)


def _clean(rel: str) -> str:
    return (rel or "").replace("\\", "/").strip().strip("/")


class LocalFS:
    remote = False

    def __init__(self, root: Path):
        self.root = root

    def _p(self, rel: str) -> Path:
        rel = _clean(rel)
        full = (self.root / rel) if rel else self.root
        if not is_within(full, self.root):
            raise PermissionDenied("Path escapes the store root")
        return full

    def exists(self, rel):
        return self._p(rel).exists()

    def is_dir(self, rel):
        return self._p(rel).is_dir()

    def is_file(self, rel):
        return self._p(rel).is_file()

    def stat(self, rel) -> Entry:
        p = self._p(rel)
        if not p.exists():
            raise NotFound(rel)
        st = p.stat()
        return Entry(p.name or "", p.is_dir(), None if p.is_dir() else st.st_size, st.st_mtime)

    def listdir(self, rel) -> list[Entry]:
        return [
            Entry(c.name, c.is_dir(), None if c.is_dir() else c.stat().st_size, c.stat().st_mtime)
            for c in self._p(rel).iterdir()
            if not c.name.startswith(".")
        ]

    def is_empty_dir(self, rel):
        return not any(self._p(rel).iterdir())

    def read_bytes(self, rel):
        return self._p(rel).read_bytes()

    def write_bytes(self, rel, data: bytes) -> None:
        p = self._p(rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)

    def mkdirs(self, rel) -> None:
        self._p(rel).mkdir(parents=True, exist_ok=True)

    def rm(self, rel) -> None:
        self._p(rel).unlink()

    def rmtree(self, rel) -> None:
        shutil.rmtree(self._p(rel), ignore_errors=True)

    def move(self, src, dst) -> None:
        d = self._p(dst)
        d.parent.mkdir(parents=True, exist_ok=True)
        self._p(src).rename(d)

    def local_path(self, rel) -> Path:
        return self._p(rel)

    def sync_down(self, rel, local_dir: Path) -> None:
        raise NotImplementedError("local store is already local")

    def sync_up(self, local_dir: Path, rel) -> None:
        raise NotImplementedError("local store is already local")


class BlobFS:
    remote = True

    def __init__(self, storage: Storage, base: str):
        self.storage, self.base = storage, base.strip("/")

    @property
    def _c(self):
        return self.storage._container

    def _key(self, rel: str) -> str:
        rel = _clean(rel)
        if any(seg == ".." for seg in rel.split("/")):
            raise PermissionDenied("Path escapes the store root")
        return self.storage._blob_path(self.base, rel) if rel else self.storage._blob_path(self.base)

    def _blob(self, rel):
        return self._c.get_blob_client(self._key(rel))

    def exists(self, rel):
        return self.is_file(rel) or self.is_dir(rel)

    def is_file(self, rel):
        return bool(_clean(rel)) and self._blob(rel).exists()

    def is_dir(self, rel):
        prefix = self._key(rel).rstrip("/") + "/"
        return next(iter(self._c.list_blobs(name_starts_with=prefix, results_per_page=1)), None) is not None

    def stat(self, rel) -> Entry:
        rel = _clean(rel)
        name = rel.rsplit("/", 1)[-1]
        if self.is_file(rel):
            pr = self._blob(rel).get_blob_properties()
            return Entry(name, False, pr.size, pr.last_modified.timestamp())
        if rel == "" or self.is_dir(rel):
            return Entry(name, True, None, None)
        raise NotFound(rel)

    def listdir(self, rel) -> list[Entry]:
        prefix = self._key(rel).rstrip("/") + "/"
        out = []
        for item in self._c.walk_blobs(name_starts_with=prefix, delimiter="/"):
            name = item.name[len(prefix) :]
            if name.endswith("/"):
                out.append(Entry(name.rstrip("/"), True, None, None))
            elif not name.startswith("."):
                out.append(Entry(name, False, item.size, item.last_modified.timestamp()))
        return out

    def is_empty_dir(self, rel):
        prefix = self._key(rel).rstrip("/") + "/"
        return all(b.name.endswith("/" + MARKER) for b in self._c.list_blobs(name_starts_with=prefix))

    def read_bytes(self, rel):
        return self._blob(rel).download_blob().readall()

    def write_bytes(self, rel, data: bytes) -> None:
        self._blob(rel).upload_blob(data, overwrite=True)

    def mkdirs(self, rel) -> None:
        if not self.is_dir(rel):
            self._blob(_clean(rel) + "/" + MARKER).upload_blob(b"", overwrite=True)

    def rm(self, rel) -> None:
        self._blob(rel).delete_blob()

    def rmtree(self, rel) -> None:
        prefix = self._key(rel).rstrip("/") + "/"
        for b in list(self._c.list_blobs(name_starts_with=prefix)):
            self._c.delete_blob(b.name)

    def move(self, src, dst) -> None:
        src, dst = _clean(src), _clean(dst)
        if self.is_file(src):
            self.write_bytes(dst, self.read_bytes(src))
            self.rm(src)
            return
        sp = self._key(src).rstrip("/") + "/"
        for b in list(self._c.list_blobs(name_starts_with=sp)):
            data = self._c.get_blob_client(b.name).download_blob().readall()
            self._c.get_blob_client(self._key(dst).rstrip("/") + "/" + b.name[len(sp) :]).upload_blob(
                data, overwrite=True
            )
            self._c.delete_blob(b.name)

    # ---- local mirror (used to run scripts and to read/write volume files with ordinary file APIs)
    def sync_down(self, rel, local_dir: Path) -> int:
        """Mirror every blob under ``rel`` into ``local_dir`` (skips files whose size and mtime already match)."""
        prefix = self._key(rel).rstrip("/") + "/"
        n = total = 0
        local_dir.mkdir(parents=True, exist_ok=True)
        for b in self._c.list_blobs(name_starts_with=prefix):
            sub = b.name[len(prefix) :]
            if sub.endswith(MARKER) or not sub:
                continue
            n += 1
            total += b.size
            if n > MAX_SYNC_FILES or total > MAX_SYNC_BYTES:
                raise NotFound(
                    f"'{rel}' is too large to copy locally (limit {MAX_SYNC_FILES} files / {MAX_SYNC_BYTES >> 30} GB)"
                )
            dest = local_dir / sub
            mt = b.last_modified.timestamp()
            if dest.is_file() and dest.stat().st_size == b.size and abs(dest.stat().st_mtime - mt) < 1:
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            with dest.open("wb") as fh:
                self._c.get_blob_client(b.name).download_blob().readinto(fh)
            os.utime(dest, (mt, mt))
        return n

    def sync_up(self, local_dir: Path, rel) -> int:
        """Upload new or changed files from ``local_dir`` to ``rel``; returns the number uploaded."""
        prefix = self._key(rel).rstrip("/") + "/"
        remote = {
            b.name[len(prefix) :]: (b.size, b.last_modified.timestamp())
            for b in self._c.list_blobs(name_starts_with=prefix)
        }
        up = 0
        for f in sorted(local_dir.rglob("*")):
            if not f.is_file():
                continue
            sub = f.relative_to(local_dir).as_posix()
            st = f.stat()
            known = remote.get(sub)
            if known and known[0] == st.st_size and st.st_mtime <= known[1] + 1:
                continue  # unchanged since it was downloaded / last uploaded
            with f.open("rb") as fh:
                self._c.get_blob_client(prefix + sub).upload_blob(fh, overwrite=True)
            up += 1
        return up
