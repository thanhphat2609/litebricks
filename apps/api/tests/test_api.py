import time

import pytest
from fastapi.testclient import TestClient

from litebricks.__main__ import main
from litebricks.api.app import create_app


@pytest.fixture
def client(rt):
    app = create_app(rt, run_scheduler=False)
    c = TestClient(app)
    token = (rt.settings.home / "admin_token").read_text()
    c.headers["Authorization"] = f"Bearer {token}"
    c.rt = rt
    return c


def as_user(client, name, is_admin=False):
    assert client.post("/api/2.0/users", json={"name": name, "is_admin": is_admin}).status_code == 201
    tok = client.post("/api/2.0/tokens", json={"user": name}).json()["token"]
    return {"Authorization": f"Bearer {tok}"}


def sql(client, statement, headers=None, **kw):
    return client.post(
        "/api/2.0/sql/statements",
        json={"statement": statement, "catalog": "main", "schema": "default", **kw},
        headers=headers,
    )


# ================================================================ auth
def test_auth_required_and_errors_shaped(rt):
    c = TestClient(create_app(rt, run_scheduler=False))
    r = c.get("/api/2.1/unity-catalog/catalogs")
    assert r.status_code == 401 and r.json()["error_code"] == "UNAUTHENTICATED"
    r = c.get("/api/2.1/unity-catalog/catalogs", headers={"Authorization": "Bearer lbt_nope"})
    assert r.status_code == 401
    assert c.get("/api/health").json()["status"] == "ok"  # health stays open


def test_token_lifecycle_and_expiry(client):
    h = as_user(client, "alice")
    me = client.get("/api/2.0/me", headers=h).json()
    assert me["name"] == "alice" and not me["is_admin"] and me["home"] == "Users/alice"
    tok = client.post("/api/2.0/tokens", json={"user": "alice", "lifetime_seconds": 1}).json()["token"]
    time.sleep(1.2)
    assert client.get("/api/2.0/me", headers={"Authorization": f"Bearer {tok}"}).status_code == 401
    # a plain user cannot mint tokens for someone else, nor create users
    assert client.post("/api/2.0/tokens", json={"user": "admin"}, headers=h).status_code == 403
    assert client.post("/api/2.0/users", json={"name": "x"}, headers=h).status_code == 403
    # tokens are stored hashed
    assert client.rt.store.query("SELECT * FROM tokens WHERE token_hash LIKE 'lbt_%'") == []
    # alice also has the expired token above: revoke the one that h uses
    tid = next(t["id"] for t in client.get("/api/2.0/tokens", headers=h).json()["tokens"] if not t["expires_at"])
    assert client.delete(f"/api/2.0/tokens/{tid}", headers=h).status_code == 204
    assert client.get("/api/2.0/me", headers=h).status_code == 401


def test_cli_refuses_no_auth_on_public_host(capsys):
    assert main(["serve", "--no-auth", "--host", "0.0.0.0"]) == 2
    assert "Refusing" in capsys.readouterr().err


def test_auth_disabled_acts_as_admin(tmp_path):
    from litebricks.config import load_settings
    from litebricks.runtime import Runtime

    rt = Runtime(load_settings(tmp_path / "h", auth_disabled=True))
    try:
        assert TestClient(create_app(rt, run_scheduler=False)).get("/api/2.0/me").json()["is_admin"] is True
    finally:
        rt.close()


