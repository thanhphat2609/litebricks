"""Finds old things, once a day or when an admin asks. It never deletes by itself: an admin looks at the list and
approves it, or a part of it.

What it can find: ended runs with their logs, old entries of the query history, and files that tables no longer use
(older versions of the data). It never touches current data, notebooks, volumes, the audit log or external tables.
"""

from __future__ import annotations

import json
import logging
import threading
import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from ..catalog.models import Principal
from ..catalog.store import utcnow
from ..errors import BadRequest, Conflict, PermissionDenied
from . import values

if TYPE_CHECKING:
    from ..runtime import Runtime

log = logging.getLogger("litebricks.cleanup")
KEY = "keep_days"
KEEP_DAYS = (30, 90, 180, 365)
DEFAULT_DAYS = 90
KEEP_RUNS = 20  # the newest runs of each job stay, however old they are
FILE_HOURS = 7 * 24  # a table can be read and restored as it was in this time
DAY = 24 * 3600.0
WORTH_ASKING = 100  # fewer things than this are on the page, but not on Home
DDL = """
CREATE TABLE IF NOT EXISTS cleanups (
    id          TEXT PRIMARY KEY,
    found_at    TEXT NOT NULL,
    found_time  REAL NOT NULL,
    status      TEXT NOT NULL,      -- WAITING (for a yes), LATER, RUNNING, DONE, FAILED
    found       TEXT NOT NULL,
    approved_by TEXT,
    result      TEXT
);
"""
_OLD_RUNS = (
    "SELECT id FROM (SELECT id, status, ended_at, ROW_NUMBER() OVER (PARTITION BY job_id ORDER BY created_at DESC, id)"
    " AS place FROM job_runs) ranked WHERE place>? AND status NOT IN ('PENDING','RUNNING') AND ended_at<?"
)


