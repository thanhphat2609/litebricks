"""Jobs: run Python files from the workspace as tasks, with a DAG, retries, timeouts, cancel and cron.

Execution model
---------------
* A *job* is a list of *tasks*; each task is one ``.py`` file under the workspace directory.
* ``run_now`` (or the scheduler) submits a *run* to the queue (``queue.py``); workers (``worker.py``) execute it: tasks
  whose dependencies succeeded run in parallel, a failed task makes its dependants ``SKIPPED``.
* Every task attempt is a separate OS subprocess (the worker's interpreter) with stdout/stderr appended
  to ``runs/<run_id>/<task_key>.log``. Run context reaches the script through ``LITEBRICKS_*`` env vars
  and the ``litebricks`` SDK.
* Jobs run *as the job owner*: the SDK enforces that principal's catalog privileges. A subprocess is not a
  security sandbox, though; see docs/architecture/overview.md, "Limits".
"""

from __future__ import annotations

import logging
import threading
from datetime import UTC, datetime
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

from croniter import croniter

from ..catalog.models import Principal
from ..engine.sql.query import clean_spill
from ..errors import BadRequest, Conflict
from ..sandbox.docker import prepare
from .checks import JobChecks
from .definitions import JobDefinitions
from .queue import TaskQueue
from .runs import JobRuns
from .schema import DDL
from .worker import Worker

if TYPE_CHECKING:
    from ..notebooks.host import NotebookHost
    from ..runtime import Runtime

log = logging.getLogger("litebricks.jobs")
SCHEDULE_GRACE_SECONDS = 120


class JobService(JobChecks, JobDefinitions, JobRuns):
    def __init__(self, rt: Runtime):
        self.rt = rt
        self.store = rt.store
        self.settings = rt.settings
        self.store.register_ddl(DDL)
        self.store.ensure_columns("jobs", {"yaml_path": "TEXT", "yaml_sha": "TEXT", "parameters": "TEXT"})
        self.store.ensure_columns("job_runs", {"yaml_path": "TEXT", "yaml_sha": "TEXT"})
        self.store.ensure_columns("job_tasks", {"queue": "TEXT"})
        self.store.ensure_columns(
            "task_runs", {"script_path": "TEXT", "script_sha": "TEXT", "host": "TEXT", "worker": "TEXT"}
        )
        self.store.register_ddl(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_jobs_yaml ON jobs(yaml_path) WHERE yaml_path IS NOT NULL;"
        )
        self.queue = TaskQueue(self.store, self.settings.lease_seconds)
        self.worker: Worker | None = None  # the workers inside this process, if any
        self.notebook_host: NotebookHost | None = None
        self._lock = threading.Lock()
        self._upkeep: threading.Thread | None = None
        self._stop = threading.Event()
        self._closed = False

    def start(self, scheduler: bool = True, tick_seconds: float = 10.0) -> None:
        """Server start: take back tasks of dead workers, fire cron schedules, and run tasks here unless workers are
        separate.
        """
        if self._upkeep is None:
            clean_spill(self.settings.home)
            self._stop.clear()
            self._upkeep = threading.Thread(
                target=self._upkeep_loop, args=(tick_seconds, scheduler), name="lb-upkeep", daemon=True
            )
            self._upkeep.start()
        self.ensure_workers()

    def ensure_workers(self) -> None:
        from ..notebooks.host import NotebookHost

        if self.settings.execution != "local":
            return
        with self._lock:
            if self.worker is None and not self._closed:
                self.worker = Worker(self.rt, list(self.settings.queues), self.settings.max_parallel_tasks)
                self.worker.start()
                self.notebook_host = NotebookHost(self.rt, self.settings.max_notebooks)
                self.notebook_host.start()
                prepare(self.rt)

    def shutdown(self) -> None:
        """Tasks running in this process go back to the queue and continue after the next start."""
        with self._lock:
            self._closed = True
        self._stop.set()
        if self.worker:
            self.worker.stop()
            self.notebook_host.stop()
        if self._upkeep:
            self._upkeep.join(timeout=5)
            self._upkeep = None

    def tick(self, now: datetime | None = None) -> list[str]:
        """Fire every job whose cron time fell due within the grace window. Returns new run ids."""
        now = (now or datetime.now(UTC)).astimezone(UTC)
        fired = []
        for row in self.store.query(
            "SELECT id, owner, cron, timezone FROM jobs WHERE cron IS NOT NULL AND schedule_paused=0"
        ):
            try:
                tz = ZoneInfo(row["timezone"])
                due = croniter(row["cron"], now.astimezone(tz)).get_prev(datetime).astimezone(UTC)
            except Exception:  # noqa: BLE001 - one bad schedule must not stop the others
                continue
            if (now - due).total_seconds() > SCHEDULE_GRACE_SECONDS:
                continue
            if self.store.query_one("SELECT 1 FROM job_runs WHERE job_id=? AND status='PENDING'", (row["id"],)):
                continue  # one run is already waiting: a slow job must not pile up scheduled runs
            try:
                run = self.run_now(
                    Principal.system(), row["id"], trigger="SCHEDULE", scheduled_for=due.isoformat(timespec="seconds")
                )
                fired.append(run["id"])
            except (Conflict, BadRequest):
                continue  # already fired for this slot, or script missing
        return fired

    def _upkeep_loop(self, tick_seconds: float, scheduler: bool) -> None:
        wait_for = 0.0
        while not self._stop.wait(wait_for):
            wait_for = min(tick_seconds, max(0.5, self.queue.lease_seconds / 3))
            try:
                self.queue.maintain()
                self.rt.notebooks.maintain(self.queue.lease_seconds)
                if scheduler:
                    self.tick()
            except Exception:  # noqa: BLE001
                log.exception("Scheduler pass failed; trying again")
