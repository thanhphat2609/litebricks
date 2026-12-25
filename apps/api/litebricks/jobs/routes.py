"""Which worker took which task: one row for every time a worker takes a task, so a task that moved to another worker
shows both. The queue writes the rows in the same transaction as the task's state; Admin > Routing reads them.
"""

from __future__ import annotations

from ..errors import NotFound

DAY = 24 * 3600.0
RUNS = 30  # the newest runs that the page offers
MOVED = ("LOST", "RETURNED")  # its worker died, or was stopped: another one takes the task
DDL = """
CREATE TABLE IF NOT EXISTS task_routes (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id     TEXT NOT NULL REFERENCES job_runs(id) ON DELETE CASCADE,
    task_key   TEXT NOT NULL,
    lease      TEXT NOT NULL,
    queue      TEXT NOT NULL,
    worker     TEXT NOT NULL,
    host       TEXT NOT NULL,
    attempt    INTEGER NOT NULL,
    ready_at   REAL NOT NULL,       -- a worker could take it from now on
    taken_at   REAL NOT NULL,
    busy       INTEGER NOT NULL,    -- tasks on this worker at that moment, with this one
    places     INTEGER,             -- how many it runs at the same time
    ended_at   REAL,
    outcome    TEXT,                -- a final state of the task, or LOST or RETURNED
    message    TEXT
);
CREATE INDEX IF NOT EXISTS idx_task_routes_run ON task_routes(run_id);
CREATE INDEX IF NOT EXISTS idx_task_routes_taken ON task_routes(taken_at);
CREATE INDEX IF NOT EXISTS idx_task_routes_lease ON task_routes(lease);
"""


class Routes:
    # ================================================================== write
    def _taken(self, c, task: dict, lease: str, attempt: int, worker: str, host: str) -> None:
        """Call this when the task is already RUNNING on the worker."""
        busy = c.execute("SELECT COUNT(*) n FROM task_runs WHERE worker=? AND status='RUNNING'", (worker,)).fetchone()
        places = c.execute("SELECT concurrency n FROM workers WHERE id=?", (worker,)).fetchone()
        c.execute(
            "INSERT INTO task_routes(run_id, task_key, lease, queue, worker, host, attempt, ready_at, taken_at, busy,"
            " places) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (
                *(task["run_id"], task["task_key"], lease, task["queue"], worker, host, attempt),
                *(task["available_at"], self.store.now(), busy["n"], places["n"] if places else None),
            ),
        )

    def _left(self, c, lease: str, outcome: str, message: str | None = None) -> None:
        c.execute(
            "UPDATE task_routes SET ended_at=?, outcome=?, message=? WHERE lease=?",
            (self.store.now(), outcome, message, lease),
        )

    # ================================================================== read
    def routing(self, queues: list[str], days: int) -> dict:
        """What waits and runs now, what each machine did in the last days, and the newest runs."""
        status = self.status(queues)
        workers = [w for w in status["workers"] if set(w["queues"]) & set(queues)]
        running = self.store.query(
            "SELECT t.run_id, t.task_key, t.worker, j.name job_name FROM task_runs t JOIN job_runs r ON r.id=t.run_id"
            " JOIN jobs j ON j.id=r.job_id WHERE t.status='RUNNING' ORDER BY t.started_at, t.task_key"
        )
        return {
            "queues": [
                {k: q[k] for k in ("name", "waiting", "running", "slots")}
                for q in status["queues"]
                if q["name"] in queues  # open notebooks have a queue of their own
            ],
            "workers": [{**w, "tasks": [dict(t) for t in running if t["worker"] == w["id"]]} for w in workers],
            "machines": self._machines(workers, days),
            "runs": self._routed_runs(),
        }

    def _machines(self, workers: list[dict], days: int) -> list[dict]:
        def empty(name: str, online: bool) -> dict:
            numbers = {"tasks": 0, "failed": 0, "moved": 0, "waited": 0.0, "busy_seconds": 0.0}
            return {"name": name, "online": online, "queues": {}, **numbers}

        now = self.store.now()
        out = {w["host"]: empty(w["host"], True) for w in workers}
        for r in self.store.query(
            "SELECT host, queue, COUNT(*) n, SUM(CASE WHEN outcome IN ('FAILED','TIMED_OUT') THEN 1 ELSE 0 END) failed,"
            " SUM(CASE WHEN outcome IN ('LOST','RETURNED') THEN 1 ELSE 0 END) moved,"
            " SUM(taken_at - ready_at) waited, SUM(COALESCE(ended_at, ?) - taken_at) busy_seconds"
            " FROM task_routes WHERE taken_at>=? GROUP BY host, queue ORDER BY host, queue",
            (now, now - days * DAY),
        ):
            m = out.setdefault(r["host"], empty(r["host"], False))
            m["queues"][r["queue"]] = r["n"]
            m["tasks"] += r["n"]
            for k in ("failed", "moved"):
                m[k] += int(r[k])  # Postgres adds up whole numbers as decimals
            for k in ("waited", "busy_seconds"):
                m[k] += r[k]
        for m in out.values():
            waited = m.pop("waited")
            m["mean_wait_seconds"] = max(0.0, waited / m["tasks"]) if m["tasks"] else None
        return sorted(out.values(), key=lambda m: m["name"])

    def _routed_runs(self) -> list[dict]:
        runs = [
            dict(r) | {"machines": {}, "moved": 0}
            for r in self.store.query(
                "SELECT r.id, r.status, r.created_at, j.name job_name FROM job_runs r JOIN jobs j ON j.id=r.job_id"
                " WHERE EXISTS (SELECT 1 FROM task_routes t WHERE t.run_id=r.id)"
                " ORDER BY r.created_at DESC, r.id LIMIT ?",
                (RUNS,),
            )
        ]
        by_id = {r["id"]: r for r in runs}
        for t in self.store.query(
            "SELECT run_id, host, outcome, COUNT(*) n FROM task_routes"
            f" WHERE run_id IN ({','.join('?' * len(runs)) or 'NULL'}) GROUP BY run_id, host, outcome ORDER BY host",
            list(by_id),
        ):
            run = by_id[t["run_id"]]
            run["machines"][t["host"]] = run["machines"].get(t["host"], 0) + t["n"]
            run["moved"] += t["n"] if t["outcome"] in MOVED else 0
        return runs

    def route(self, run_id: str) -> dict:
        """Every step of one run, in order of time, and the tasks as they are now."""
        run = self.store.query_one(
            "SELECT r.id, r.job_id, r.status, j.name job_name FROM job_runs r JOIN jobs j ON j.id=r.job_id"
            " WHERE r.id=?",
            (run_id,),
        )
        if run is None:
            raise NotFound(f"Run '{run_id}' does not exist")
        steps = self.store.query(
            "SELECT id, task_key, queue, worker, host, attempt, ready_at, taken_at, busy, places, ended_at, outcome,"
            " message FROM task_routes WHERE run_id=? ORDER BY taken_at, id",
            (run_id,),
        )
        tasks = self.store.query("SELECT task_key, status, queue, message FROM task_runs WHERE run_id=?", (run_id,))
        return {
            **dict(run),
            "now": self.store.now(),
            "steps": [dict(s) for s in steps],
            "tasks": [dict(t) for t in tasks],
        }
