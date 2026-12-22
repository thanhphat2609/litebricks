"""Connections from the outside: the SDK, a job script and the API."""

import sqlite3

import pytest
from conftest import make_user
from fastapi.testclient import TestClient

from litebricks import sdk
from litebricks.api.app import create_app
from litebricks.connections.client import ConnConfig, ConnectionHandle
from litebricks.errors import BadRequest

PW = "p@ss:w/ord#%?&=+ é"  # every character that breaks naive URI building


def sql(rt, p, q, **kw):
    return rt.sql.execute(p, q, catalog="main", schema="default", **kw)


# ================================================================ SDK
@pytest.fixture
def lb(rt, monkeypatch):
    monkeypatch.setattr(sdk, "_rt", rt)
    monkeypatch.setenv("LITEBRICKS_PRINCIPAL", "admin")
    return sdk


def test_sdk_named_and_adhoc(rt, admin, conn, lb):
    assert lb.read_sql("remote", "select count(*) c from orders")["c"][0] == 100
    assert lb.connection("remote").name == "remote"
    h = lb.mysql_connection("db1", "u", PW, "shop", port=3307)
    assert h.type == "mysql" and PW not in repr(h) and "3307" in repr(h)
    s = lb.sqlserver_connection("sql1", "sa", PW, "erp", encrypt=True, trust_server_certificate=True)
    assert "encrypt=true" in s._cfg.connectorx_uri() and s._cfg.port == 1433
    assert lb.postgres_connection("pg1", "u", PW, "d", sslmode="verify-full")._cfg.extras == {"sslmode": "verify-full"}
    with pytest.raises(BadRequest):
        lb.mysql_connection("bad host", "u", "p", "d")
    with pytest.raises(BadRequest):
        lb.postgres_connection("h", "u", "p", "d", sslmode="nope")


def test_job_script_uses_connection_with_owner_privileges(rt, admin, conn, monkeypatch):
    rt.workspace.fs.write_bytes(
        "Users/analyst/pull.py",
        (
            b"import litebricks as lb\n"
            b'df = lb.read_sql("remote", "select customer, count(*) n from orders group by customer")\n'
            b'lb.write_table(df, "main.default.pulled", mode="overwrite")\n'
            b'print("pulled", df.height)\n'
        ),
    )
    u = make_user(
        rt, "analyst", ("CATALOG", "main", ["USE CATALOG"]), ("SCHEMA", "main.default", ["USE SCHEMA", "CREATE TABLE"])
    )
    job = rt.jobs.create_job(u, "pull", [{"task_key": "a", "file_path": "Users/analyst/pull.py"}])
    run = rt.jobs.wait(rt.jobs.run_now(u, job["id"])["id"], 60)
    text = rt.jobs.get_task_log(u, run["id"], "a")["text"]
    assert run["status"] == "FAILED" and "PermissionDenied" in text and "USE CONNECTION" in text
    rt.catalog.grant(admin, "CONNECTION", "remote", "analyst", ["USE CONNECTION"])
    run = rt.jobs.wait(rt.jobs.run_now(u, job["id"])["id"], 60)
    assert run["status"] == "SUCCESS", rt.jobs.get_task_log(u, run["id"], "a")["text"]
    assert "pulled 5" in rt.jobs.get_task_log(u, run["id"], "a")["text"]
    assert rt.tables.read(admin, "main.default.pulled").height == 5


# ================================================================ API
@pytest.fixture
def api(rt):
    c = TestClient(create_app(rt, run_scheduler=False))
    c.headers["Authorization"] = "Bearer " + (rt.settings.home / "admin_token").read_text()
    return c


def test_api_crud_never_leaks_secret(api, db):
    r = api.post(
        "/api/2.1/unity-catalog/connections",
        json={
            "name": "shop",
            "connection_type": "mysql",
            "password": PW,
            "comment": "c",
            "options": {"host": "db1", "database": "shop", "user": "ro"},
        },
    )
    assert r.status_code == 201 and r.json()["password_set"] is True
    bodies = [
        r.text,
        api.get("/api/2.1/unity-catalog/connections").text,
        api.get("/api/2.1/unity-catalog/connections/shop").text,
        api.get("/api/2.1/unity-catalog/permissions/connection/shop").text,
    ]
    assert all(PW not in b and "gAAAA" not in b for b in bodies)
    assert (
        api.patch("/api/2.1/unity-catalog/connections/shop", json={"comment": "new", "options": {"port": 3310}}).json()[
            "options"
        ]["port"]
        == 3310
    )
    assert [t["type"] for t in api.get("/api/2.1/unity-catalog/connection-types").json()["types"]] == [
        "mysql",
        "sqlserver",
        "postgres",
        "sqlite",
    ]
    api.post(
        "/api/2.1/unity-catalog/connections",
        json={"name": "loc", "connection_type": "sqlite", "options": {"path": str(db)}},
    )
    t = api.post("/api/2.1/unity-catalog/connections/loc/test").json()
    assert t["ok"] is True
    assert api.delete("/api/2.1/unity-catalog/connections/shop").status_code == 204
    assert api.get("/api/2.1/unity-catalog/connections/shop").status_code == 404
    bad = api.post(
        "/api/2.1/unity-catalog/connections", json={"name": "x", "connection_type": "mysql", "options": {"host": "h"}}
    )
    assert bad.status_code == 400


def test_api_permissions_for_connection(api, rt, db):
    api.post(
        "/api/2.1/unity-catalog/connections",
        json={"name": "loc", "connection_type": "sqlite", "options": {"path": str(db)}},
    )
    api.post("/api/2.0/users", json={"name": "eve"})
    tok = api.post("/api/2.0/tokens", json={"user": "eve"}).json()["token"]
    h = {"Authorization": f"Bearer {tok}"}
    assert api.get("/api/2.1/unity-catalog/connections", headers=h).json()["connections"] == []
    assert api.post("/api/2.1/unity-catalog/connections/loc/test", headers=h).status_code == 403
    r = api.patch(
        "/api/2.1/unity-catalog/permissions/connection/loc",
        json={"changes": [{"principal": "eve", "add": ["USE CONNECTION"]}]},
    )
    assert r.status_code == 200
    assert api.post("/api/2.1/unity-catalog/connections/loc/test", headers=h).json()["ok"] is True
    assert (
        api.patch(
            "/api/2.1/unity-catalog/permissions/connection/loc",
            headers=h,
            json={"changes": [{"principal": "eve", "add": ["ALL PRIVILEGES"]}]},
        ).status_code
        == 403
    )


def test_sqlite_path_with_spaces_reads_via_fallback(tmp_path):
    d = tmp_path / "dir with spaces"
    d.mkdir()
    f = d / "my remote.db"
    c = sqlite3.connect(f)
    c.execute("create table t(id integer)")
    c.executemany("insert into t values (?)", [(1,), (2,), (3,)])
    c.commit()
    c.close()
    cfg = ConnConfig(type="sqlite", path=str(f))
    assert cfg.sqlite_path_needs_fallback()
    assert not ConnConfig(type="sqlite", path="C:/Users/x/a.db").sqlite_path_needs_fallback()
    assert ConnectionHandle(cfg).read("select id from t order by id")["id"].to_list() == [1, 2, 3]
