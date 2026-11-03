"""Workspace: the file tree users edit (Python files for jobs, SQL, notes). Every path is jailed."""
from __future__ import annotations

import shutil
from datetime import datetime, timezone
from pathlib import Path

from ..catalog.models import Principal
from ..config import Settings, is_within
from ..errors import AlreadyExists, BadRequest, Conflict, NotFound, PermissionDenied

MAX_EDIT_BYTES = 5 * 1024 * 1024
_FORBIDDEN_CHARS = set('<>:"|?*\0')


class WorkspaceService:
    def __init__(self, settings: Settings):
        self.root = settings.workspace_dir

    # ---------------------------------------------------------------- path safety
    def _resolve(self, path: str, must_exist: bool = False) -> Path:
        rel = (path or "").replace("\\", "/").strip().strip("/")
        if any(seg in ("..",) for seg in rel.split("/")):
            raise PermissionDenied("Path escapes the workspace")
        if any(c in _FORBIDDEN_CHARS for c in rel):
            raise BadRequest(f"Path contains forbidden characters: {path!r}")
        full = (self.root / rel) if rel else self.root
        if not is_within(full, self.root):
            raise PermissionDenied("Path escapes the workspace")
        if must_exist and not full.exists():
            raise NotFound(f"'{rel or '/'}' does not exist in the workspace")
        return full

    def _rel(self, full: Path) -> str:
        return full.resolve().relative_to(self.root.resolve()).as_posix()

    def _info(self, full: Path) -> dict:
        st = full.stat()
        return {"name": full.name, "path": self._rel(full) if full != self.root else "",
                "type": "DIRECTORY" if full.is_dir() else "FILE",
                "size": None if full.is_dir() else st.st_size,
                "modified": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(timespec="seconds")}

    # ---------------------------------------------------------------- access control
    @staticmethod
    def _norm(path: str) -> list[str]:
        return [s for s in (path or "").replace("\\", "/").strip().strip("/").split("/") if s]

    def home(self, p: Principal) -> str:
        return f"Users/{p.name}"

    def ensure_home(self, p: Principal) -> str:
        """Create the caller's home folder on first use so listing it never 404s."""
        self._resolve(self.home(p)).mkdir(parents=True, exist_ok=True)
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
            home.mkdir(parents=True, exist_ok=True)
            return [self._info(home)] if parts else [self._info(home.parent)]
        self._authorize(p, path)
        d = self._resolve(path, must_exist=True)
        if not d.is_dir():
            raise BadRequest(f"'{path}' is not a directory")
        entries = [self._info(c) for c in d.iterdir() if not c.name.startswith(".")]
        return sorted(entries, key=lambda e: (e["type"] != "DIRECTORY", e["name"].lower()))

    def read(self, p: Principal, path: str) -> dict:
        self._authorize(p, path)
        f = self._resolve(path, must_exist=True)
        if not f.is_file():
            raise BadRequest(f"'{path}' is a directory")
        if f.stat().st_size > MAX_EDIT_BYTES:
            raise BadRequest(f"File is larger than {MAX_EDIT_BYTES // 1024 // 1024} MB; too big to open in the editor")
        try:
            content = f.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            raise BadRequest("File is not UTF-8 text and cannot be edited here") from None
        return {**self._info(f), "content": content}

    def write(self, p: Principal, path: str, content: str, overwrite: bool = True) -> dict:
        self._authorize(p, path)
        f = self._resolve(path)
        if f == self.root:
            raise BadRequest("A file path is required")
        if len(content.encode("utf-8")) > MAX_EDIT_BYTES:
            raise BadRequest(f"Content exceeds {MAX_EDIT_BYTES // 1024 // 1024} MB")
        if f.is_dir():
            raise Conflict(f"'{path}' is a directory")
        if f.exists() and not overwrite:
            raise AlreadyExists(f"'{path}' already exists")
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(content, encoding="utf-8", newline="")
        return self._info(f)

    def mkdirs(self, p: Principal, path: str) -> dict:
        self._authorize(p, path)
        d = self._resolve(path)
        if d.is_file():
            raise Conflict(f"'{path}' is a file")
        d.mkdir(parents=True, exist_ok=True)
        return self._info(d)

    def delete(self, p: Principal, path: str, recursive: bool = False) -> None:
        self._authorize(p, path)
        t = self._resolve(path, must_exist=True)
        if t == self.root:
            raise PermissionDenied("The workspace root cannot be deleted")
        if t.is_dir():
            if any(t.iterdir()) and not recursive:
                raise Conflict(f"Directory '{path}' is not empty; use recursive delete")
            shutil.rmtree(t)
        else:
            t.unlink()

    def move(self, p: Principal, src: str, dst: str) -> dict:
        self._authorize(p, src)
        self._authorize(p, dst)
        s, d = self._resolve(src, must_exist=True), self._resolve(dst)
        if s == self.root or d == self.root:
            raise BadRequest("Cannot move the workspace root")
        if d.exists():
            raise AlreadyExists(f"'{dst}' already exists")
        if s.is_dir() and is_within(d, s):
            raise BadRequest("Cannot move a directory into itself")
        d.parent.mkdir(parents=True, exist_ok=True)
        s.rename(d)
        return self._info(d)
