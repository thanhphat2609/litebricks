"""The SQL engine: who may read what. Grants, views, volumes, the sandbox, lineage and query history."""

import polars as pl
import pytest
from conftest import make_user, rows, sql

from litebricks.errors import BadRequest, NotFound, PermissionDenied


def test_grant_revoke_via_sql_and_enforcement(rt, admin, people):
    u = make_user(rt, "u1")
    with pytest.raises(PermissionDenied):
        sql(rt, u, "SELECT * FROM people")
    sql(rt, admin, "GRANT USE CATALOG ON CATALOG main TO u1")
    sql(rt, admin, "GRANT USE SCHEMA ON SCHEMA main.default TO `u1`")
    sql(rt, admin, "GRANT SELECT ON TABLE main.default.people TO u1")
    assert sql(rt, u, "SELECT count(*) FROM people").rows == [[3]]
    with pytest.raises(PermissionDenied, match="MODIFY"):
        sql(rt, u, "INSERT INTO people VALUES (7,'q',1)")
    with pytest.raises(PermissionDenied):
        sql(rt, u, "CREATE TABLE mine AS SELECT * FROM people")  # lacks CREATE TABLE
    shown = sql(rt, admin, "SHOW GRANTS ON TABLE main.default.people")
    assert shown.rows[0][:2] == ["u1", "SELECT"]
    sql(rt, admin, "REVOKE SELECT ON TABLE main.default.people FROM u1")
    with pytest.raises(PermissionDenied):
        sql(rt, u, "SELECT * FROM people")


def test_non_admin_cannot_grant_to_self(rt, admin, people):
    u = make_user(rt, "u1", ("CATALOG", "main", ["USE CATALOG"]))
    with pytest.raises(PermissionDenied):
        sql(rt, u, "GRANT SELECT ON TABLE main.default.people TO u1")


def test_join_requires_select_on_every_table(rt, admin, people):
    rt.tables.write(admin, "main.default.secret", pl.DataFrame({"id": [1], "ssn": ["x"]}))
    u = make_user(
        rt,
        "u1",
        ("CATALOG", "main", ["USE CATALOG"]),
        ("SCHEMA", "main.default", ["USE SCHEMA"]),
        ("TABLE", "main.default.people", ["SELECT"]),
    )
    assert sql(rt, u, "SELECT count(*) FROM people").rows == [[3]]
    with pytest.raises(PermissionDenied, match="secret"):
        sql(rt, u, "SELECT * FROM people p JOIN secret s ON p.id = s.id")
    with pytest.raises(PermissionDenied, match="secret"):
        sql(rt, u, "SELECT * FROM people WHERE id IN (SELECT id FROM secret)")  # subquery
    with pytest.raises(PermissionDenied, match="secret"):
        sql(rt, u, "WITH s AS (SELECT * FROM secret) SELECT * FROM s")  # CTE body


# ================================================================ views (definer rights)
def test_view_definer_rights(rt, admin, people):
    sql(rt, admin, "CREATE VIEW adults AS SELECT id, name FROM people WHERE age > 28")
    u = make_user(
        rt,
        "u1",
        ("CATALOG", "main", ["USE CATALOG"]),
        ("SCHEMA", "main.default", ["USE SCHEMA"]),
        ("TABLE", "main.default.adults", ["SELECT"]),
    )
    # u1 cannot read the base table but can read the view built over it
    with pytest.raises(PermissionDenied):
        sql(rt, u, "SELECT * FROM people")
    assert rows(sql(rt, u, "SELECT name FROM adults ORDER BY id")) == [("ann",), ("cy",)]
    assert "adults" in [r[2] for r in sql(rt, admin, "SHOW TABLES").rows]
    assert [r[0] for r in sql(rt, admin, "DESCRIBE adults").rows] == ["id", "name"]


def test_view_is_context_independent_and_replaceable(rt, admin, people):
    sql(rt, admin, "CREATE VIEW v AS SELECT id FROM people")
    sql(rt, admin, "CREATE SCHEMA other")
    assert sql(rt, admin, "SELECT count(*) FROM main.default.v", catalog="main", schema="other").rows == [[3]]
    sql(rt, admin, "CREATE OR REPLACE VIEW v AS SELECT id, name FROM people")
    assert len(sql(rt, admin, "SELECT * FROM v").columns) == 2


