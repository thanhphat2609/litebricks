import json
import sqlite3
from urllib.parse import unquote, urlsplit

import polars as pl
import pytest
from fastapi.testclient import TestClient

from conftest import make_user
from litebricks import sdk
from litebricks.api.app import create_app
from litebricks.connections import client as client_mod
from litebricks.connections.client import ConnConfig, ConnectionHandle
from litebricks.errors import (AlreadyExists, BadRequest, Conflict, NotFound, PermissionDenied)

PW = "p@ss:w/ord#%?&=+ é"  # every character that breaks naive URI building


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


def sql(rt, p, q, **kw):
    return rt.sql.execute(p, q, catalog="main", schema="default", **kw)


# ================================================================ URI building (no network)
@pytest.mark.parametrize("ctype,scheme,sa", [("mysql", "mysql", "mysql+pymysql"), ("sqlserver", "mssql", "mssql+pymssql"),
                                              ("postgres", "postgresql", "postgresql+psycopg2")])
def test_uri_roundtrips_special_characters(ctype, scheme, sa):
    cfg = ConnConfig(type=ctype, host="db.example.com", port=1234, database="my db", user="us@er:1", password=PW)
    u = urlsplit(cfg.connectorx_uri())
    assert u.scheme == scheme and u.hostname == "db.example.com" and u.port == 1234
    assert unquote(u.username) == "us@er:1" and unquote(u.password) == PW and unquote(u.path.lstrip("/")) == "my db"
    sa_url = cfg.sqlalchemy_url()
    assert sa_url.drivername == sa and sa_url.password == PW and sa_url.username == "us@er:1" and sa_url.port == 1234


def test_uri_extras_and_defaults():
    ms = ConnConfig(type="sqlserver", host="h", database="d", user="u", password="p",
                    extras={"encrypt": True, "trust_server_certificate": False})
    assert ms.connectorx_uri() == "mssql://u:p@h:1433/d?encrypt=true&trust_server_certificate=false"
    pg = ConnConfig(type="postgres", host="h", database="d", user="u", password=None, extras={"sslmode": "require"})
    assert pg.connectorx_uri() == "postgresql://u@h:5432/d?sslmode=require"
    assert ConnConfig(type="mysql", host="::1", database="d", user="u", password="p").connectorx_uri() == "mysql://u:p@[::1]:3306/d"


def test_sqlite_uri_form_for_windows_and_posix_paths():
    assert ConnConfig(type="sqlite", path="C:/Users/x/a.db").connectorx_uri() == "sqlite:///C:/Users/x/a.db"
    assert ConnConfig(type="sqlite", path="/home/x/a.db").connectorx_uri() == "sqlite:///home/x/a.db"


def test_handle_repr_never_shows_password():
    h = ConnConfig(type="mysql", host="h", database="d", user="u", password=PW)
    from litebricks.connections.client import ConnectionHandle
    text = repr(ConnectionHandle(h, "x"))
    assert PW not in text and "p@ss" not in text
    assert text == "<ConnectionHandle x mysql h:3306/d>"


# ================================================================ validation
@pytest.mark.parametrize("ctype,opts,msg", [
    ("oracle", {"host": "h"}, "Unknown connection type"),
    ("mysql", {"host": "bad host!", "database": "d", "user": "u"}, "host"),
    ("mysql", {"host": "h", "port": "70000", "database": "d", "user": "u"}, "port"),
    ("mysql", {"host": "h", "port": "abc", "database": "d", "user": "u"}, "port"),
    ("mysql", {"host": "h", "user": "u"}, "database"),
    ("mysql", {"host": "h", "database": "d"}, "user"),
    ("mysql", {"host": "h", "database": "d", "user": "u", "evil": "1"}, "Unknown option"),
    ("postgres", {"host": "h", "database": "d", "user": "u", "sslmode": "maybe"}, "sslmode"),
    ("sqlite", {}, "path"),
])
def test_option_validation(rt, admin, ctype, opts, msg):
    with pytest.raises(BadRequest, match=msg):
        rt.connections.create(admin, "c1", ctype, opts, "pw")


def test_names_unique_and_validated(rt, admin):
    ok = {"host": "h", "database": "d", "user": "u"}
    rt.connections.create(admin, "Sales_DB", "mysql", ok, "pw")
    with pytest.raises(AlreadyExists):
        rt.connections.create(admin, "sales_db", "mysql", ok, "pw")
    assert rt.connections.create(admin, "sales_db", "mysql", ok, "pw", if_not_exists=True)["name"] == "sales_db"
    with pytest.raises(BadRequest):
        rt.connections.create(admin, "bad-name!", "mysql", ok, "pw")


