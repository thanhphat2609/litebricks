"""SQLite: one file, one VM. One connection per operation (WAL mode), explicit transactions."""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Iterator
from contextlib import closing, contextmanager, suppress
from pathlib import Path


class Sqlite:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as conn:
            conn.execute("PRAGMA journal_mode=WAL")

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=30000")
        return conn

    def create(self, ddl: str) -> None:
        with closing(self._connect()) as conn:
            conn.executescript(ddl)

    def add_columns(self, table: str, columns: dict[str, str]) -> None:
        with closing(self._connect()) as conn:
            have = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
            for col, decl in columns.items():
                if col not in have:
                    try:
                        conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
                    except sqlite3.OperationalError as e:
                        if "duplicate column" not in str(e):  # the server and a worker may start at the same moment
                            raise

    def now(self) -> float:
        return time.time()

    def up_since(self) -> float:
        return 0.0  # a file is never down

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        with closing(self._connect()) as conn:
            try:
                conn.execute("BEGIN IMMEDIATE")
                yield conn
                conn.execute("COMMIT")
            except BaseException:
                with suppress(sqlite3.Error):
                    conn.execute("ROLLBACK")
                raise

    def query(self, sql: str, params: tuple) -> list[sqlite3.Row]:
        with closing(self._connect()) as conn:
            return conn.execute(sql, params).fetchall()

    def close(self) -> None:
        pass
