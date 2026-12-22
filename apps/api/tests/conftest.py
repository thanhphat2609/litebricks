import os
import sqlite3
import uuid

import polars as pl
import psycopg2
import pytest

from litebricks.runtime import Runtime

# LITEBRICKS_TEST_AZURE=all runs the WHOLE suite with Delta data on Azure Blob (Azurite or a real account; see
# test_storage.py), one blob prefix per test, removed afterwards.
AZURE_ALL = os.environ.get("LITEBRICKS_TEST_AZURE") == "all"
# LITEBRICKS_TEST_POSTGRES=postgresql://user@host/db runs the WHOLE suite with the metastore in Postgres, one new
# database per test.
POSTGRES = os.environ.get("LITEBRICKS_TEST_POSTGRES")


@pytest.fixture(autouse=True)
def new_metastore(monkeypatch):
    """The next Runtime gets an empty catalog in Postgres. Call it for another one. Without Postgres it does nothing:
    each data folder has its own.
    """
    if not POSTGRES:
        yield lambda: None
        return
    server, names = psycopg2.connect(POSTGRES), []
    server.autocommit = True

    def make() -> None:
        names.append(f"lbtest_{uuid.uuid4().hex[:12]}")
        server.cursor().execute(f"CREATE DATABASE {names[-1]}")
        monkeypatch.setenv("LITEBRICKS_METASTORE_URL", f"{POSTGRES.rpartition('/')[0]}/{names[-1]}")

    make()
    yield make
    for name in names:
        server.cursor().execute(f"DROP DATABASE {name} WITH (FORCE)")
    server.close()


@pytest.fixture
def rt(tmp_path, monkeypatch):
    if AZURE_ALL:
        monkeypatch.setenv(
            "AZURE_STORAGE_CONNECTION_STRING",
            os.environ.get("AZURE_STORAGE_CONNECTION_STRING") or "UseDevelopmentStorage=true",
        )
        r = Runtime.open(tmp_path / "home", storage_uri=f"az://litebricks-test/suite-{uuid.uuid4().hex[:10]}")
    else:
        r = Runtime.open(tmp_path / "home")
    yield r
    if AZURE_ALL:
        r.settings.storage._delete_prefix(r.settings.storage.prefix)
    r.close()


@pytest.fixture
def admin(rt):
    return rt.principal("admin")


def make_user(rt, name, *grants):
    """Create a user; grants are (securable_type, name, [privileges]) tuples applied by admin."""
    rt.catalog.create_user(name)
    a = rt.principal("admin")
    for stype, sname, privs in grants:
        rt.catalog.grant(a, stype, sname, name, privs)
    return rt.principal(name)


# SQL in the schema main.default, for the engine tests
CTX = dict(catalog="main", schema="default")


def sql(rt, p, q, **kw):
    return rt.sql.execute(p, q, **{**CTX, **kw})


def rows(res):
    return [tuple(r) for r in res.rows]


@pytest.fixture
def people(rt, admin):
    rt.tables.write(
        admin, "main.default.people", pl.DataFrame({"id": [1, 2, 3], "name": ["ann", "bob", "cy"], "age": [30, 25, 41]})
    )
    return "main.default.people"


# another database to connect to
@pytest.fixture
def db(tmp_path):
    f = tmp_path / "remote.db"
    c = sqlite3.connect(f)
    c.execute("create table orders(id integer, customer text, amount real)")
    c.executemany("insert into orders values (?,?,?)", [(i, f"c{i % 5}", i * 1.5) for i in range(1, 101)])
    c.commit()
    c.close()
    return f


@pytest.fixture
def conn(rt, admin, db):
    rt.connections.create(admin, "remote", "sqlite", {"path": str(db)}, comment="test db")
    return "remote"