# ================================================================ secrets
def test_password_encrypted_at_rest_and_never_returned(rt, admin):
    ok = {"host": "db1", "database": "d", "user": "svc", "port": 3307}
    pub = rt.connections.create(admin, "m", "mysql", ok, PW)
    raw = rt.store.query_one("SELECT * FROM connections WHERE name='m'")
    assert PW not in json.dumps(dict(raw)) and raw["secret"].startswith("gAAAA")  # Fernet token
    assert pub["password_set"] is True and PW not in json.dumps(pub)
    assert PW not in json.dumps(rt.connections.get(admin, "m")) and PW not in json.dumps(rt.connections.list(admin))
    h = rt.connections.open(admin, "m")
    assert h._cfg.password == PW and PW not in repr(h)  # decrypts correctly for actual use
    assert all(PW not in json.dumps(a) for a in rt.catalog.list_audit(admin))


def test_password_rotation_and_option_merge(rt, admin):
    rt.connections.create(admin, "m", "mysql", {"host": "db1", "database": "d", "user": "u"}, "old")
    rt.connections.update(admin, "m", password="new", options={"host": "db2"})
    cfg = rt.connections.open(admin, "m")._cfg
    assert cfg.password == "new" and cfg.host == "db2" and cfg.database == "d" and cfg.user == "u"
    rt.connections.update(admin, "m", password="")  # clearing is allowed
    assert rt.connections.get(admin, "m")["password_set"] is False


def test_missing_or_wrong_key_is_an_error_not_silent_regeneration(rt, admin):
    rt.connections.create(admin, "m", "mysql", {"host": "h", "database": "d", "user": "u"}, "pw")
    key = rt.settings.home / "secret.key"
    good = key.read_bytes()
    from cryptography.fernet import Fernet
    key.write_bytes(Fernet.generate_key())
    rt.connections.box._f = None
    with pytest.raises(Conflict, match="key does not match"):
        rt.connections.open(admin, "m")
    key.unlink()
    rt.connections.box._f = None
    with pytest.raises(Conflict, match="missing"):
        rt.connections.open(admin, "m")
    assert not key.exists()  # did not overwrite with a fresh key
    key.write_bytes(good)
    rt.connections.box._f = None
    assert rt.connections.open(admin, "m")._cfg.password == "pw"


def test_error_messages_scrub_the_password(rt, admin):
    rt.connections.create(admin, "m", "mysql", {"host": "127.0.0.1", "port": 1, "database": "d", "user": "u"}, PW)
    h = rt.connections.open(admin, "m")
    from urllib.parse import quote
    from litebricks.connections.client import _scrub
    leaked = f"failed for mysql://u:{quote(PW, safe='')}@h and raw {PW}"  # both encodings a driver might echo
    cleaned = _scrub(leaked, h._cfg)
    assert PW not in cleaned and quote(PW, safe="") not in cleaned and cleaned.count("***") == 2
    # and a real failing read surfaces a BadRequest that does not contain the password
    with pytest.raises(BadRequest) as e:
        h.read("select 1")
    assert PW not in str(e.value) and quote(PW, safe="") not in str(e.value)


# ================================================================ privileges
def test_privilege_matrix(rt, admin, db):
    ok = {"host": "h", "database": "d", "user": "u"}
    u = make_user(rt, "alice")
    assert rt.connections.list(u) == []
    with pytest.raises(PermissionDenied, match="CREATE CONNECTION"):
        rt.connections.create(u, "mine", "mysql", ok, "pw")
    rt.catalog.grant(admin, "METASTORE", "metastore", "alice", ["CREATE CONNECTION"])
    u = rt.principal("alice")
    rt.connections.create(u, "mine", "mysql", ok, "pw")  # owner
    assert [c["name"] for c in rt.connections.list(u)] == ["mine"]
    with pytest.raises(PermissionDenied, match="sqlite"):  # file access is admin-only
        rt.connections.create(u, "files", "sqlite", {"path": str(db)})
    rt.connections.create(admin, "adminconn", "sqlite", {"path": str(db)})
    assert [c["name"] for c in rt.connections.list(u)] == ["mine"]  # no USE -> invisible
    with pytest.raises(PermissionDenied):
        rt.connections.open(u, "adminconn")
    rt.catalog.grant(admin, "CONNECTION", "adminconn", "alice", ["USE CONNECTION"])
    assert rt.connections.open(u, "adminconn").read("select count(*) c from orders")["c"][0] == 100
    # USE does not allow managing
    for fn in (lambda: rt.connections.update(u, "adminconn", comment="x"), lambda: rt.connections.delete(u, "adminconn"),
               lambda: rt.catalog.grant(u, "CONNECTION", "adminconn", "alice", ["USE CONNECTION"])):
        with pytest.raises(PermissionDenied):
            fn()
    bob = make_user(rt, "bob")
    with pytest.raises(PermissionDenied):
        rt.connections.get(bob, "mine")


