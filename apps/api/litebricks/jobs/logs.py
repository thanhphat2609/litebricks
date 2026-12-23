"""The log of a task: a file on the machine that runs it. With Azure Blob a copy goes there, so every machine can show
it and the next attempt can go on writing it anywhere.
"""

from __future__ import annotations

import logging
import shutil
import threading
import time
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING

from ..config import Settings, is_within

if TYPE_CHECKING:
    from .queue_schema import Claim

log = logging.getLogger("litebricks.worker")
MAX_CHUNK = 1_000_000
COPY_SECONDS = 2.0  # how often the log of a running task is copied; less often when a copy takes long


class TaskLog:
    """``with TaskLog(...) as file:`` the log of one attempt. ``live`` copies it while the task runs: people look at it
    on another machine.
    """

    def __init__(self, s: Settings, claim: Claim, live: bool):
        self.path = s.runs_dir / claim.run["id"] / f"{claim.key}.log"
        self.name = f"{claim.run['id']}/{claim.key}.log"
        self.fs = s.storage.fs("runs") if s.storage.remote else None
        self.live = live and self.fs is not None
        self._copied = -1
        self._end = threading.Event()
        self._thread: threading.Thread | None = None

    def __enter__(self) -> Path:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.live:
            self._fetch()
            self._thread = threading.Thread(target=self._follow, name="lb-log", daemon=True)
            self._thread.start()
        return self.path

    def __exit__(self, *_) -> None:
        self._end.set()
        if self._thread:
            self._thread.join()
        if self.fs is None:
            return
        for wait in (1, 3, 0):  # a task that worked must not fail because of its log
            try:
                self._copy()
                break
            except Exception:  # noqa: BLE001
                log.warning("Could not copy the log %s to blob storage", self.name, exc_info=True)
                time.sleep(wait)
        else:
            return
        if self.live:
            self.path.unlink(missing_ok=True)  # the copy is the log now; the folder may be another task's

    def _fetch(self) -> None:
        """The earlier attempts may have run on another machine."""
        try:
            if self.fs.is_file(self.name):
                there = self.fs.read_bytes(self.name)
                if not self.path.is_file() or self.path.stat().st_size < len(there):
                    self.path.write_bytes(there)
        except Exception:  # noqa: BLE001
            log.warning("Could not read the earlier log %s", self.name, exc_info=True)

    def _copy(self) -> None:
        if self.path.is_file() and (size := self.path.stat().st_size) != self._copied:
            self.fs.write_bytes(self.name, self.path.read_bytes())
            self._copied = size

    def _follow(self) -> None:
        wait = COPY_SECONDS
        while not self._end.wait(wait):
            start = time.monotonic()
            with suppress(Exception):  # the next copy has everything
                self._copy()
            wait = max(COPY_SECONDS, 10 * (time.monotonic() - start))


def read(s: Settings, run_id: str, key: str, offset: int) -> dict:
    """The log from ``offset`` on, and where to go on reading."""
    path = s.runs_dir / run_id / f"{key}.log"
    if path.is_file():  # the machine that ran (or is running) the task has the log on its disk
        size = path.stat().st_size
        offset = max(0, min(int(offset), size))
        with path.open("rb") as f:
            f.seek(offset)
            chunk = f.read(MAX_CHUNK)
    else:
        fs, name = s.storage.fs("runs"), f"{run_id}/{key}.log"
        if not (s.storage.remote and fs.is_file(name)):
            return {"offset": 0, "text": "", "size": 0}
        data = fs.read_bytes(name)
        size = len(data)
        offset = max(0, min(int(offset), size))
        chunk = data[offset : offset + MAX_CHUNK]
    return {"offset": offset + len(chunk), "text": chunk.decode("utf-8", errors="replace"), "size": size}


def remove(s: Settings, run_id: str) -> None:
    """All logs of a run, on this machine and in the storage."""
    path, root = s.runs_dir / run_id, s.runs_dir
    if path.exists() and is_within(path, root) and path.resolve() != root.resolve():
        shutil.rmtree(path, ignore_errors=True)
    if s.storage.remote:
        s.storage.fs("runs").rmtree(run_id)
