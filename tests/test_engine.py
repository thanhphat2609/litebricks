import polars as pl
import pytest

from conftest import make_user
from litebricks.errors import (AlreadyExists, BadRequest, NotFound, PermissionDenied, UnsupportedSql)

CTX = dict(catalog="main", schema="default")


def sql(rt, p, q, **kw):
    return rt.sql.execute(p, q, **{**CTX, **kw})


def rows(res):
    return [tuple(r) for r in res.rows]


@pytest.fixture
def people(rt, admin):
    rt.tables.write(admin, "main.default.people",
                    pl.DataFrame({"id": [1, 2, 3], "name": ["ann", "bob", "cy"], "age": [30, 25, 41]}))
    return "main.default.people"


# ================================================================ round trips
def test_polars_write_duckdb_read(rt, admin, people):
    r = sql(rt, admin, "SELECT name FROM people WHERE age > 28 ORDER BY id")
    assert rows(r) == [("ann",), ("cy",)]
    assert [c["name"] for c in r.columns] == ["name"]


def test_duckdb_ctas_polars_read(rt, admin, people):
    sql(rt, admin, "CREATE TABLE older AS SELECT * FROM people WHERE age > 28")
    df = rt.tables.read(admin, "main.default.older").sort("id")
    assert df["name"].to_list() == ["ann", "cy"]
    assert rt.catalog.get_table(admin, "main.default.older").table_type == "MANAGED"


def test_fully_qualified_alias_and_join(rt, admin, people):
    r = sql(rt, admin, "SELECT a.name, b.age FROM main.default.people a JOIN main.default.people b ON a.id=b.id ORDER BY a.id")
    assert rows(r)[0] == ("ann", 30)
    # column qualified by original table name still works when no alias given
    r = sql(rt, admin, "SELECT people.name FROM main.default.people ORDER BY id LIMIT 1")
    assert rows(r) == [("ann",)]


def test_cte_names_are_not_treated_as_tables(rt, admin, people):
    r = sql(rt, admin, "WITH x AS (SELECT * FROM people) SELECT count(*) FROM x")
    assert rows(r) == [(3,)]


def test_literal_queries_and_table_functions(rt, admin):
    assert rows(sql(rt, admin, "SELECT 1 + 1 AS two")) == [(2,)]
    assert len(sql(rt, admin, "SELECT * FROM range(5)").rows) == 5


def test_json_safe_types(rt, admin):
    r = sql(rt, admin, "SELECT DATE '2024-01-02' d, 1.50::DECIMAL(5,2) x, 'ab'::BLOB b, [1,2] l, {'k': 1} s, 'NaN'::DOUBLE n")
    import json
    json.dumps(r.rows)  # must not raise
    assert r.rows[0][0] == "2024-01-02" and r.rows[0][3] == [1, 2]


def test_result_truncation(rt, admin):
    r = sql(rt, admin, "SELECT * FROM range(50)", limit=10)
    assert r.row_count == 10 and r.truncated


# ================================================================ DDL / DML
def test_create_table_columns_and_insert(rt, admin):
    sql(rt, admin, "CREATE TABLE t (id BIGINT NOT NULL, name STRING, score DOUBLE)")
    sql(rt, admin, "INSERT INTO t VALUES (1, 'a', 1.5), (2, 'b', NULL)")
    sql(rt, admin, "INSERT INTO t (id, name) VALUES (3, 'c')")
    r = sql(rt, admin, "SELECT * FROM t ORDER BY id")
    assert rows(r) == [(1, "a", 1.5), (2, "b", None), (3, "c", None)]
    with pytest.raises(BadRequest):
        sql(rt, admin, "INSERT INTO t (name) VALUES ('no id')")  # NOT NULL violated


def test_insert_select_and_wrong_arity(rt, admin, people):
    sql(rt, admin, "CREATE TABLE copy AS SELECT * FROM people WHERE 1=0")
    sql(rt, admin, "INSERT INTO copy SELECT * FROM people")
    assert sql(rt, admin, "SELECT count(*) FROM copy").rows[0][0] == 3
    with pytest.raises(BadRequest, match="column"):
        sql(rt, admin, "INSERT INTO copy VALUES (1)")
    with pytest.raises(BadRequest, match="Unknown column"):
        sql(rt, admin, "INSERT INTO copy (nope) VALUES (1)")