def test_delete_removes_grants_and_use_is_audited(rt, admin, conn):
    make_user(rt, "bob", ("CONNECTION", "remote", ["USE CONNECTION"]))
    rt.connections.open(rt.principal("bob"), "remote")
    assert any(a["action"] == "USE_CONNECTION" and a["principal"] == "bob" for a in rt.catalog.list_audit(admin))
    rt.connections.delete(admin, "remote")
    assert rt.store.query("SELECT * FROM grants WHERE securable_type='CONNECTION'") == []
    with pytest.raises(NotFound):
        rt.connections.get(admin, "remote")


# ================================================================ real end-to-end data path (SQLite)
def test_read_partitioned_write_execute(rt, admin, conn, db):
    h = rt.connections.open(admin, conn)
    df = h.read("select * from orders where id <= 5 order by id")
    assert df.shape == (5, 3) and df["id"].to_list() == [1, 2, 3, 4, 5]
    part = h.read("select * from orders", partition_on="id", partition_num=4)
    assert part.height == 100 and sorted(part["id"].to_list()) == list(range(1, 101))
    assert h.write(df, "orders_copy", if_exists="replace") == 5
    assert h.write(df, "orders_copy", if_exists="append") == 5
    assert h.read("select count(*) c from orders_copy")["c"][0] == 10
    with pytest.raises(BadRequest, match="Remote write failed"):
        h.write(df, "orders_copy", if_exists="fail")
    assert h.execute("delete from orders_copy where id <= 2") == 4
    with pytest.raises(BadRequest, match="Remote statement failed"):
        h.execute("drop table no_such_table")
    with pytest.raises(BadRequest, match="Remote read failed"):
        h.read("select * from no_such_table")
    with pytest.raises(BadRequest):
        h.write("not a frame", "t")
    t = h.test()
    assert t["ok"] is True and t["latency_ms"] >= 0


def test_remote_data_lands_in_the_lakehouse(rt, admin, conn):
    """The point of the feature: pull from an external DB, land it as a governed Delta table, query with SQL."""
    sdk_df = rt.connections.open(admin, conn).read("select customer, sum(amount) total from orders group by customer")
    rt.tables.write(admin, "main.default.sales_by_customer", sdk_df)
    r = sql(rt, admin, "SELECT count(*) n, round(sum(total), 1) t FROM sales_by_customer")
    assert r.rows == [[5, 7575.0]]


def test_test_never_raises_and_times_out(rt, admin, monkeypatch):
    rt.connections.create(admin, "dead", "mysql", {"host": "127.0.0.1", "port": 1, "database": "d", "user": "u"}, "pw")
    monkeypatch.setattr(client_mod, "TEST_TIMEOUT_SECONDS", 3)
    res = rt.connections.test(admin, "dead")
    assert res["ok"] is False and res["message"]


# ================================================================ SQL surface
def test_sql_ddl_redacts_password_and_preserves_it_exactly(rt, admin):
    pw = "it's  two  spaces; and 'quotes'"
    q = ("CREATE CONNECTION sales TYPE mysql COMMENT 'prod replica' OPTIONS (host 'db1.corp', port '3306', "
         f"database 'shop', user 'ro', password '{pw.replace(chr(39), chr(39) * 2)}')")
    assert "created" in sql(rt, admin, q).message
    assert rt.connections.open(admin, "sales")._cfg.password == pw   # byte-exact incl. double spaces
    hist = rt.catalog.list_query_history(admin)
    assert all("two" not in h["statement"] and "quotes" not in (h["statement"] or "") for h in hist)
    assert "password '***'" in hist[0]["statement"]
    assert rt.connections.get(admin, "sales")["comment"] == "prod replica"
    shown = sql(rt, admin, "SHOW CONNECTIONS")
    assert shown.rows == [["sales", "mysql", "db1.corp", "shop", "admin", "prod replica"]]
    # failed statements must not leak the password through the stored error text either
    with pytest.raises(BadRequest):
        sql(rt, admin, "CREATE CONNECTION sales TYPE mysql OPTIONS (host 'h' password 'leaky-secret')")
    assert all("leaky-secret" not in json.dumps(h) for h in rt.catalog.list_query_history(admin))


