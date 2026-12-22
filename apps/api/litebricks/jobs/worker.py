"""A worker: claims tasks from its queues and runs each attempt as an OS process.

``litebricks worker`` runs one on its own (one container per queue); ``litebricks serve`` starts one inside the server
unless ``LITEBRICKS_EXECUTION=queue``. Both use this class, so there is one way to run a task.
"""

from __future__ import annotations

import json
import logging
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING

from ..catalog.store import utcnow
from ..notebooks.format import is_notebook, parse
from ..notebooks.runner import engine_of
from .logs import TaskLog
from .memory import peak
from .pipeline import sha as content_sha
from .process import kill_tree, popen, task_env, worker_id
from .queue_schema import Claim

if TYPE_CHECKING:
    from ..runtime import Runtime

log = logging.getLogger("litebricks.worker")
POLL_SECONDS = 0.5
MEMORY_SECONDS = 2.0
CHECK_SECONDS = 1.0
REPORT_SECONDS = 300.0
Outcome = tuple[str, int | None, str | None]  # status, exit code, message


class Worker:
    def __init__(self, rt: Runtime, queues: list[str], concurrency: int, name: str | None = None):
        if not queues or concurrency < 1:
            raise ValueError("a worker needs at least one queue and a concurrency of 1 or more")
        self.rt = rt
        self.queue = rt.jobs.queue
        self.settings = rt.settings
        self.queues = list(queues)
        self.concurrency = concurrency
        self.host, self.id = worker_id(rt.settings.vm, name)
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._lock = threading.Lock()
        self._active: dict[str, tuple[Claim, threading.Event, threading.Thread]] = {}
        self._why: dict[str, str] = {}  # lease -> why its process must stop: "canceled" | "lost" | "stopping"
        self._threads: list[threading.Thread] = []

    # ================================================================== lifecycle
    def start(self) -> None:
        self.queue.register_worker(self.id, self.host, self.queues, self.concurrency)
        for target in (self._claim_loop, self._watch_loop):
            t = threading.Thread(target=target, name=f"lb-{target.__name__.strip('_')}", daemon=True)
            t.start()
            self._threads.append(t)

    def wake(self) -> None:
        """Look for work now instead of at the next poll."""
        self._wake.set()

    def stop(self) -> None:
        """Stop the running processes and give their tasks back to the queue."""
        self._stop.set()
        self._wake.set()
        self._threads and self._threads[0].join(timeout=35)  # no new claims from here on
        with self._lock:
            running = list(self._active.values())
        for claim, ev, _ in running:
            self._why.setdefault(claim.lease, "stopping")
            ev.set()
        for t in [r[2] for r in running] + self._threads[1:]:
            t.join(timeout=10)
        self.queue.unregister_worker(self.id)

    # ================================================================== loops
    def _claim_loop(self) -> None:
        while not self._stop.is_set():
            try:
                while not self._stop.is_set() and len(self._active) < self.concurrency:
                    claim = self.queue.claim(self.id, self.host, self.queues)
                    if claim is None:
                        break
                    self._launch(claim)
            except Exception:  # noqa: BLE001 - a locked database or a full disk must not end the worker
                log.exception("Could not claim a task; trying again")
            self._wake.wait(POLL_SECONDS)
            self._wake.clear()

    def _launch(self, claim: Claim) -> None:
        ev = threading.Event()
        t = threading.Thread(target=self._run, args=(claim, ev), name=f"lb-task-{claim.key}", daemon=True)
        with self._lock:
            self._active[claim.lease] = (claim, ev, t)
        t.start()

    def _watch_loop(self) -> None:
        """Heartbeats, cancel requests, and taking back the tasks of dead workers."""
        beat_every = max(0.2, self.queue.lease_seconds / 6)
        next_beat = 0.0
        while not self._stop.wait(min(CHECK_SECONDS, beat_every)):
            try:
                with self._lock:
                    leases = list(self._active)
                if time.monotonic() >= next_beat:
                    next_beat = time.monotonic() + beat_every
                    self.queue.worker_alive(self.id)
                    stop = self.queue.heartbeat(leases)
                    if self.queue.maintain():
                        self.wake()
                else:
                    stop = self.queue.check(leases)
                for lease, why in stop.items():
                    with self._lock:
                        entry = self._active.get(lease)
                    if entry:
                        self._why.setdefault(lease, why)
                        entry[1].set()
            except Exception:  # noqa: BLE001
                log.exception("Heartbeat failed; trying again")

    # ================================================================== one attempt
    def _run(self, claim: Claim, ev: threading.Event) -> None:
        try:
            try:
                status, code, message = self._attempt(claim, ev)
            except Exception as e:  # noqa: BLE001 - never leave a task stuck in RUNNING
                log.exception("Task %s failed inside the worker", claim.key)
                status, code, message = "FAILED", None, f"Internal error: {e}"
            self._report(claim, status, code, message)
        except Exception:  # noqa: BLE001 - the lease runs out and the task is queued again
            log.exception("Could not store the result of task %s", claim.key)
        finally:
            with self._lock:
                self._active.pop(claim.lease, None)
                self._why.pop(claim.lease, None)
            self.wake()

    def _report(self, claim: Claim, status: str, code: int | None, message: str | None) -> None:
        """Store the result. Try for some minutes: running a long task again because Postgres restarts is a waste."""
        until = time.monotonic() + REPORT_SECONDS
        while True:
            try:
                if status != "STOPPED":
                    self.queue.complete(claim, status, code, message)
                elif self._why.get(claim.lease) == "stopping":
                    self.queue.release(claim)
                else:  # canceled; a lost lease makes complete() ignore the result
                    self.queue.complete(claim, "CANCELED", None, "Run canceled")
                return
            except Exception:  # noqa: BLE001
                if time.monotonic() > until or self._stop.wait(2):
                    raise
                log.warning("Could not store the result of task %s; trying again", claim.key)

    def _attempt(self, claim: Claim, ev: threading.Event) -> Outcome:
        """On blob storage the script's folder is first copied to local scratch."""
        st = self.settings.storage
        path = claim.task["file_path"].replace("\\", "/").lstrip("/")
        self._note_script(claim, path)
        with TaskLog(self.settings, claim, live=self.rt.store.shared) as log_path:
            if not st.remote:
                return self._spawn(claim, ev, self.settings.workspace_dir / path, log_path)
            scratch, folder = self.settings.home / "scratch" / claim.lease, path.rpartition("/")[0]
            try:
                try:
                    self.rt.workspace.fs.sync_down(folder, scratch / folder)
                except Exception as e:  # noqa: BLE001
                    message = f"Could not copy the script from blob storage: {e}"
                    with log_path.open("ab") as out:
                        out.write(f"{message}\n".encode())
                    return "FAILED", None, message
                return self._spawn(claim, ev, scratch / path, log_path)
            finally:
                shutil.rmtree(scratch, ignore_errors=True)

    def _note_script(self, claim: Claim, path: str) -> None:
        """Remember exactly which script content this task ran (for the Admin lineage view)."""
        sha = engines = None
        try:
            data = self.rt.workspace.fs.read_bytes(path)
            sha = content_sha(data)
            if is_notebook(path):
                cells = [c for c in parse(data.decode("utf-8")) if c.kind != "markdown" and c.source]
                engines = ",".join(dict.fromkeys(engine_of(c, self.rt) for c in cells))
        except Exception:  # noqa: BLE001 - a missing or broken file is reported when the task runs
            pass
        self.queue.note_script(claim, claim.task["file_path"], sha, engines)

    def _env(self, claim: Claim) -> dict[str, str]:
        return {
            **task_env(self.settings, claim.run["run_as"], claim.lease, self.id),
            "LITEBRICKS_RUN_ID": claim.run["id"],
            "LITEBRICKS_JOB_ID": claim.run["job_id"],
            "LITEBRICKS_TASK_KEY": claim.key,
            "LITEBRICKS_FILE": claim.task["file_path"],
            "LITEBRICKS_PARAMS": json.dumps({**claim.task["parameters"], **claim.run["parameters"]}),
        }

    def _spawn(self, claim: Claim, ev: threading.Event, script: Path, log_path: Path) -> Outcome:
        with log_path.open("ab") as out:
            out.write(
                f"\n=== {utcnow()} | task '{claim.key}' | attempt {claim.attempt} |"
                f" {claim.task['file_path']} ===\n".encode()
            )
            out.flush()
            try:
                self.rt.jobs.check_script(claim.task["file_path"], must_exist=True, owner=claim.run["run_as"])
            except Exception as e:  # noqa: BLE001
                out.write(f"Task file rejected: {e}\n".encode())
                return "FAILED", None, f"Task file rejected: {e}"
            module = ["-m", "litebricks.notebooks.runner"] if is_notebook(script.name) else []
            proc = popen(
                [sys.executable, "-u", *module, str(script)], cwd=str(script.parent), env=self._env(claim), stdout=out
            )
            deadline = time.monotonic() + claim.timeout if claim.timeout else None
            most = noted = 0
            next_note = 0.0
            while True:
                try:
                    code = proc.wait(timeout=0.25)
                    break
                except subprocess.TimeoutExpired:
                    pass
                most = max(most, peak(proc.pid) or 0)  # from here, so it is known even when the task is killed
                if most > noted and time.monotonic() >= next_note:
                    next_note, noted = time.monotonic() + MEMORY_SECONDS, most
                    self.queue.note_memory(claim.run["id"], claim.key, sql=most)
                if ev.is_set():
                    kill_tree(proc)
                    why = self._why.get(claim.lease, "canceled")
                    text = {
                        "canceled": "run canceled",
                        "stopping": "worker stopping; the task goes back to the queue",
                        "lost": "this worker lost contact; another one took the task",
                    }[why]
                    out.write(f"\n[litebricks] {text}\n".encode())
                    return "STOPPED", None, None
                if deadline and time.monotonic() > deadline:
                    kill_tree(proc)
                    out.write(f"\n[litebricks] timed out after {claim.timeout}s\n".encode())
                    return "TIMED_OUT", None, f"Timed out after {claim.timeout}s"
            if most > noted:
                self.queue.note_memory(claim.run["id"], claim.key, sql=most)
            if code == 0:
                return "SUCCESS", 0, None
            if code == -getattr(signal, "SIGKILL", 9):
                return "FAILED", code, "Killed by the system, most likely because it used too much memory"
            return "FAILED", code, f"Exited with code {code}"