def test_view_over_view_and_insert_into_view_rejected(rt, admin, people):
    sql(rt, admin, "CREATE VIEW v1 AS SELECT * FROM people")
    sql(rt, admin, "CREATE VIEW v2 AS SELECT id FROM v1 WHERE id > 1")
    assert sql(rt, admin, "SELECT count(*) FROM v2").rows == [[2]]
    with pytest.raises(BadRequest):
        sql(rt, admin, "INSERT INTO v1 VALUES (1,'a',1)")


def test_view_creation_requires_select_on_sources(rt, admin, people):
    u = make_user(
        rt, "u1", ("CATALOG", "main", ["USE CATALOG"]), ("SCHEMA", "main.default", ["USE SCHEMA", "CREATE TABLE"])
    )
    with pytest.raises(PermissionDenied):
        sql(rt, u, "CREATE VIEW leak AS SELECT * FROM people")


# ================================================================ sandbox + volumes
def test_duckdb_sandbox_blocks_filesystem(rt, admin, tmp_path):
    secret = tmp_path / "secret.csv"
    secret.write_text("a\n1\n")
    p = str(secret).replace("\\", "/")
    for q in [
        f"SELECT * FROM read_csv('{p}')",
        f"SELECT * FROM '{p}'",
        f"SELECT * FROM read_text('{p}')",
        f"SELECT * FROM glob('{p}')",
    ]:
        with pytest.raises((PermissionDenied, BadRequest)):
            sql(rt, admin, q)


def test_python_replacement_scans_disabled(rt, admin):
    secret_df = pl.DataFrame({"a": [1]})  # noqa: F841 - must NOT be reachable by name
    with pytest.raises((BadRequest, NotFound)):
        sql(rt, admin, "SELECT * FROM secret_df")


def test_volume_read_via_sql(rt, admin):
    rt.catalog.create_volume(admin, "main.default.raw")
    f = rt.catalog.resolve_volume_path(admin, "/Volumes/main/default/raw/a.csv", write=True)
    f.write_text("id,v\n1,x\n2,y\n")
    r = sql(rt, admin, "SELECT count(*) FROM read_csv('/Volumes/main/default/raw/a.csv')")
    assert r.rows == [[2]]
    r = sql(rt, admin, "SELECT count(*) FROM '/Volumes/main/default/raw/*.csv'")
    assert r.rows == [[2]]
    # ordinary strings that merely look like volume paths are untouched
    assert sql(rt, admin, "SELECT '/Volumes/nope/x/y/z' AS s").rows == [["/Volumes/nope/x/y/z"]]


def test_volume_sql_permission_and_traversal(rt, admin, tmp_path):
    rt.catalog.create_volume(admin, "main.default.raw")
    (rt.catalog.resolve_volume_path(admin, "/Volumes/main/default/raw/a.csv", write=True)).write_text("x\n1\n")
    (tmp_path / "outside.csv").write_text("x\n9\n")
    u = make_user(rt, "u1", ("CATALOG", "main", ["USE CATALOG"]), ("SCHEMA", "main.default", ["USE SCHEMA"]))
    with pytest.raises(PermissionDenied):
        sql(rt, u, "SELECT * FROM read_csv('/Volumes/main/default/raw/a.csv')")
    with pytest.raises(PermissionDenied):
        sql(rt, admin, "SELECT * FROM read_csv('/Volumes/main/default/raw/../../../../outside.csv')")


# ================================================================ lineage, history, audit
def test_lineage_recorded_for_ctas_insert_view(rt, admin, people):
    sql(rt, admin, "CREATE TABLE t2 AS SELECT * FROM people")
    sql(rt, admin, "CREATE TABLE t3 (id BIGINT, name STRING, age BIGINT)")
    sql(rt, admin, "INSERT INTO t3 SELECT * FROM t2")
    sql(rt, admin, "CREATE VIEW v AS SELECT * FROM t3")
    assert [x["name"] for x in rt.catalog.get_lineage(admin, "main.default.t2")["upstream"]] == [people]
    assert [x["name"] for x in rt.catalog.get_lineage(admin, "main.default.t3")["upstream"]] == ["main.default.t2"]
    assert [x["name"] for x in rt.catalog.get_lineage(admin, "main.default.t3")["downstream"]] == ["main.default.v"]


def test_query_history_records_success_and_failure(rt, admin):
    sql(rt, admin, "SELECT 1")
    with pytest.raises(BadRequest):
        sql(rt, admin, "SELEC nonsense")
    h = rt.catalog.list_query_history(admin)
    assert {x["status"] for x in h} == {"FINISHED", "FAILED"}
    u = make_user(rt, "u1")
    assert rt.catalog.list_query_history(u) == []  # users only see their own
