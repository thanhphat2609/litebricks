"""Open notebooks. Each has its own Python process (a *session*) that keeps the variables between cells.

The state is in the metastore, as with job tasks: the API adds cells to ``nb_cells``, the session's process runs them
one by one and stores the output, and a worker of the queue ``interactive`` starts and stops those processes
(``host.py``).
"""

from __future__ import annotations

import json
import uuid
from typing import TYPE_CHECKING

from ..catalog.models import Principal
from ..catalog.store import utcnow
from ..errors import BadRequest, NotFound
from .format import SUFFIX, Cell, dump, is_notebook, parse
from .runner import engine_of

if TYPE_CHECKING:
    from ..runtime import Runtime

QUEUE = "interactive"
OPEN = ("QUEUED", "RUNNING")

DDL = """
CREATE TABLE IF NOT EXISTS nb_sessions (
    id           TEXT PRIMARY KEY,
    path         TEXT NOT NULL,
    "user"       TEXT NOT NULL,
    status       TEXT NOT NULL,             -- QUEUED (no free slot yet), RUNNING, CLOSED
    message      TEXT,
    worker       TEXT,
    rev          INTEGER NOT NULL DEFAULT 0,    -- grows with every change; the UI asks for what is newer
    interrupt    INTEGER NOT NULL DEFAULT 0,
    created_at   TEXT NOT NULL,
    heartbeat_at REAL,
    used_at      REAL NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_nb_open ON nb_sessions(path, "user") WHERE status IN ('QUEUED','RUNNING');
CREATE TABLE IF NOT EXISTS nb_cells (
    seq        INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL REFERENCES nb_sessions(id) ON DELETE CASCADE,
    cell_id    TEXT NOT NULL,
    batch      TEXT NOT NULL,               -- "Run all" is one batch: after a failure the rest is not run
    cell       TEXT NOT NULL,
    status     TEXT NOT NULL,               -- QUEUED, RUNNING, SUCCESS, FAILED, CANCELED
    outputs    TEXT NOT NULL DEFAULT '[]',
    rev        INTEGER NOT NULL,
    started_at TEXT,
    ended_at   TEXT
);
CREATE INDEX IF NOT EXISTS idx_nb_cells ON nb_cells(session_id, status);
"""