class Cleanup:
    def __init__(self, rt: Runtime):
        self.rt = rt
        self.store = rt.store
        self.store.register_ddl(DDL)
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    # ================================================================== look
    def look(self) -> dict:
        """Make the list. It replaces an older one that nobody has approved."""
        days = values.get(self.store, KEY) or DEFAULT_DAYS
        before = (datetime.now(UTC) - timedelta(days=days)).isoformat(timespec="seconds")
        now = self.store.now()
        found = {
            "days": days,
            "before": before,
            "runs": len(self.store.query(_OLD_RUNS, (KEEP_RUNS, before))),
            "queries": self.store.query_one("SELECT COUNT(*) n FROM query_history WHERE started_at<?", (before,))["n"],
            "tables": self._tables(),
        }
        with self.store.tx() as c:
            if c.execute("SELECT 1 FROM cleanups WHERE status='RUNNING'").fetchone():
                raise Conflict("A clean-up is running; look again when it is done")
            c.execute("DELETE FROM cleanups WHERE status IN ('WAITING','LATER')")
            c.execute(
                "INSERT INTO cleanups(id, found_at, found_time, status, found) VALUES (?,?,?,'WAITING',?)",
                (uuid.uuid4().hex[:12], utcnow(), now, json.dumps(found)),
            )
        return self._newest()

    def _tables(self) -> list[dict]:
        out = []
        for r in self.store.query(
            "SELECT catalog, schema_name, name, owner FROM tables WHERE table_type='MANAGED'"
            " ORDER BY catalog, schema_name, name"
        ):
            if self._stop.is_set():
                break
            name = f"{r['catalog']}.{r['schema_name']}.{r['name']}"
            try:
                files = self.rt.tables.old_files(name, FILE_HOURS)
            except Exception as e:  # noqa: BLE001 - one broken table must not hide the others
                log.warning("Could not look at %s: %s", name, e)
                continue
            if files:
                out.append({"name": name, "owner": r["owner"], "files": files})
        return out

    def daily(self) -> None:
        """Look once a day; a week after "not now"."""
        last = self._newest()
        wait = 7 * DAY if last and last["status"] == "LATER" else DAY
        if last is None or (last["status"] != "RUNNING" and self.store.now() - last["found_time"] >= wait):
            self.look()

    # ================================================================== the page
    def _newest(self) -> dict | None:
        r = self.store.query_one("SELECT * FROM cleanups ORDER BY found_time DESC LIMIT 1")
        return {**dict(r), "found": json.loads(r["found"]), "result": json.loads(r["result"] or "null")} if r else None

    @staticmethod
    def _admin(p: Principal) -> None:
        if not p.is_admin:
            raise PermissionDenied("Only admins can clean up")

    def state(self, p: Principal) -> dict:
        self._admin(p)
        return {
            "request": self._newest(),
            "keep_days": values.get(self.store, KEY) or DEFAULT_DAYS,
            "choices": list(KEEP_DAYS),
            "keep_runs": KEEP_RUNS,
        }

    def ask(self, p: Principal, keep_days: int | None = None) -> dict:
        self._admin(p)
        if keep_days is not None:
            if keep_days not in KEEP_DAYS:
                raise BadRequest(f"Choose one of {', '.join(map(str, KEEP_DAYS))} days")
            values.put(self.store, KEY, keep_days)
        self.look()
        return self.state(p)

    def waiting(self, p: Principal) -> bool:
        """For Home: enough was found to ask an admin about it."""
        last = self._newest() if p.is_admin else None
        if not last or last["status"] != "WAITING":
            return False
        f = last["found"]
        return f["runs"] + f["queries"] + sum(t["files"] for t in f["tables"]) >= WORTH_ASKING

    def later(self, p: Principal, cid: str) -> dict:
        self._admin(p)
        self.store.execute("UPDATE cleanups SET status='LATER' WHERE id=? AND status='WAITING'", (cid,))
        return self.state(p)

    # ================================================================== delete, after a yes
    def approve(self, p: Principal, cid: str, runs: bool, queries: bool, tables: list[str]) -> dict:
        """Delete the chosen parts of the list that this person has seen."""
        self._admin(p)
        last = self._newest()
        if not last or last["id"] != cid or last["status"] != "WAITING":
            raise Conflict("The list has changed; look at it again")
        unknown = set(tables) - {t["name"] for t in last["found"]["tables"]}
        if unknown:
            raise BadRequest(f"Not on the list: {', '.join(sorted(unknown))}")
        if not (runs or queries or tables):
            raise BadRequest("Choose at least one thing to delete")
        if not self.store.execute(
            "UPDATE cleanups SET status='RUNNING', approved_by=? WHERE id=? AND status='WAITING'", (p.name, cid)
        ):
            raise Conflict("Somebody else has just approved this list")
        chosen = {"runs": runs, "queries": queries, "tables": tables}
        self.store.audit(p.name, "APPROVE_CLEAN_UP", cid, detail=chosen)
        self._thread = threading.Thread(target=self._work, args=(p, last, chosen), name="lb-cleanup", daemon=True)
        self._thread.start()
        return self.state(p)

    def _work(self, p: Principal, request: dict, chosen: dict) -> None:
        before, done, problems = request["found"]["before"], {"runs": 0, "queries": 0, "files": 0}, []
        steps = []
        if chosen["runs"]:
            steps.append(("runs", "Runs", lambda: self._delete_runs(before)))
        if chosen["queries"]:
            steps.append(("queries", "Query history", lambda: self._delete_queries(before)))
        # the same moment as on the list: files that became old since then stay
        hours = FILE_HOURS + int((self.store.now() - request["found_time"]) / 3600) + 1
        for name in chosen["tables"]:
            steps.append(("files", name, lambda n=name: self.rt.tables.vacuum(p, n, hours)["files"]))
        for key, what, step in steps:
            if self._stop.is_set():
                problems.append("The server stopped before everything was done")
                break
            try:
                done[key] += step()
            except Exception as e:  # noqa: BLE001 - go on with the rest, and say so
                log.warning("Clean-up of %s failed", what, exc_info=True)
                problems.append(f"{what}: {e}")
        self.store.execute(
            "UPDATE cleanups SET status=?, result=? WHERE id=?",
            ("FAILED" if problems else "DONE", json.dumps({**done, "problems": problems}), request["id"]),
        )

    def _delete_queries(self, before: str) -> int:
        return self.store.execute("DELETE FROM query_history WHERE started_at<?", (before,))

    def _delete_runs(self, before: str) -> int:
        n = 0
        for r in self.store.query(_OLD_RUNS, (KEEP_RUNS, before)):
            if self._stop.is_set():
                break
            n += self.rt.jobs.forget_run(r["id"], before)
        return n

    # ================================================================== life
    def start(self) -> None:
        self._stop.clear()
        self.store.execute(
            "UPDATE cleanups SET status='FAILED', result=? WHERE status='RUNNING'",
            (json.dumps({"runs": 0, "queries": 0, "files": 0, "problems": ["The server stopped; look again"]}),),
        )

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=30)
