"""Talking to external databases: URI building, reads (ConnectorX -> Polars), writes/DDL (SQLAlchemy).

A ``ConnectionHandle`` holds the credentials privately and never prints them. Reads go through ConnectorX
(fast, Arrow-based, parallel with ``partition_on``); writes and remote statements go through SQLAlchemy.

VERIFIED end to end here: SQLite. MySQL / SQL Server / PostgreSQL URI construction is unit-tested (including
passwords with special characters) but has NOT been exercised against live servers.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote

import polars as pl

from ..errors import BadRequest

TYPE_INFO: dict[str, dict[str, Any]] = {
    "mysql": {"port": 3306, "label": "MySQL / MariaDB", "extras": []},
    "sqlserver": {"port": 1433, "label": "SQL Server", "extras": ["encrypt", "trust_server_certificate"]},
    "postgres": {"port": 5432, "label": "PostgreSQL", "extras": ["sslmode"]},
    "sqlite": {"port": None, "label": "SQLite file", "extras": []},
}
SQLALCHEMY_DRIVER = {
    "mysql": "mysql+pymysql",
    "sqlserver": "mssql+pymssql",
    "postgres": "postgresql+psycopg2",
    "sqlite": "sqlite",
}
IF_EXISTS = {"append": "append", "replace": "replace", "fail": "fail"}
TEST_TIMEOUT_SECONDS = 20


@dataclass
class ConnConfig:
    type: str
    host: str | None = None
    port: int | None = None
    database: str | None = None
    user: str | None = None
    password: str | None = None
    path: str | None = None  # sqlite
    extras: dict[str, Any] = field(default_factory=dict)

    def sqlite_path_needs_fallback(self) -> bool:
        """ConnectorX passes the SQLite path through URL-encoding without decoding it, so a space (or any
        character that would be percent-encoded) makes the file unopenable."""
        posix = Path(self.path or "").as_posix()
        return quote(posix, safe="/:") != posix

    def connectorx_uri(self) -> str:
        t = self.type
        if t == "sqlite":
            posix = Path(self.path or "").as_posix()
            return "sqlite://" + ("" if posix.startswith("/") else "/") + posix
        auth = quote(self.user or "", safe="")
        if self.password:
            auth += ":" + quote(self.password, safe="")
        host = self.host or ""
        if ":" in host and not host.startswith("["):  # bare IPv6
            host = f"[{host}]"
        base = {"mysql": "mysql", "sqlserver": "mssql", "postgres": "postgresql"}[t]
        uri = f"{base}://{auth}@{host}:{self.port or TYPE_INFO[t]['port']}/{quote(self.database or '', safe='')}"
        params = []
        if t == "sqlserver":
            if "encrypt" in self.extras:
                params.append(f"encrypt={str(bool(self.extras['encrypt'])).lower()}")
            if "trust_server_certificate" in self.extras:
                params.append(f"trust_server_certificate={str(bool(self.extras['trust_server_certificate'])).lower()}")
        if t == "postgres" and self.extras.get("sslmode"):
            params.append(f"sslmode={quote(str(self.extras['sslmode']), safe='')}")
        return uri + ("?" + "&".join(params) if params else "")

    def sqlalchemy_url(self):
        from sqlalchemy.engine import URL

        if self.type == "sqlite":
            return URL.create("sqlite", database=self.path)
        return URL.create(
            SQLALCHEMY_DRIVER[self.type],
            username=self.user,
            password=self.password or None,
            host=self.host,
            port=self.port or TYPE_INFO[self.type]["port"],
            database=self.database,
        )


class ConnectionHandle:
    """A usable connection. Reading with ``read`` returns a Polars DataFrame."""

    def __init__(self, cfg: ConnConfig, name: str | None = None):
        self._cfg = cfg
        self.name = name
        self.type = cfg.type

    def __repr__(self) -> str:  # never include credentials
        target = (
            self._cfg.path
            if self.type == "sqlite"
            else f"{self._cfg.host}:{self._cfg.port or TYPE_INFO[self.type]['port']}/{self._cfg.database}"
        )
        return f"<ConnectionHandle {self.name or 'ad-hoc'} {self.type} {target}>"

    # -- reads ---------------------------------------------------------------
    def read(self, query: str, partition_on: str | None = None, partition_num: int | None = None) -> pl.DataFrame:
        """Run a query on the remote database and return a DataFrame.

        ``partition_on`` (a numeric column) with ``partition_num`` splits the read into parallel queries;
        the query must then be a plain ``SELECT`` that ConnectorX can wrap.
        """
        if not query or not query.strip():
            raise BadRequest("query is empty")
        try:
            if self.type == "sqlite" and self._cfg.sqlite_path_needs_fallback():
                return self._read_sqlalchemy(query)
            return pl.read_database_uri(
                query,
                self._cfg.connectorx_uri(),
                engine="connectorx",
                partition_on=partition_on,
                partition_num=partition_num,
            )
        except Exception as e:  # noqa: BLE001 - surface a clean message, never the URI
            raise BadRequest(f"Remote read failed on {self!r}: {_scrub(str(e), self._cfg)}") from None

    def _read_sqlalchemy(self, query: str) -> pl.DataFrame:
        """Single (unpartitioned) read for SQLite paths ConnectorX cannot open, e.g. paths containing spaces."""
        from sqlalchemy import create_engine

        engine = create_engine(self._cfg.sqlalchemy_url())
        try:
            return pl.read_database(query, connection=engine)
        finally:
            engine.dispose()

    # -- writes / remote statements -----------------------------------------
    def write(self, df: Any, table: str, if_exists: str = "append") -> int:
        """Write a Polars DataFrame to ``table`` on the remote database; returns the row count."""
        if if_exists not in IF_EXISTS:
            raise BadRequest(f"if_exists must be one of {sorted(IF_EXISTS)}")
        if isinstance(df, pl.LazyFrame):
            df = df.collect()
        if not isinstance(df, pl.DataFrame):
            raise BadRequest("write() expects a Polars DataFrame")
        from sqlalchemy import create_engine

        engine = create_engine(self._cfg.sqlalchemy_url())
        try:
            df.write_database(table, connection=engine, engine="sqlalchemy", if_table_exists=IF_EXISTS[if_exists])
        except Exception as e:  # noqa: BLE001
            raise BadRequest(f"Remote write failed on {self!r}: {_scrub(str(e), self._cfg)}") from None
        finally:
            engine.dispose()
        return df.height

    def execute(self, statement: str, params: dict | None = None) -> int:
        """Run a statement (DDL/DML) on the remote database; returns affected rows (-1 if unknown)."""
        from sqlalchemy import create_engine, text

        engine = create_engine(self._cfg.sqlalchemy_url())
        try:
            with engine.begin() as c:
                return c.execute(text(statement), params or {}).rowcount
        except Exception as e:  # noqa: BLE001
            raise BadRequest(f"Remote statement failed on {self!r}: {_scrub(str(e), self._cfg)}") from None
        finally:
            engine.dispose()

    # -- health check --------------------------------------------------------
    def test(self) -> dict:
        """Open a connection and run ``SELECT 1`` with a hard time limit. Never raises."""
        import time

        out: dict = {}

        def work() -> None:
            t0 = time.perf_counter()
            try:
                self.read("SELECT 1")
                out.update(ok=True, message="Connection successful", latency_ms=int((time.perf_counter() - t0) * 1000))
            except Exception as e:  # noqa: BLE001
                out.update(ok=False, message=str(e))

        th = threading.Thread(target=work, daemon=True)
        th.start()
        th.join(TEST_TIMEOUT_SECONDS)
        if th.is_alive():  # ConnectorX cannot be cancelled; the daemon thread dies on its own
            return {
                "ok": False,
                "message": f"No response within {TEST_TIMEOUT_SECONDS}s (host unreachable or firewalled?)",
            }
        return out


def _scrub(message: str, cfg: ConnConfig) -> str:
    """Remove credentials from third-party error text."""
    for secret in (cfg.password, quote(cfg.password or "", safe="")):
        if secret:
            message = message.replace(secret, "***")
    return message
