"""The API job scripts use:  ``import litebricks as lb``.

    df = lb.sql("SELECT * FROM main.default.orders WHERE amount > 10")   # -> polars.DataFrame (DuckDB)
    lf = lb.table("main.default.orders")                                  # -> polars.LazyFrame
    lb.write_table(df, "main.default.big_orders", mode="overwrite")
    day = lb.param("day", "2024-01-01")

Inside a job the identity is the job owner (LITEBRICKS_PRINCIPAL); outside a job (local development with
LITEBRICKS_HOME set) it defaults to ``admin``. Tables read in this process are recorded as lineage sources
for the next write unless ``sources=`` is passed explicitly.
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any

import polars as pl

from .runtime import DEFAULT_ADMIN, DEFAULT_CATALOG, DEFAULT_SCHEMA, Runtime

_lock = threading.Lock()
_rt: Runtime | None = None
_ctx = {"catalog": DEFAULT_CATALOG, "schema": DEFAULT_SCHEMA}
_read: list[str] = []


def runtime() -> Runtime:
    global _rt
    with _lock:
        if _rt is None:
            _rt = Runtime.open(os.environ.get("LITEBRICKS_HOME"))
        return _rt


def current_user() -> str:
    return os.environ.get("LITEBRICKS_PRINCIPAL", DEFAULT_ADMIN)


def _principal():
    return runtime().principal(current_user())


def run_id() -> str | None:
    return os.environ.get("LITEBRICKS_RUN_ID")


def use(catalog: str | None = None, schema: str | None = None) -> None:
    """Set the default catalog/schema for unqualified names."""
    if catalog:
        _ctx["catalog"] = catalog
    if schema:
        _ctx["schema"] = schema


def _qualified(name: str) -> str:
    parts = name.split(".")
    if len(parts) == 3:
        return name
    if len(parts) == 2:
        return f"{_ctx['catalog']}.{name}"
    if len(parts) == 1:
        return f"{_ctx['catalog']}.{_ctx['schema']}.{name}"
    raise ValueError(f"Invalid table name '{name}'")


def sql(query: str, catalog: str | None = None, schema: str | None = None) -> pl.DataFrame:
    """Run a SELECT/WITH query on DuckDB and return a Polars DataFrame."""
    srcs: list[str] = []
    tbl = runtime().sql.query_arrow(
        _principal(), query, catalog or _ctx["catalog"], schema or _ctx["schema"], sources_out=srcs
    )
    _read.extend(srcs)
    return pl.from_arrow(tbl)


def execute(statement: str, catalog: str | None = None, schema: str | None = None) -> dict:
    """Run any supported SQL statement (DDL/DML/GRANT/...); returns the API-shaped result dict."""
    res = runtime().sql.execute(
        _principal(),
        statement,
        catalog or _ctx["catalog"],
        schema or _ctx["schema"],
        entity_type="JOB" if run_id() else "SQL",
        entity_id=run_id(),
    )
    return res.to_dict()


def table(name: str, version: int | str | None = None) -> pl.LazyFrame:
    """Lazy Polars scan of a catalog table (supports Delta time travel via version=)."""
    fn = _qualified(name)
    lf = runtime().tables.scan(_principal(), fn, version)
    _read.append(fn)
    return lf


def read_table(name: str, version: int | str | None = None) -> pl.DataFrame:
    return table(name, version).collect()


def write_table(
    df: Any, name: str, mode: str = "append", overwrite_schema: bool = False, sources: list[str] | None = None
) -> dict:
    """Write a Polars/Arrow/pandas frame to a managed Delta table (created if missing)."""
    fn = _qualified(name)
    srcs = sources if sources is not None else list(dict.fromkeys(_read))
    return runtime().tables.write(
        _principal(),
        fn,
        df,
        mode=mode,
        overwrite_schema=overwrite_schema,
        sources=srcs,
        entity_type="JOB" if run_id() else "SDK",
        entity_id=run_id(),
    )


def params() -> dict:
    """All parameters passed to this task (job params merged with run params)."""
    raw = os.environ.get("LITEBRICKS_PARAMS")
    return json.loads(raw) if raw else {}


def param(name: str, default: Any = None) -> Any:
    return params().get(name, default)


def volume_path(path: str, write: bool = False) -> Path:
    """Resolve /Volumes/<catalog>/<schema>/<volume>/... to a real local path after a privilege check."""
    p = runtime().catalog.resolve_volume_path(_principal(), path, write=write)
    if write:
        p.parent.mkdir(parents=True, exist_ok=True)
        import atexit

        atexit.register(runtime().settings.storage.flush_uploads)  # blob volumes: upload what the script wrote
    return p


# ---------------------------------------------------------------- external databases
def connection(name: str):
    """Open a stored connection (needs USE CONNECTION). Credentials stay inside the handle.

    c = lb.connection("sales_mysql")
    df = c.read("SELECT * FROM orders WHERE day = '2024-01-01'")   # -> polars.DataFrame
    c.write(df, "orders_copy", if_exists="replace")
    c.execute("DELETE FROM staging WHERE day < '2024-01-01'")
    """
    handle = runtime().connections.open(_principal(), name)
    plain_read = handle.read

    def read(*args, **kwargs):  # a read from an external database is a lineage source for what is written next
        result = plain_read(*args, **kwargs)
        _read.append(f"connection:{name}")
        return result

    handle.read = read
    return handle


def read_sql(name: str, query: str, partition_on: str | None = None, partition_num: int | None = None) -> pl.DataFrame:
    """Shortcut for ``lb.connection(name).read(query)``. ``partition_on`` + ``partition_num`` read in parallel."""
    return connection(name).read(query, partition_on=partition_on, partition_num=partition_num)


def mysql_connection(host: str, user: str, password: str | None, database: str, port: int = 3306):
    """Ad-hoc MySQL/MariaDB handle from literal credentials. Prefer stored connections: passwords written in
    code end up in the workspace files and job logs."""
    from .connections.service import ConnectionService

    return ConnectionService.adhoc("mysql", host, user, password, database, port)


def sqlserver_connection(
    host: str,
    user: str,
    password: str | None,
    database: str,
    port: int = 1433,
    encrypt: bool | None = None,
    trust_server_certificate: bool | None = None,
):
    """Ad-hoc SQL Server handle (see ``mysql_connection`` for the caveat about literal passwords)."""
    from .connections.service import ConnectionService

    return ConnectionService.adhoc(
        "sqlserver",
        host,
        user,
        password,
        database,
        port,
        encrypt=encrypt,
        trust_server_certificate=trust_server_certificate,
    )


def postgres_connection(
    host: str, user: str, password: str | None, database: str, port: int = 5432, sslmode: str | None = None
):
    """Ad-hoc PostgreSQL handle (see ``mysql_connection`` for the caveat about literal passwords)."""
    from .connections.service import ConnectionService

    return ConnectionService.adhoc("postgres", host, user, password, database, port, sslmode=sslmode)
