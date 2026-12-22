"""Starts, watches and stops the processes of open notebooks (the queue ``interactive``)."""

from __future__ import annotations

import logging
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from ..jobs.process import kill_tree, popen, task_env, worker_id
from ..sandbox import docker
from .service import QUEUE

if TYPE_CHECKING:
    from ..runtime import Runtime

log = logging.getLogger("litebricks.notebooks")
STOP_SECONDS = 5  # a cell that ignores Stop for this long ends the whole process


@dataclass
class _Kernel:
    proc: subprocess.Popen
    scratch: Path
    stop_cell: int | None = None  # the cell that was told to stop
    stop_until: float = 0.0


class NotebookHost:
    def __init__(self, rt: Runtime, slots: int, name: str | None = None):
        self.rt = rt
        self.service = rt.notebooks
        self.slots = slots
        self.host, self.id = worker_id(rt.settings.vm, name, "-notebooks")
        self.kernels: dict[str, _Kernel] = {}
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="lb-notebooks", daemon=True)

    def start(self) -> None:
        self.rt.jobs.queue.register_worker(self.id, self.host, [QUEUE], self.slots)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=20)
        for sid in list(self.kernels):
            self._end(sid, "The server was stopped. Run the cells again.")
        self.rt.jobs.queue.unregister_worker(self.id)

    def _loop(self) -> None:
        beat_every = max(0.2, self.rt.jobs.queue.lease_seconds / 6)
        next_beat = 0.0
        while not self._stop.wait(0.2):
            try:
                while len(self.kernels) < self.slots and (s := self.service.claim(self.id)):
                    self._launch(s)
                if time.monotonic() >= next_beat:
                    next_beat = time.monotonic() + beat_every
                    self.rt.jobs.queue.worker_alive(self.id)
                    if self.kernels:
                        self.service.heartbeat(list(self.kernels))
                self._watch()
            except Exception:  # noqa: BLE001 - e.g. a locked database; try again
                log.exception("Notebook host: a pass failed")

    def _launch(self, s: dict) -> None:
        settings, folder = self.rt.settings, s["path"].rpartition("/")[0]
        scratch = settings.home / "scratch" / f"notebook-{s['id']}"
        scratch.mkdir(parents=True, exist_ok=True)
        try:
            here = settings.workspace_dir / folder
            if settings.storage.remote:  # helper files next to the notebook
                here = scratch / "files"
                self.rt.workspace.fs.sync_down(folder, here)
            env = task_env(settings, s["user"], s["id"], self.id)
            with (scratch / "kernel.log").open("ab") as out:
                proc = popen(
                    [sys.executable, "-u", "-m", "litebricks.notebooks.kernel", s["id"], str(here)],
                    cwd=str(here),
                    env=env,
                    stdout=out,
                )
            self.kernels[s["id"]] = _Kernel(proc, scratch)
        except Exception as e:  # noqa: BLE001
            shutil.rmtree(scratch, ignore_errors=True)
            self.service.end(s["id"], f"Could not start the notebook: {e}")

    def _watch(self) -> None:
        idle = self.service.store.now() - self.rt.settings.notebook_idle_minutes * 60
        for sid, k in list(self.kernels.items()):
            s = self.service.store.query_one(
                "SELECT s.status, s.interrupt, s.used_at,"
                " (SELECT seq FROM nb_cells WHERE session_id=s.id AND status='RUNNING') seq"
                " FROM nb_sessions s WHERE s.id=?",
                (sid,),
            )
            code = k.proc.poll()
            if s is None or s["status"] == "CLOSED":
                self._end(sid, None)
            elif code is not None:
                why = (
                    "most likely because it used too much memory" if code == -9 else f"exit code {code}{self._tail(k)}"
                )
                self._end(sid, f"The notebook's process stopped ({why}). Its variables are gone; run the cells again.")
            elif s["interrupt"]:
                self.service.store.execute("UPDATE nb_sessions SET interrupt=0 WHERE id=?", (sid,))
                if s["seq"] is not None:
                    k.stop_cell, k.stop_until = s["seq"], time.monotonic() + STOP_SECONDS
                    os.kill(k.proc.pid, signal.SIGINT)
            elif k.stop_cell is not None and s["seq"] != k.stop_cell:
                k.stop_cell = None
            elif k.stop_cell is not None and time.monotonic() > k.stop_until:
                self._end(sid, "The cell did not stop, so the notebook was restarted. Its variables are gone.")
            elif s["seq"] is None and s["used_at"] < idle:
                self._end(
                    sid,
                    f"Closed after {self.rt.settings.notebook_idle_minutes} minutes without use. Run the cells again.",
                )

    @staticmethod
    def _tail(k: _Kernel) -> str:
        try:
            lines = (k.scratch / "kernel.log").read_text(errors="replace").strip().splitlines()
        except OSError:
            return ""
        return f": {lines[-1][:300]}" if lines else ""

    def _end(self, sid: str, message: str | None) -> None:
        k = self.kernels.pop(sid)
        kill_tree(k.proc)
        if self.rt.settings.sandbox == "docker":
            docker.remove(sid)
        shutil.rmtree(k.scratch, ignore_errors=True)
        self.service.end(sid, message)