def test_create_if_not_exists_and_replace(rt, admin, people):
    sql(rt, admin, "CREATE TABLE x AS SELECT 1 AS a")
    with pytest.raises(AlreadyExists):
        sql(rt, admin, "CREATE TABLE x AS SELECT 2 AS a")
    sql(rt, admin, "CREATE TABLE IF NOT EXISTS x AS SELECT 3 AS a")
    assert sql(rt, admin, "SELECT a FROM x").rows == [[1]]
    sql(rt, admin, "CREATE OR REPLACE TABLE x AS SELECT 'now text' AS b")  # schema change allowed
    assert sql(rt, admin, "SELECT b FROM x").rows == [["now text"]]


def test_delete_update_truncate(rt, admin, people):
    r = sql(rt, admin, "DELETE FROM people WHERE id = 2")
    assert r.rows_affected == 1
    r = sql(rt, admin, "UPDATE people SET age = age + 1, name = upper(name) WHERE id = 1")
    assert r.rows_affected == 1
    assert rows(sql(rt, admin, "SELECT id, name, age FROM people ORDER BY id")) == [(1, "ANN", 31), (3, "cy", 41)]
    sql(rt, admin, "TRUNCATE TABLE people")
    assert sql(rt, admin, "SELECT count(*) FROM people").rows == [[0]]


def test_delete_predicate_with_table_qualifier_and_subquery_rejected(rt, admin, people):
    sql(rt, admin, "DELETE FROM people WHERE people.id = 1")
    with pytest.raises(UnsupportedSql):
        sql(rt, admin, "DELETE FROM people WHERE id IN (SELECT id FROM people)")


def test_drop_table_removes_data_dir(rt, admin, people):
    path = rt.catalog.get_table(admin, people).storage_location
    from pathlib import Path
    st = rt.settings.storage
    exists = (lambda: st.is_delta(path)) if st.remote else (lambda: Path(path).exists())   # blob or local disk
    assert exists()
    sql(rt, admin, "DROP TABLE people")
    assert not exists()
    with pytest.raises(NotFound):
        sql(rt, admin, "SELECT * FROM people")
    sql(rt, admin, "DROP TABLE IF EXISTS people")  # no error


def test_drop_view_vs_table_mismatch(rt, admin, people):
    sql(rt, admin, "CREATE VIEW v AS SELECT * FROM people")
    with pytest.raises(BadRequest, match="DROP VIEW"):
        sql(rt, admin, "DROP TABLE v")


def test_multi_statement_returns_last(rt, admin):
    r = sql(rt, admin, "CREATE TABLE a AS SELECT 1 x; INSERT INTO a VALUES (2); SELECT count(*) c FROM a;")
    assert r.rows == [[2]]


def test_semicolon_and_comment_inside_literal(rt, admin):
    r = sql(rt, admin, "SELECT 'a;b -- not a comment' AS s -- trailing\n")
    assert r.rows == [["a;b -- not a comment"]]


def test_unsupported_statements_rejected(rt, admin, people):
    for q in ["MERGE INTO people USING people s ON people.id=s.id WHEN MATCHED THEN DELETE",
              "ATTACH 'x.db'", "COPY people TO 'x.csv'", "INSTALL httpfs", "PRAGMA version",
              "SET threads=1", "CREATE MACRO m() AS 1"]:
        with pytest.raises((UnsupportedSql, BadRequest)):
            sql(rt, admin, q)


# ================================================================ Delta features
def test_time_travel_history_restore(rt, admin, people):
    sql(rt, admin, "INSERT INTO people VALUES (4, 'dee', 50)")
    assert sql(rt, admin, "SELECT count(*) FROM people").rows == [[4]]
    assert sql(rt, admin, "SELECT count(*) FROM people VERSION AS OF 0").rows == [[3]]
    h = sql(rt, admin, "DESCRIBE HISTORY people")
    assert h.row_count == 2 and h.rows[0][0] == 1  # newest first
    sql(rt, admin, "RESTORE TABLE people TO VERSION AS OF 0")
    assert sql(rt, admin, "SELECT count(*) FROM people").rows == [[3]]


