"""Workspace: the file tree users edit (Python files for jobs, SQL, YAML pipelines, notes). Every path is jailed.

The tree lives on local disk, or in Azure Blob when ``LITEBRICKS_STORAGE_URI`` is set (``<prefix>/workspace/...``).
"""

from __future__ import annotations

from datetime import UTC, datetime

from ..catalog.models import Principal
from ..config import Settings
from ..errors import AlreadyExists, BadRequest, Conflict, NotFound, PermissionDenied

MAX_EDIT_BYTES = 5 * 1024 * 1024
_FORBIDDEN_CHARS = set('<>:"|?*\0')


class WorkspaceService:
    def __init__(self, settings: Settings):
        self.fs = settings.storage.fs("workspace")

    # ---------------------------------------------------------------- path safety
    @staticmethod
    def _norm(path: str) -> list[str]:
        return [s for s in (path or "").replace("\\", "/").strip().strip("/").split("/") if s]

    def _resolve(self, path: str, must_exist: bool = False) -> str:
        """Validate a user path and return it relative to the workspace root ('' = root)."""
        rel = (path or "").replace("\\", "/").strip().strip("/")
        if any(seg in ("..",) for seg in rel.split("/")):
            raise PermissionDenied("Path escapes the workspace")
        if any(c in _FORBIDDEN_CHARS for c in rel):
            raise BadRequest(f"Path contains forbidden characters: {path!r}")
        rel = "/".join(self._norm(rel))
        if must_exist and rel and not self.fs.exists(rel):
            raise NotFound(f"'{rel or '/'}' does not exist in the workspace")
        return rel

    def _info(self, rel: str) -> dict:
        e = self.fs.stat(rel)
        mtime = datetime.fromtimestamp(e.mtime, tz=UTC).isoformat(timespec="seconds") if e.mtime else None
        return {
            "name": e.name or "workspace",
            "path": rel,
            "type": "DIRECTORY" if e.is_dir else "FILE",
            "size": e.size,
            "modified": mtime,
        }

    # ---------------------------------------------------------------- access control
    def home(self, p: Principal) -> str:
        return f"Users/{p.name}"

    def ensure_home(self, p: Principal) -> str:
        """Create the caller's home folder on first use so listing it never 404s."""
        self.fs.mkdirs(self._resolve(self.home(p)))
        return self.home(p)

    def _authorize(self, p: Principal, path: str) -> None:
        """Admins may touch everything; everyone else only their own Users/<name>/ folder."""
        if p.is_admin:
            return
        parts = self._norm(path)
        if len(parts) >= 2 and parts[0] == "Users" and parts[1] == p.name:
            return
        raise PermissionDenied(f"You can only access your own folder '{self.home(p)}'")

    # ---------------------------------------------------------------- operations
    def list(self, p: Principal, path: str = "") -> list[dict]:
        parts = self._norm(path)
        if not p.is_admin and len(parts) <= 1 and (not parts or parts[0] == "Users"):
            home = self._resolve(self.home(p))  # virtual roots show only the caller's own folder
            self.fs.mkdirs(home)
            return [self._info(home)] if parts else [self._info("Users")]
        self._authorize(p, path)
        d = self._resolve(path, must_exist=True)
        if d and not self.fs.is_dir(d):
            raise BadRequest(f"'{path}' is not a directory")
        entries = []
        for e in self.fs.listdir(d):
            rel = f"{d}/{e.name}" if d else e.name
            entries.append(
                {
                    "name": e.name,
                    "path": rel,
                    "type": "DIRECTORY" if e.is_dir else "FILE",
                    "size": e.size,
                    "modified": datetime.fromtimestamp(e.mtime, tz=UTC).isoformat(timespec="seconds")
                    if e.mtime
                    else None,
                }
            )
        return sorted(entries, key=lambda e: (e["type"] != "DIRECTORY", e["name"].lower()))

    def read(self, p: Principal, path: str) -> dict:
        self._authorize(p, path)
        f = self._resolve(path, must_exist=True)
        if not f or not self.fs.is_file(f):
            raise BadRequest(f"'{path}' is a directory")
        info = self._info(f)
        if info["size"] > MAX_EDIT_BYTES:
            raise BadRequest(f"File is larger than {MAX_EDIT_BYTES // 1024 // 1024} MB; too big to open in the editor")
        try:
            content = self.fs.read_bytes(f).decode("utf-8")
        except UnicodeDecodeError:
            raise BadRequest("File is not UTF-8 text and cannot be edited here") from None
        return {**info, "content": content}

    def write(self, p: Principal, path: str, content: str, overwrite: bool = True) -> dict:
        self._authorize(p, path)
        f = self._resolve(path)
        if not f:
            raise BadRequest("A file path is required")
        data = content.encode("utf-8")
        if len(data) > MAX_EDIT_BYTES:
            raise BadRequest(f"Content exceeds {MAX_EDIT_BYTES // 1024 // 1024} MB")
        if self.fs.is_dir(f):
            raise Conflict(f"'{path}' is a directory")
        if self.fs.is_file(f) and not overwrite:
            raise AlreadyExists(f"'{path}' already exists")
        self.fs.write_bytes(f, data)
        return self._info(f)

    def mkdirs(self, p: Principal, path: str) -> dict:
        self._authorize(p, path)
        d = self._resolve(path)
        if d and self.fs.is_file(d):
            raise Conflict(f"'{path}' is a file")
        self.fs.mkdirs(d)
        return self._info(d)

    def delete(self, p: Principal, path: str, recursive: bool = False) -> None:
        self._authorize(p, path)
        t = self._resolve(path, must_exist=True)
        if not t:
            raise PermissionDenied("The workspace root cannot be deleted")
        if self.fs.is_dir(t):
            if not self.fs.is_empty_dir(t) and not recursive:
                raise Conflict(f"Directory '{path}' is not empty; use recursive delete")
            self.fs.rmtree(t)
        else:
            self.fs.rm(t)

    def move(self, p: Principal, src: str, dst: str) -> dict:
        self._authorize(p, src)
        self._authorize(p, dst)
        s, d = self._resolve(src, must_exist=True), self._resolve(dst)
        if not s or not d:
            raise BadRequest("Cannot move the workspace root")
        if self.fs.exists(d):
            raise AlreadyExists(f"'{dst}' already exists")
        if self.fs.is_dir(s) and (d == s or d.startswith(s + "/")):
            raise BadRequest("Cannot move a directory into itself")
        self.fs.move(s, d)
        return self._info(d)
