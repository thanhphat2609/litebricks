"""How busy the queues are: what the Compute page shows."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta


class Load:
    def status(self, queues: list[str]) -> dict:
        """What the Compute page shows: live workers, and per queue how many tasks wait and run."""
        now = self.store.now()
        limit = now - self.lease_seconds
        workers = [
            {
                "id": w["id"],
                "host": w["host"],
                "queues": w["queues"].split(","),
                "concurrency": w["concurrency"],
                "started_at": w["started_at"],
                "running": w["running"],
                **{k: w[k] for k in ("cpus", "memory_total", "memory_available")},
            }
            for w in self.store.query(
                "SELECT w.*, (SELECT COUNT(*) FROM task_runs t WHERE t.worker=w.id AND t.status='RUNNING')"
                " + (SELECT COUNT(*) FROM nb_sessions n WHERE n.worker=w.id AND n.status='RUNNING') running"
                " FROM workers w WHERE heartbeat_at >= ? ORDER BY id",
                (limit,),
            )
        ]
        count = {
            (r["queue"], r["status"]): r["n"]
            for r in self.store.query(
                "SELECT queue, status, COUNT(*) n FROM task_runs WHERE status IN ('QUEUED','RUNNING')"
                " GROUP BY queue, status"
            )
        }
        ready = {
            r["queue"]: r["since"]
            for r in self.store.query(
                "SELECT queue, MIN(available_at) since FROM task_runs WHERE status='QUEUED' AND available_at<=?"
                " GROUP BY queue",
                (now,),
            )
        }
        day = {
            r["queue"]: r
            for r in self.store.query(
                "SELECT queue, COUNT(*) n, AVG(wait_seconds) mean, MAX(wait_seconds) longest FROM task_runs"
                " WHERE started_at>=? AND wait_seconds IS NOT NULL GROUP BY queue",
                ((datetime.now(UTC) - timedelta(days=1)).isoformat(),),
            )
        }
        names = list(dict.fromkeys([*queues, *(q for w in workers for q in w["queues"])]))
        machines = {
            w["host"]: {"name": w["host"], **{k: w.pop(k) for k in ("cpus", "memory_total", "memory_available")}}
            for w in workers
        }
        return {
            "workers": workers,
            "machines": list(machines.values()),
            "queues": [
                {
                    "name": q,
                    "waiting": count.get((q, "QUEUED"), 0),
                    "running": count.get((q, "RUNNING"), 0),
                    "slots": sum(w["concurrency"] for w in workers if q in w["queues"]),
                    "waiting_seconds": now - ready[q] if q in ready else None,
                    "day": {
                        "tasks": day[q]["n"],
                        "mean_wait_seconds": day[q]["mean"],
                        "longest_wait_seconds": day[q]["longest"],
                    }
                    if q in day
                    else None,
                }
                for q in names
            ],
        }

    def heaviest(self, owners: list[str] | None, days: int = 7, limit: int = 5) -> list[dict]:
        """The tasks that used the most memory; ``owners`` limits them to the jobs of these people."""
        mine = f" AND j.owner IN ({','.join('?' * len(owners))})" if owners is not None else ""
        rows = self.store.query(
            "SELECT t.run_id, t.task_key, t.queue, t.sql_memory, t.python_memory, t.started_at, t.ended_at,"
            " j.name job_name FROM task_runs t JOIN job_runs r ON r.id=t.run_id JOIN jobs j ON j.id=r.job_id"
            f" WHERE t.started_at>=? AND COALESCE(t.sql_memory, t.python_memory) IS NOT NULL{mine}"
            " ORDER BY COALESCE(t.sql_memory,0) + COALESCE(t.python_memory,0) DESC LIMIT ?",
            ((datetime.now(UTC) - timedelta(days=days)).isoformat(), *(owners or []), limit),
        )
        return [dict(r) for r in rows]
