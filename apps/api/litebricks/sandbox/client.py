"""Our end of the pipe: starts the process (or container) for Python cells and asks it to run them.

``LITEBRICKS_SANDBOX=process`` is for one person or people who trust each other: the process gets no storage key in its
environment, but it can still read files on this computer. ``docker`` keeps it apart for real, see ``docker.py``.
Everything that comes back is treated as text and data from a stranger.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
import uuid
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING, Any

import polars as pl

from ..errors import BadRequest
from . import docker
from .wire import Closed, files_to_bytes, receive, receive_frame, send, send_frame

if TYPE_CHECKING:
    from ..config import Settings

MODULE = "litebricks.sandbox.child"
PRIVATE = ("LITEBRICKS_", "AZURE_", "AZURITE_", "GOOGLE_", "MSI_", "IDENTITY_")
MAX_FILES_MB = 50
SHOWN_ROWS = 1000


class Stopped(Exception):
    """The user pressed Stop."""


class Died(Exception):
    """The process is gone, and its variables with it."""


class Sandbox:
    def __init__(self, settings: Settings, folder: str | None, params: dict[str, Any]):
        self.settings, self.folder = settings, folder
        self.isolated = settings.sandbox == "docker"
        self.task = os.environ.get("LITEBRICKS_SANDBOX_TASK") or uuid.uuid4().hex[:16]
        self.name = f"lb-{self.task}-{uuid.uuid4().hex[:4]}"
        self.busy = self.stop = False
        self.errors = ""
        self.proc = self._popen()
        self.reader = threading.Thread(target=self._read_errors, daemon=True)
        self.reader.start()
        try:
            self._answer(lambda out: None)  # "ready"
            files = files_to_bytes(self._files()) if self.isolated else None
            self._send({"do": "start", "params": params}, files)
        except Died:
            raise BadRequest(f"Python could not be started: {self.errors.strip()[-600:] or 'no message'}") from None
        except BaseException:
            self.close()
            raise

    # ================================================================== the process
    def _popen(self) -> subprocess.Popen:
        if self.isolated:
            worker = os.environ.get("LITEBRICKS_SANDBOX_WORKER", "")
            cmd, cwd, env = docker.command(self.settings, self.name, self.task, worker, MODULE), None, None
        else:
            cmd, cwd = [sys.executable, "-u", "-m", MODULE], self.folder
            env = {k: v for k, v in os.environ.items() if not k.startswith(PRIVATE)}
        try:
            return subprocess.Popen(
                cmd, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE
            )
        except OSError as e:
            raise BadRequest(f"Python could not be started: {e}") from None

    def _files(self) -> dict[str, bytes]:
        """The notebook's folder, for ``import helper`` and small data files."""
        root, files, size = Path(self.folder or "."), {}, 0
        for f in sorted(root.rglob("*")) if self.folder else ():
            if f.is_symlink() or not f.is_file() or "__pycache__" in f.parts:
                continue
            size += f.stat().st_size
            if size > MAX_FILES_MB * 1024 * 1024:
                raise BadRequest(
                    f"The notebook's folder has more than {MAX_FILES_MB} MB of files. Python gets a copy of them:"
                    " put large files in a volume, or the notebook in a folder of its own"
                )
            files[f.relative_to(root).as_posix()] = f.read_bytes()
        return files

    def _read_errors(self) -> None:
        """What programs print past Python goes to our log; the end is kept to explain a failed start."""
        for line in self.proc.stderr:
            text = line.decode(errors="replace")
            self.errors = (self.errors + text)[-4000:]
            sys.stderr.write(text)

    def close(self) -> None:
        """Closing the pipe ends the process; it gets no time to argue."""
        for f in (self.proc.stdin, self.proc.stdout):
            with suppress(OSError):
                f.close()
        try:
            self.proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
            if self.isolated:
                docker.remove(self.task)

    def interrupt(self) -> bool:
        """Called from a signal handler. True when a request is under way and will end with ``Stopped``."""
        if not self.busy:
            return False
        self.stop = True
        if self.isolated:
            docker.interrupt(self.name)
        else:
            self.proc.send_signal(signal.SIGINT)
        return True

    # ================================================================== messages
    def _send(self, message: dict, table=None) -> None:
        try:
            send(self.proc.stdin, {**message, "data": table is not None})
            if table is not None:
                send_frame(self.proc.stdin, table)
        except (OSError, ValueError) as e:
            if isinstance(e, ValueError) and not self.proc.stdin.closed:
                raise BadRequest(str(e)) from None
            raise Died from None

    def _answer(self, emit: Callable[[dict], None]) -> dict:
        """Pass on output until the answer comes."""
        while True:
            try:
                m = receive(self.proc.stdout)
            except (Closed, OSError, ValueError):
                self._gone()
            if "out" not in m:
                return m
            if (out := clean(m["out"])) is not None:
                emit(out)

    def _gone(self) -> None:
        try:
            code = self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:  # it closed the pipe itself
            self.close()
            code = None
        self.reader.join(timeout=2)
        killed = code in (-9, 137)
        why = "most likely because it used too much memory" if killed else f"exit code {code}"
        raise Died(f"Python stopped ({why}). Its variables are gone; run the cells again.")

    def _ask(self, message: dict, emit: Callable[[dict], None], frames: dict[str, pl.DataFrame]) -> dict:
        self.busy, self.stop = True, False
        try:
            for name in list(frames):
                self._send({"do": "put", "name": name}, frames[name].to_arrow())
                del frames[name]
            if self.stop:
                raise Stopped
            self._send(message)
            answer = self._answer(emit)
            if answer.get("stopped"):
                raise Stopped
            return answer
        finally:
            self.busy = False

    # ================================================================== requests
    def run(self, source: str, emit: Callable[[dict], None], frames: dict[str, pl.DataFrame]) -> dict:
        """Run a cell. ``frames`` are new results of SQL cells; each one is dropped here once it is over there."""
        answer = self._ask({"do": "run", "source": source}, emit, frames)
        names = [str(x) for x in answer.get("frames") or []]
        params, memory = answer.get("params"), answer.get("memory")
        return {
            "error": str(answer["error"]) if answer.get("error") else None,
            "frames": names,
            "changed": [x for x in names if x in (answer.get("changed") or [])],
            "params": params if isinstance(params, dict) else {},
            "memory": memory if isinstance(memory, int) and 0 < memory < 2**50 else None,
        }

    def fetch(self, name: str) -> pl.DataFrame:
        """The rows of a frame, for a SQL cell that reads it."""
        answer = self._ask({"do": "get", "name": name}, lambda out: None, {})
        if not answer.get("data"):
            raise BadRequest(f"'{name}' could not be computed: {answer.get('error')}")
        try:
            return receive_frame(self.proc.stdout)
        except (ValueError, Closed) as e:
            raise BadRequest(f"'{name}' could not be read: {e}") from None


def clean(out: Any) -> dict | None:
    """Only what a page can show, in the shape it expects."""
    if not isinstance(out, dict):
        return None
    if out.get("type") == "text":
        return {"type": "text", "text": str(out.get("text"))}
    columns, rows = out.get("columns"), out.get("rows")
    if out.get("type") != "table" or not isinstance(columns, list) or not isinstance(rows, list):
        return None
    return {
        "type": "table",
        "columns": [{"name": str(c.get("name")), "type": str(c.get("type"))} for c in columns if isinstance(c, dict)],
        "rows": [r for r in rows[:SHOWN_ROWS] if isinstance(r, list) and len(r) == len(columns)],
        "truncated": bool(out.get("truncated")),
    }
