"""A worker: claims tasks from its queues and runs each attempt as an OS process.

``litebricks worker`` runs one on its own (one container per queue); ``litebricks serve`` starts one inside the server unless
``LITEBRICKS_EXECUTION=queue``. Both use this class, so there is one way to run a task.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..catalog.store import utcnow
from .pipeline import sha as content_sha
from .queue import Claim

if TYPE_CHECKING:
    from ..runtime import Runtime

log = logging.getLogger("litebricks.worker")
POLL_SECONDS = 0.5
CHECK_SECONDS = 1.0
Outcome = tuple[str, int | None, str | None]        # status, exit code, message


class Worker:
    def __init__(self, rt: "Runtime", queues: list[str], concurrency: int, worker_id: str | None = None):
        if not queues or concurrency < 1:
            raise ValueError("a worker needs at least one queue and a concurrency of 1 or more")
        self.rt = rt
        self.queue = rt.jobs.queue
        self.settings = rt.settings
        self.queues = list(queues)
        self.concurrency = concurrency
        self.host = socket.gethostname()
        self.id = worker_id or os.environ.get("LITEBRICKS_WORKER_ID") or f"{self.host}-{uuid.uuid4().hex[:6]}"
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._lock = threading.Lock()
        self._active: dict[str, tuple[Claim, threading.Event, threading.Thread]] = {}
        self._why: dict[str, str] = {}          # lease -> why its process must stop: "canceled" | "lost" | "stopping"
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
        self._threads and self._threads[0].join(timeout=35)      # no new claims from here on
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
            why = self._why.get(claim.lease)
            if status == "STOPPED" and why == "stopping":
                self.queue.release(claim)
            elif status == "STOPPED":           # canceled; a lost lease makes complete() ignore the result
                self.queue.complete(claim, "CANCELED", None, "Run canceled")
            else:
                self.queue.complete(claim, status, code, message)
        except Exception:  # noqa: BLE001 - the lease runs out and the task is queued again
            log.exception("Could not store the result of task %s", claim.key)
        finally:
            with self._lock:
                self._active.pop(claim.lease, None)
                self._why.pop(claim.lease, None)
            self.wake()

    def _attempt(self, claim: Claim, ev: threading.Event) -> Outcome:
        """On blob storage the script's folder is first copied to local scratch, and the log is uploaded afterwards."""
        st = self.settings.storage
        run_id, path = claim.run["id"], claim.task["file_path"].replace("\\", "/").lstrip("/")
        log_path = self.settings.runs_dir / run_id / f"{claim.key}.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        self._note_script(claim, path)
        scratch = self.settings.home / "scratch" / claim.lease if st.remote else None
        try:
            script = self.settings.workspace_dir / path
            if scratch is not None:
                folder = path.rpartition("/")[0]
                try:
                    self.rt.workspace.fs.sync_down(folder, scratch / folder)
                except Exception as e:  # noqa: BLE001
                    message = f"Could not copy the script from blob storage: {e}"
                    with log_path.open("ab") as out:
                        out.write(f"{message}\n".encode())
                    return "FAILED", None, message
                script = scratch / path
            return self._spawn(claim, ev, script, log_path)
        finally:
            if scratch is not None:
                shutil.rmtree(scratch, ignore_errors=True)
                if log_path.is_file():
                    st.fs("runs").write_bytes(f"{run_id}/{claim.key}.log", log_path.read_bytes())

    def _note_script(self, claim: Claim, path: str) -> None:
        """Remember exactly which script content this task ran (for the Admin lineage view)."""
        try:
            sha = content_sha(self.rt.workspace.fs.read_bytes(path))
        except Exception:  # noqa: BLE001 - the file check in _spawn reports a missing script properly
            sha = None
        self.queue.note_script(claim, claim.task["file_path"], sha)

    def _env(self, claim: Claim) -> dict[str, str]:
        s = self.settings
        env = {**os.environ,
               "LITEBRICKS_HOME": str(s.home),
               "LITEBRICKS_PRINCIPAL": claim.run["run_as"],
               "LITEBRICKS_RUN_ID": claim.run["id"], "LITEBRICKS_JOB_ID": claim.run["job_id"],
               "LITEBRICKS_TASK_KEY": claim.key,
               "LITEBRICKS_PARAMS": json.dumps({**claim.task["parameters"], **claim.run["parameters"]}),
               "LITEBRICKS_DUCKDB_MEMORY_LIMIT": s.duckdb_memory_limit,
               "LITEBRICKS_DUCKDB_THREADS": str(s.duckdb_threads),
               "POLARS_MAX_THREADS": os.environ.get("POLARS_MAX_THREADS") or str(s.duckdb_threads),
               "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8"}
        if s.storage_uri:       # the task must read and write the same storage as the server
            env["LITEBRICKS_STORAGE_URI"] = s.storage_uri
        return env

    def _spawn(self, claim: Claim, ev: threading.Event, script: Path, log_path: Path) -> Outcome:
        with log_path.open("ab") as out:
            out.write(f"\n=== {utcnow()} | task '{claim.key}' | attempt {claim.attempt} |"
                      f" {claim.task['file_path']} ===\n".encode())
            out.flush()
            try:
                self.rt.jobs.check_script(claim.task["file_path"], must_exist=True, owner=claim.run["run_as"])
            except Exception as e:  # noqa: BLE001
                out.write(f"Task file rejected: {e}\n".encode())
                return "FAILED", None, f"Task file rejected: {e}"
            proc = _popen([sys.executable, "-u", str(script)], cwd=str(script.parent), env=self._env(claim), stdout=out)
            deadline = time.monotonic() + claim.timeout if claim.timeout else None
            while True:
                try:
                    code = proc.wait(timeout=0.25)
                    break
                except subprocess.TimeoutExpired:
                    pass
                if ev.is_set():
                    kill_tree(proc)
                    why = self._why.get(claim.lease, "canceled")
                    text = {"canceled": "run canceled", "stopping": "worker stopping; the task goes back to the queue",
                            "lost": "this worker lost contact; another one took the task"}[why]
                    out.write(f"\n[litebricks] {text}\n".encode())
                    return "STOPPED", None, None
                if deadline and time.monotonic() > deadline:
                    kill_tree(proc)
                    out.write(f"\n[litebricks] timed out after {claim.timeout}s\n".encode())
                    return "TIMED_OUT", None, f"Timed out after {claim.timeout}s"
            if code == 0:
                return "SUCCESS", 0, None
            if code == -getattr(signal, "SIGKILL", 9):
                return "FAILED", code, "Killed by the system, most likely because it used too much memory"
            return "FAILED", code, f"Exited with code {code}"


def _popen(cmd: list[str], **kwargs: Any) -> subprocess.Popen:
    """Start a task process in its own group. On Linux it dies with its worker, and it is the first to go when memory runs out."""
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
        if shutil.which("setpriv"):     # util-linux: without this, a killed worker leaves its task running unseen
            cmd = ["setpriv", "--pdeathsig", "KILL", "--", *cmd]
    proc = subprocess.Popen(cmd, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, **kwargs)
    try:
        Path(f"/proc/{proc.pid}/oom_score_adj").write_text("900")
    except OSError:
        pass                            # not Linux, or already finished
    return proc


def kill_tree(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        try:
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, check=False)
            else:
                os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            proc.kill()
    proc.wait()