# ================================================================ unity catalog
def test_uc_crud_flow(client):
    assert client.post("/api/2.1/unity-catalog/catalogs", json={"name": "sales", "comment": "c"}).status_code == 201
    assert (
        client.post("/api/2.1/unity-catalog/schemas", json={"catalog_name": "sales", "name": "raw"}).status_code == 201
    )
    names = [c["name"] for c in client.get("/api/2.1/unity-catalog/catalogs").json()["catalogs"]]
    assert names == ["main", "sales"]
    assert sql(client, "CREATE TABLE sales.raw.t AS SELECT 1 id, 'a' v").status_code == 200
    t = client.get("/api/2.1/unity-catalog/tables/sales.raw.t").json()
    assert [c["name"] for c in t["columns"]] == ["id", "v"] and t["table_type"] == "MANAGED" and t["version"] == 0
    prev = client.get("/api/2.1/unity-catalog/tables/sales.raw.t/preview").json()
    assert prev["rows"] == [[1, "a"]]
    assert client.get("/api/2.1/unity-catalog/tables/sales.raw.t/history").json()["history"][0]["version"] == 0
    r = client.patch("/api/2.1/unity-catalog/tables/sales.raw.t", json={"comment": "hi"})
    assert r.json()["comment"] == "hi"
    assert client.delete("/api/2.1/unity-catalog/catalogs/sales").status_code == 409  # not empty
    assert client.delete("/api/2.1/unity-catalog/catalogs/sales?force=true").status_code == 204
    assert client.get("/api/2.1/unity-catalog/catalogs/sales").status_code == 404


def test_view_columns_and_lineage_endpoint(client):
    sql(client, "CREATE TABLE a AS SELECT 1 x, 2 y")
    sql(client, "CREATE VIEW v AS SELECT x FROM a")
    v = client.get("/api/2.1/unity-catalog/tables/main.default.v").json()
    assert v["table_type"] == "VIEW" and [c["name"] for c in v["columns"]] == ["x"]
    lin = client.get("/api/2.1/unity-catalog/tables/main.default.v/lineage").json()
    assert lin["upstream"][0]["name"] == "main.default.a"


def test_permissions_endpoint_and_enforcement(client):
    sql(client, "CREATE TABLE t AS SELECT 1 id")
    h = as_user(client, "bob")
    assert client.get("/api/2.1/unity-catalog/catalogs", headers=h).json()["catalogs"] == []
    assert sql(client, "SELECT * FROM t", headers=h).status_code == 403
    for stype, name, priv in [
        ("catalog", "main", "USE CATALOG"),
        ("schema", "main.default", "USE SCHEMA"),
        ("table", "main.default.t", "SELECT"),
    ]:
        r = client.patch(
            f"/api/2.1/unity-catalog/permissions/{stype}/{name}",
            json={"changes": [{"principal": "bob", "add": [priv]}]},
        )
        assert r.status_code == 200, r.text
    assert sql(client, "SELECT * FROM t", headers=h).json()["rows"] == [[1]]
    # bob can neither grant nor modify
    r = client.patch(
        "/api/2.1/unity-catalog/permissions/table/main.default.t",
        headers=h,
        json={"changes": [{"principal": "bob", "add": ["MODIFY"]}]},
    )
    assert r.status_code == 403
    assert sql(client, "DELETE FROM t", headers=h).status_code == 403
    client.patch(
        "/api/2.1/unity-catalog/permissions/table/main.default.t",
        json={"changes": [{"principal": "bob", "remove": ["SELECT"]}]},
    )
    assert sql(client, "SELECT * FROM t", headers=h).status_code == 403


def test_register_external_table_validates_delta(client, tmp_path):
    r = client.post("/api/2.1/unity-catalog/tables", json={"name": "main.default.e", "storage_location": str(tmp_path)})
    assert r.status_code == 400 and "Delta" in r.json()["message"]
    import polars as pl

    pl.DataFrame({"a": [1, 2]}).write_delta(str(tmp_path / "d"))
    r = client.post(
        "/api/2.1/unity-catalog/tables", json={"name": "main.default.e", "storage_location": str(tmp_path / "d")}
    )
    assert r.status_code == 201 and r.json()["table_type"] == "EXTERNAL"
    assert sql(client, "SELECT count(*) FROM e").json()["rows"] == [[2]]