class NotebookService:
    def __init__(self, rt: Runtime):
        self.rt = rt
        self.store = rt.store
        self.store.register_ddl(DDL)

    # ================================================================== the file
    @staticmethod
    def _path(path: str) -> str:
        path = "/".join(x for x in (path or "").replace("\\", "/").split("/") if x)
        if not is_notebook(path):
            raise BadRequest(f"A notebook file ends in {SUFFIX}")
        return path

    def read(self, p: Principal, path: str) -> dict:
        path = self._path(path)
        cells = parse(self.rt.workspace.read(p, path)["content"])
        return {"path": path, "cells": [{**c.to_dict(), "engine": engine_of(c, self.rt)} for c in cells]}

    def write(self, p: Principal, path: str, cells: list[dict], overwrite: bool = True) -> dict:
        return self.rt.workspace.write(p, self._path(path), dump([Cell(**c) for c in cells]), overwrite)

    # ================================================================== running cells
    def run(self, p: Principal, path: str, cells: list[dict]) -> dict:
        """Queue cells ``{id, kind, source, name, connection}``; starts the notebook's process when it has none."""
        path = self._path(path)
        self.rt.workspace.read(p, path)  # must exist, and the user must be allowed to open it
        todo = [(str(c.pop("id")), Cell(**c)) for c in map(dict, cells)]
        todo = [(i, c) for i, c in todo if c.kind != "markdown" and c.source.strip()]
        if not todo:
            raise BadRequest("Nothing to run: the cell is empty")
        batch = uuid.uuid4().hex
        with self.store.tx() as c:
            row = c.execute(
                "SELECT id FROM nb_sessions WHERE path=? AND \"user\"=? AND status IN ('QUEUED','RUNNING')",
                (path, p.name),
            ).fetchone()
            sid = row["id"] if row else uuid.uuid4().hex[:16]
            if not row:
                c.execute(
                    'DELETE FROM nb_sessions WHERE path=? AND "user"=?', (path, p.name)
                )  # results of the last session
                c.execute(
                    'INSERT INTO nb_sessions(id, path, "user", status, created_at, used_at) VALUES (?,?,?,?,?,?)',
                    (sid, path, p.name, "QUEUED", utcnow(), self.store.now()),
                )
            for cell_id, cell in todo:
                if c.execute(
                    "SELECT 1 FROM nb_cells WHERE session_id=? AND cell_id=? AND status IN ('QUEUED','RUNNING')",
                    (sid, cell_id),
                ).fetchone():
                    continue  # a double click
                c.execute("DELETE FROM nb_cells WHERE session_id=? AND cell_id=?", (sid, cell_id))
                c.execute(
                    "INSERT INTO nb_cells(session_id, cell_id, batch, cell, status, rev) VALUES (?,?,?,?,'QUEUED',?)",
                    (sid, cell_id, batch, json.dumps(cell.to_dict()), self._bump(c, sid)),
                )
        self.rt.jobs.ensure_workers()
        return self.state(p, path)

    def _bump(self, c, sid: str) -> int:
        c.execute("UPDATE nb_sessions SET rev=rev+1, used_at=? WHERE id=?", (self.store.now(), sid))
        return c.execute("SELECT rev FROM nb_sessions WHERE id=?", (sid,)).fetchone()["rev"]

    def _session(self, p: Principal, path: str) -> dict | None:
        return self.store.query_one(
            'SELECT * FROM nb_sessions WHERE path=? AND "user"=? ORDER BY used_at DESC LIMIT 1',
            (self._path(path), p.name),
        )

    def state(self, p: Principal, path: str, session: str | None = None, since: int = 0) -> dict:
        """The session and the cells that changed after ``since`` (everything when the caller knows another session)."""
        s = self._session(p, path)
        if s is None:
            return {"session": None, "cells": []}
        rows = self.store.query(
            "SELECT * FROM nb_cells WHERE session_id=? AND rev>? ORDER BY seq",
            (s["id"], since if session == s["id"] else 0),
        )
        return {
            "session": {k: s[k] for k in ("id", "status", "message", "worker", "rev", "created_at")},
            "cells": [
                {
                    "id": r["cell_id"],
                    "cell": json.loads(r["cell"]),
                    "status": r["status"],
                    "outputs": json.loads(r["outputs"]),
                    "started_at": r["started_at"],
                    "ended_at": r["ended_at"],
                }
                for r in rows
            ],
        }

    def interrupt(self, p: Principal, path: str) -> None:
        """Stop the running cell and forget the waiting ones; the variables stay."""
        s = self._session(p, path)
        if s is None or s["status"] not in OPEN:
            raise NotFound("The notebook is not running")
        with self.store.tx() as c:
            c.execute(
                "UPDATE nb_cells SET status='CANCELED', rev=? WHERE session_id=? AND status='QUEUED'",
                (self._bump(c, s["id"]), s["id"]),
            )
            c.execute("UPDATE nb_sessions SET interrupt=1 WHERE id=?", (s["id"],))

    def close(self, p: Principal, path: str) -> None:
        """End the notebook's process; the next run starts with no variables."""
        s = self._session(p, path)
        if s is not None:
            self.end(s["id"], None)

    # ================================================================== used by the host and the session's process
    def end(self, sid: str, message: str | None) -> None:
        with self.store.tx() as c:
            rev = self._bump(c, sid) if c.execute("SELECT 1 FROM nb_sessions WHERE id=?", (sid,)).fetchone() else 0
            c.execute("UPDATE nb_cells SET status='CANCELED', rev=? WHERE session_id=? AND status='QUEUED'", (rev, sid))
            row = c.execute(
                "SELECT seq, outputs FROM nb_cells WHERE session_id=? AND status='RUNNING'", (sid,)
            ).fetchone()
            if row:
                outputs = json.loads(row["outputs"]) + ([{"type": "error", "text": message}] if message else [])
                c.execute(
                    "UPDATE nb_cells SET status=?, outputs=?, rev=?, ended_at=? WHERE seq=?",
                    ("FAILED" if message else "CANCELED", json.dumps(outputs), rev, utcnow(), row["seq"]),
                )
            c.execute(
                "UPDATE nb_sessions SET status='CLOSED', message=? WHERE id=? AND status<>'CLOSED'", (message, sid)
            )

    def claim(self, worker: str) -> dict | None:
        if self.store.query_one("SELECT 1 FROM nb_sessions WHERE status='QUEUED'") is None:
            return None
        with self.store.tx() as c:
            s = c.execute("SELECT * FROM nb_sessions WHERE status='QUEUED' ORDER BY rowid LIMIT 1").fetchone()
            if s is None:
                return None
            c.execute(
                "UPDATE nb_sessions SET status='RUNNING', worker=?, heartbeat_at=? WHERE id=?",
                (worker, self.store.now(), s["id"]),
            )
            self._bump(c, s["id"])
        return dict(s)

    def heartbeat(self, ids: list[str]) -> None:
        marks = ",".join("?" * len(ids))
        self.store.execute(f"UPDATE nb_sessions SET heartbeat_at=? WHERE id IN ({marks})", (self.store.now(), *ids))

    def maintain(self, lease_seconds: float) -> None:
        """Close sessions whose worker is gone."""
        if self.store.settling(lease_seconds):
            return
        for r in self.store.query(
            "SELECT id FROM nb_sessions WHERE status='RUNNING' AND heartbeat_at<?", (self.store.now() - lease_seconds,)
        ):
            self.end(r["id"], "The worker of this notebook stopped. Run the cells again.")

    def next_cell(self, sid: str) -> tuple[int, Cell] | None:
        row = self.store.query_one("SELECT seq FROM nb_cells WHERE session_id=? AND status='QUEUED' LIMIT 1", (sid,))
        if row is None:
            return None
        with self.store.tx() as c:
            r = c.execute(
                "SELECT seq, cell FROM nb_cells WHERE session_id=? AND status='QUEUED' ORDER BY seq LIMIT 1", (sid,)
            ).fetchone()
            if r is None:
                return None
            c.execute(
                "UPDATE nb_cells SET status='RUNNING', started_at=?, rev=? WHERE seq=?",
                (utcnow(), self._bump(c, sid), r["seq"]),
            )
        return r["seq"], Cell(**json.loads(r["cell"]))

    def progress(self, sid: str, seq: int, outputs: list[dict], status: str = "RUNNING") -> None:
        with self.store.tx() as c:
            rev = self._bump(c, sid)
            c.execute(
                "UPDATE nb_cells SET outputs=?, status=?, rev=?, ended_at=? WHERE seq=? AND status='RUNNING'",
                (json.dumps(outputs), status, rev, None if status == "RUNNING" else utcnow(), seq),
            )
            if status in ("FAILED", "CANCELED"):
                c.execute(
                    "UPDATE nb_cells SET status='CANCELED', rev=? WHERE session_id=? AND status='QUEUED'"
                    " AND batch=(SELECT batch FROM nb_cells WHERE seq=?)",
                    (rev, sid, seq),
                )

    def counts(self) -> dict[str, int]:
        return {
            r["status"]: r["n"]
            for r in self.store.query(
                "SELECT status, COUNT(*) n FROM nb_sessions WHERE status IN ('QUEUED','RUNNING') GROUP BY status"
            )
        }