def test_sql_grant_show_grants_and_drop(rt, admin):
    sql(rt, admin, "CREATE CONNECTION c1 TYPE postgres OPTIONS (host 'h', database 'd', user 'u', password 'p', sslmode 'require')")
    make_user(rt, "bob")
    sql(rt, admin, "GRANT USE CONNECTION ON CONNECTION c1 TO bob")
    sql(rt, admin, "GRANT CREATE CONNECTION ON METASTORE TO bob")
    assert sql(rt, admin, "SHOW GRANTS ON CONNECTION c1").rows[0][:3] == ["bob", "USE CONNECTION", "CONNECTION"]
    assert [r[0] for r in sql(rt, rt.principal("bob"), "SHOW CONNECTIONS").rows] == ["c1"]
    with pytest.raises(PermissionDenied):
        sql(rt, rt.principal("bob"), "DROP CONNECTION c1")
    sql(rt, admin, "COMMENT ON CONNECTION c1 IS 'readonly replica'")
    sql(rt, admin, "ALTER CONNECTION c1 OWNER TO bob")
    sql(rt, rt.principal("bob"), "DROP CONNECTION c1")
    sql(rt, admin, "DROP CONNECTION IF EXISTS c1")
    with pytest.raises(NotFound):
        sql(rt, admin, "DROP CONNECTION c1")


def test_sql_options_errors(rt, admin):
    with pytest.raises(BadRequest, match="Malformed"):
        sql(rt, admin, "CREATE CONNECTION c TYPE mysql OPTIONS (host h)")
    with pytest.raises(BadRequest, match="Unknown connection type"):
        sql(rt, admin, "CREATE CONNECTION c TYPE oracle OPTIONS (host 'h')")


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
    f = rt.settings.workspace_dir / "Users/analyst/pull.py"
    f.parent.mkdir(parents=True)
    f.write_text('import litebricks as lb\n'
                 'df = lb.read_sql("remote", "select customer, count(*) n from orders group by customer")\n'
                 'lb.write_table(df, "main.default.pulled", mode="overwrite")\n'
                 'print("pulled", df.height)\n', encoding="utf-8")
    u = make_user(rt, "analyst", ("CATALOG", "main", ["USE CATALOG"]),
                  ("SCHEMA", "main.default", ["USE SCHEMA", "CREATE TABLE"]))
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
    r = api.post("/api/2.1/unity-catalog/connections", json={
        "name": "shop", "connection_type": "mysql", "password": PW, "comment": "c",
        "options": {"host": "db1", "database": "shop", "user": "ro"}})
    assert r.status_code == 201 and r.json()["password_set"] is True
    bodies = [r.text, api.get("/api/2.1/unity-catalog/connections").text, api.get("/api/2.1/unity-catalog/connections/shop").text,
              api.get("/api/2.1/unity-catalog/permissions/connection/shop").text]
    assert all(PW not in b and "gAAAA" not in b for b in bodies)
    assert api.patch("/api/2.1/unity-catalog/connections/shop", json={"comment": "new", "options": {"port": 3310}}).json()["options"]["port"] == 3310
    assert [t["type"] for t in api.get("/api/2.1/unity-catalog/connection-types").json()["types"]] == ["mysql", "sqlserver", "postgres", "sqlite"]
    api.post("/api/2.1/unity-catalog/connections", json={"name": "loc", "connection_type": "sqlite", "options": {"path": str(db)}})
    t = api.post("/api/2.1/unity-catalog/connections/loc/test").json()
    assert t["ok"] is True
    assert api.delete("/api/2.1/unity-catalog/connections/shop").status_code == 204
    assert api.get("/api/2.1/unity-catalog/connections/shop").status_code == 404
    bad = api.post("/api/2.1/unity-catalog/connections", json={"name": "x", "connection_type": "mysql", "options": {"host": "h"}})
    assert bad.status_code == 400


def test_api_permissions_for_connection(api, rt, db):
    api.post("/api/2.1/unity-catalog/connections", json={"name": "loc", "connection_type": "sqlite", "options": {"path": str(db)}})
    api.post("/api/2.0/users", json={"name": "eve"})
    tok = api.post("/api/2.0/tokens", json={"user": "eve"}).json()["token"]
    h = {"Authorization": f"Bearer {tok}"}
    assert api.get("/api/2.1/unity-catalog/connections", headers=h).json()["connections"] == []
    assert api.post("/api/2.1/unity-catalog/connections/loc/test", headers=h).status_code == 403
    r = api.patch("/api/2.1/unity-catalog/permissions/connection/loc", json={"changes": [{"principal": "eve", "add": ["USE CONNECTION"]}]})
    assert r.status_code == 200
    assert api.post("/api/2.1/unity-catalog/connections/loc/test", headers=h).json()["ok"] is True
    assert api.patch("/api/2.1/unity-catalog/permissions/connection/loc", headers=h,
                     json={"changes": [{"principal": "eve", "add": ["ALL PRIVILEGES"]}]}).status_code == 403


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