def test_describe_variants(rt, admin, people):
    d = sql(rt, admin, "DESCRIBE people")
    assert [r[0] for r in d.rows] == ["id", "name", "age"]
    det = sql(rt, admin, "DESCRIBE DETAIL people")
    assert det.columns[0]["name"] == "full_name" and det.rows[0][0] == "main.default.people"
    assert sql(rt, admin, "DESCRIBE EXTENDED people").row_count > 3


def test_optimize_vacuum_dry_run(rt, admin, people):
    sql(rt, admin, "INSERT INTO people VALUES (9, 'z', 1)")
    sql(rt, admin, "OPTIMIZE people")
    r = sql(rt, admin, "VACUUM people RETAIN 168 HOURS DRY RUN")
    assert "Would delete" in r.message


# ================================================================ catalog commands via SQL
def test_catalog_ddl_show_use(rt, admin):
    sql(rt, admin, "CREATE CATALOG sales COMMENT 'it''s sales'")
    r = sql(rt, admin, "USE CATALOG sales")
    assert r.session == {"catalog": "sales", "schema": None}
    sql(rt, admin, "CREATE SCHEMA IF NOT EXISTS sales.raw", catalog=None, schema=None)
    r = rt.sql.execute(admin, "USE SCHEMA sales.raw; CREATE TABLE t AS SELECT 1 a; SHOW TABLES")
    assert r.rows == [["sales", "raw", "t", "MANAGED"]]
    assert rt.catalog.get_catalog(admin, "sales").comment == "it's sales"
    assert ["sales"] == [x[0] for x in rt.sql.execute(admin, "SHOW CATALOGS").rows if x[0] == "sales"]
    rt.sql.execute(admin, "DROP CATALOG sales CASCADE")
    rt.sql.execute(admin, "DROP CATALOG IF EXISTS sales")


def test_unqualified_without_session_is_clear_error(rt, admin, people):
    with pytest.raises(BadRequest, match="not fully qualified"):
        rt.sql.execute(admin, "SELECT * FROM people")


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
    assert ["u1", "SELECT"] == shown.rows[0][:2]
    sql(rt, admin, "REVOKE SELECT ON TABLE main.default.people FROM u1")
    with pytest.raises(PermissionDenied):
        sql(rt, u, "SELECT * FROM people")


def test_non_admin_cannot_grant_to_self(rt, admin, people):
    u = make_user(rt, "u1", ("CATALOG", "main", ["USE CATALOG"]))
    with pytest.raises(PermissionDenied):
        sql(rt, u, "GRANT SELECT ON TABLE main.default.people TO u1")


def test_join_requires_select_on_every_table(rt, admin, people):
    rt.tables.write(admin, "main.default.secret", pl.DataFrame({"id": [1], "ssn": ["x"]}))
    u = make_user(rt, "u1", ("CATALOG", "main", ["USE CATALOG"]),
                  ("SCHEMA", "main.default", ["USE SCHEMA"]),
                  ("TABLE", "main.default.people", ["SELECT"]))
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
    u = make_user(rt, "u1", ("CATALOG", "main", ["USE CATALOG"]), ("SCHEMA", "main.default", ["USE SCHEMA"]),
                  ("TABLE", "main.default.adults", ["SELECT"]))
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
    u = make_user(rt, "u1", ("CATALOG", "main", ["USE CATALOG"]),
                  ("SCHEMA", "main.default", ["USE SCHEMA", "CREATE TABLE"]))
    with pytest.raises(PermissionDenied):
        sql(rt, u, "CREATE VIEW leak AS SELECT * FROM people")