# ================================================================ SQL
def test_sql_endpoint_shape_errors_and_session(client):
    r = sql(client, "SELECT 1 AS a, 'x' AS b")
    body = r.json()
    assert body["columns"] == [{"name": "a", "type": "INTEGER"}, {"name": "b", "type": "VARCHAR"}]
    assert body["rows"] == [[1, "x"]] and body["statement_type"] == "SELECT" and body["query_id"]
    bad = sql(client, "SELEC 1")
    assert bad.status_code == 400 and bad.json()["error_code"] == "BAD_REQUEST"
    assert sql(client, "SELECT * FROM nope").status_code == 404
    u = client.post("/api/2.0/sql/statements", json={"statement": "USE CATALOG main; USE SCHEMA main.default"}).json()
    assert u["session"] == {"catalog": "main", "schema": "default"}
    assert client.get("/api/2.0/sql/history").json()["queries"][0]["status"] in ("FINISHED", "FAILED")
    assert sql(client, "SELECT * FROM range(100)", row_limit=5).json()["truncated"] is True


# ================================================================ volumes: upload CSV -> query -> table
def test_upload_csv_to_volume_then_ctas(client):
    sql(client, "CREATE VOLUME landing")
    csv = b"id,city\n1,Hanoi\n2,Saigon\n3,Hue\n"
    r = client.put("/api/2.0/fs/upload", params={"path": "/Volumes/main/default/landing/cities.csv"}, content=csv)
    assert r.status_code == 201 and r.json()["size"] == len(csv)
    listing = client.get("/api/2.0/fs/list", params={"path": "/Volumes/main/default/landing"}).json()["files"]
    assert [f["name"] for f in listing] == ["cities.csv"]
    r = sql(client, "CREATE TABLE cities AS SELECT * FROM read_csv('/Volumes/main/default/landing/cities.csv')")
    assert r.json()["rows_affected"] == 3
    assert sql(client, "SELECT city FROM cities ORDER BY id").json()["rows"] == [["Hanoi"], ["Saigon"], ["Hue"]]
    dl = client.get("/api/2.0/fs/download", params={"path": "/Volumes/main/default/landing/cities.csv"})
    assert dl.content == csv
    assert client.put(
        "/api/2.0/fs/upload", params={"path": "/Volumes/main/default/landing/../../x"}, content=b"x"
    ).status_code in (400, 403)
    assert client.delete("/api/2.0/fs", params={"path": "/Volumes/main/default/landing/cities.csv"}).status_code == 204


def test_volume_access_denied_for_other_user(client):
    sql(client, "CREATE VOLUME landing")
    h = as_user(client, "eve")
    r = client.get("/api/2.0/fs/list", params={"path": "/Volumes/main/default/landing"}, headers=h)
    assert r.status_code == 403


# ================================================================ workspace + jobs end to end
def test_workspace_and_job_lifecycle_via_api(client):
    code = (
        "import litebricks as lb\n"
        'df = lb.sql("SELECT 41 + 1 AS answer")\n'
        'lb.write_table(df, "main.default.answer", mode="overwrite")\n'
        'print("greeting:", lb.param("greeting", "none"))\n'
    )
    assert client.put("/api/2.0/workspace/file", json={"path": "etl/answer.py", "content": code}).status_code == 200
    listing = client.get("/api/2.0/workspace/list", params={"path": "etl"}).json()["objects"]
    assert [o["name"] for o in listing] == ["answer.py"]
    assert client.get("/api/2.0/workspace/file", params={"path": "etl/answer.py"}).json()["content"] == code

    r = client.post(
        "/api/2.1/jobs",
        json={
            "name": "answer-job",
            "tasks": [{"task_key": "main", "file_path": "etl/answer.py"}],
            "schedule": {"cron": "0 3 * * *", "timezone": "Asia/Ho_Chi_Minh"},
        },
    )
    assert r.status_code == 201, r.text
    job = r.json()
    assert job["schedule"] == {"cron": "0 3 * * *", "timezone": "Asia/Ho_Chi_Minh", "paused": False}

    run = client.post(f"/api/2.1/jobs/{job['id']}/run-now", json={"parameters": {"greeting": "xin chao"}})
    assert run.status_code == 202
    rid = run.json()["id"]
    for _ in range(300):
        st = client.get(f"/api/2.1/jobs/runs/{rid}").json()
        if st["status"] not in ("PENDING", "RUNNING"):
            break
        time.sleep(0.1)
    assert st["status"] == "SUCCESS", client.get(f"/api/2.1/jobs/runs/{rid}/tasks/main/log").json()
    log = client.get(f"/api/2.1/jobs/runs/{rid}/tasks/main/log").json()
    assert "greeting: xin chao" in log["text"]
    assert sql(client, "SELECT answer FROM answer").json()["rows"] == [[42]]
    assert [r["id"] for r in client.get("/api/2.1/jobs/runs", params={"job_id": job["id"]}).json()["runs"]] == [rid]
    assert client.get("/api/2.1/jobs").json()["jobs"][0]["last_run"]["status"] == "SUCCESS"

    # partial update: remove the schedule, keep everything else
    upd = client.patch(f"/api/2.1/jobs/{job['id']}", json={"name": "renamed", "schedule": None}).json()
    assert upd["name"] == "renamed" and upd["schedule"] is None and len(upd["tasks"]) == 1
    assert client.delete(f"/api/2.1/jobs/{job['id']}").status_code == 204
    assert client.get(f"/api/2.1/jobs/{job['id']}").status_code == 404


def test_job_validation_errors_over_api(client):
    r = client.post("/api/2.1/jobs", json={"name": "x", "tasks": [{"task_key": "a", "file_path": "missing.py"}]})
    assert r.status_code == 400
    r = client.post("/api/2.1/jobs", json={"name": "x", "tasks": []})
    assert r.status_code == 400
    r = client.post("/api/2.1/jobs", json={"name": "x"})
    assert r.status_code == 422  # schema validation by FastAPI


def test_non_admin_workspace_and_job_isolation_via_api(client):
    client.put("/api/2.0/workspace/file", json={"path": "shared/admin.py", "content": "print(1)"})
    h = as_user(client, "dev")
    assert client.get("/api/2.0/workspace/file", params={"path": "shared/admin.py"}, headers=h).status_code == 403
    assert (
        client.put(
            "/api/2.0/workspace/file", json={"path": "Users/dev/a.py", "content": "print(2)"}, headers=h
        ).status_code
        == 200
    )
    r = client.post(
        "/api/2.1/jobs", headers=h, json={"name": "evil", "tasks": [{"task_key": "a", "file_path": "shared/admin.py"}]}
    )
    assert r.status_code == 403
    r = client.post(
        "/api/2.1/jobs", headers=h, json={"name": "fine", "tasks": [{"task_key": "a", "file_path": "Users/dev/a.py"}]}
    )
    assert r.status_code == 201
    assert client.get("/api/2.1/jobs", headers=as_user(client, "other")).json()["jobs"] == []


def test_workspace_path_traversal_via_api(client):
    r = client.get("/api/2.0/workspace/file", params={"path": "../metastore.db"})
    assert r.status_code == 403
    r = client.put("/api/2.0/workspace/file", json={"path": "../x.py", "content": "x"})
    assert r.status_code == 403


# ================================================================ misc
def test_compute_and_audit_admin_only(client):
    c = client.get("/api/2.0/compute").json()
    assert {e["name"] for e in c["engines"]} == {"DuckDB", "Polars", "delta-rs"} and c["data_home"]
    assert client.get("/api/2.0/audit").json()["events"]
    h = as_user(client, "u")
    assert client.get("/api/2.0/audit", headers=h).status_code == 403
    assert client.get("/api/2.0/compute", headers=h).json()["data_home"] is None


def test_root_without_built_ui_is_informative(client):
    r = client.get("/")
    assert r.status_code == 200 and "LiteBricks" in r.text


def test_built_ui_is_compressed_and_cached(rt, tmp_path, monkeypatch):
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<html>app</html>")
    (tmp_path / "assets" / "app-1a2b.js").write_text("let x = 1;\n" * 1000)
    monkeypatch.setattr("litebricks.api.app.STATIC_DIR", tmp_path)
    c = TestClient(create_app(rt, run_scheduler=False))
    r = c.get("/assets/app-1a2b.js", headers={"Accept-Encoding": "gzip"})
    assert r.headers["content-encoding"] == "gzip" and "immutable" in r.headers["cache-control"]
    page = c.get("/jobs/new")  # any page of the app; it must always name the current files
    assert page.text == "<html>app</html>" and page.headers["cache-control"] == "no-cache"