# ================================================================ sandbox + volumes
def test_duckdb_sandbox_blocks_filesystem(rt, admin, tmp_path):
    secret = tmp_path / "secret.csv"
    secret.write_text("a\n1\n")
    p = str(secret).replace("\\", "/")
    for q in [f"SELECT * FROM read_csv('{p}')", f"SELECT * FROM '{p}'",
              f"SELECT * FROM read_text('{p}')", f"SELECT * FROM glob('{p}')"]:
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


def test_syntax_error_message(rt, admin):
    with pytest.raises(BadRequest, match="syntax"):
        sql(rt, admin, "SELECT FROM WHERE")


# ================================================================ table service direct
def test_write_modes_and_schema_enforcement(rt, admin):
    df = pl.DataFrame({"a": [1, 2]})
    assert rt.tables.write(admin, "main.default.w", df)["created"] is True
    rt.tables.write(admin, "main.default.w", df)  # append
    assert rt.tables.read(admin, "main.default.w").height == 4
    rt.tables.write(admin, "main.default.w", df, mode="overwrite")
    assert rt.tables.read(admin, "main.default.w").height == 2
    with pytest.raises(AlreadyExists):
        rt.tables.write(admin, "main.default.w", df, mode="error")
    assert rt.tables.write(admin, "main.default.w", df, mode="ignore")["rows"] == 0
    with pytest.raises(BadRequest):  # schema drift without overwrite_schema
        rt.tables.write(admin, "main.default.w", pl.DataFrame({"zzz": ["x"]}))
    rt.tables.write(admin, "main.default.w", pl.DataFrame({"zzz": ["x"]}), mode="overwrite", overwrite_schema=True)
    assert rt.tables.read(admin, "main.default.w").columns == ["zzz"]


def test_failed_create_leaves_no_metadata(rt, admin):
    with pytest.raises(BadRequest):
        rt.tables.write(admin, "main.default.bad", object())
    assert rt.store.query("SELECT * FROM tables WHERE name='bad'") == []


def test_scan_time_travel_and_external_table(rt, admin, tmp_path):
    rt.tables.write(admin, "main.default.tt", pl.DataFrame({"a": [1]}))
    rt.tables.write(admin, "main.default.tt", pl.DataFrame({"a": [2]}))
    assert rt.tables.scan(admin, "main.default.tt", version=0).collect().height == 1
    ext = tmp_path / "ext_delta"
    pl.DataFrame({"q": [1, 2, 3]}).write_delta(str(ext))
    rt.tables.create_table(admin, "main.default.ext", pl.DataFrame({"q": [1]}).to_arrow().schema,
                           external_location=str(ext))
    assert sql(rt, admin, "SELECT count(*) FROM ext").rows == [[3]]
    sql(rt, admin, "DROP TABLE ext")
    assert (ext / "_delta_log").exists()  # external data survives DROP


def test_describe_uses_sql_type_names(rt, admin):
    sql(rt, admin, "CREATE TABLE ty AS SELECT 1::BIGINT a, 2::INT b, 'x' s, 1.5::DOUBLE d, true f, DATE '2024-01-01' dt, "
                   "TIMESTAMP '2024-01-01 00:00:00' ts, 1.25::DECIMAL(10,2) m, [1,2] arr")
    cols = {c["name"]: c["type"] for c in rt.tables.describe(admin, "main.default.ty")["columns"]}
    assert cols == {"a": "BIGINT", "b": "INT", "s": "STRING", "d": "DOUBLE", "f": "BOOLEAN", "dt": "DATE",
                    "ts": "TIMESTAMP_NTZ", "m": "DECIMAL(10,2)", "arr": "ARRAY<INT>"}


def test_nanosecond_timestamps_from_db_drivers_are_stored_as_microseconds(rt, admin):
    from datetime import datetime
    df = pl.DataFrame({"id": [1], "ts": [datetime(2024, 3, 5, 10, 30, 15)]}).with_columns(pl.col("ts").dt.cast_time_unit("ns"))
    assert rt.tables.write(admin, "main.default.ns_ts", df)["rows"] == 1
    assert rows(sql(rt, admin, "SELECT ts FROM ns_ts")) == [("2024-03-05T10:30:15",)]
