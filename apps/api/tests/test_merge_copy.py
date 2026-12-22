"""MERGE INTO and COPY ... TO a volume."""

import pytest
from conftest import make_user

from litebricks.errors import BadRequest, LiteBricksError, PermissionDenied


@pytest.fixture
def q(rt, admin):
    def run(sql, p=admin):
        return rt.sql.execute(p, sql, "main", "default")

    run("CREATE TABLE t AS SELECT * FROM (VALUES (1, 'a', 10), (2, 'b', 20), (3, 'c', 30)) x(id, Name, qty)")
    run("CREATE TABLE upd AS SELECT * FROM (VALUES (2, 'B', 5), (4, 'd', 40)) x(id, Name, qty)")
    return run


def rows(q, table="t"):
    return q(f"SELECT * FROM {table} ORDER BY 1").rows


# ================================================================ MERGE
def test_merge_update_and_insert_everything(q):
    r = q("MERGE INTO t USING upd ON t.id = upd.id WHEN MATCHED THEN UPDATE SET * WHEN NOT MATCHED THEN INSERT *")
    assert r.rows_affected == 2 and "1 inserted, 1 updated, 0 deleted" in r.message
    assert rows(q) == [[1, "a", 10], [2, "B", 5], [3, "c", 30], [4, "d", 40]]
    again = q("MERGE INTO t USING upd ON t.id = upd.id WHEN MATCHED THEN UPDATE SET * WHEN NOT MATCHED THEN INSERT *")
    assert "0 inserted" in again.message and len(rows(q)) == 4  # safe to repeat


def test_merge_with_conditions_expressions_and_full_names(q):
    q("""MERGE INTO main.default.t AS tgt USING (SELECT id, Name, qty FROM upd WHERE qty > 0) s ON tgt.id = s.id
         WHEN MATCHED AND s.qty > 100 THEN DELETE
         WHEN MATCHED THEN UPDATE SET qty = tgt.qty + s.qty, name = upper(s.Name) || '!'
         WHEN NOT MATCHED THEN INSERT (id, name) VALUES (s.id, s.Name)""")
    assert rows(q) == [[1, "a", 10], [2, "B!", 25], [3, "c", 30], [4, "d", None]]
    q("MERGE INTO t USING upd ON t.id = upd.id WHEN NOT MATCHED BY SOURCE THEN DELETE")
    assert [r[0] for r in rows(q)] == [2, 4]


def test_merge_errors_are_clear_and_change_nothing(q):
    before = rows(q)
    for sql, text in {
        "MERGE INTO t USING (SELECT 1 id UNION ALL SELECT 1) s ON t.id = s.id"
        " WHEN MATCHED THEN UPDATE SET qty = 0": "make the source unique",
        "MERGE INTO t USING (SELECT 1 id) ON t.id = id WHEN MATCHED THEN DELETE": "give the USING query a name",
        "MERGE INTO t USING t ON t.id = t.id WHEN MATCHED THEN DELETE": "different names",
        "MERGE INTO t USING upd ON t.id = upd.id WHEN MATCHED THEN UPDATE SET nope = 1": "no column 'nope'",
        "MERGE INTO t USING upd ON t.id = upd.id WHEN NOT MATCHED THEN INSERT (id, qty) VALUES (upd.id)": "2 column",
    }.items():
        with pytest.raises(BadRequest, match=text):
            q(sql)
    assert rows(q) == before


def test_merge_needs_modify_and_records_lineage(rt, admin, q):
    bob = make_user(rt, "bob", ("CATALOG", "main", ["USE CATALOG", "USE SCHEMA", "SELECT"]))
    sql = "MERGE INTO t USING upd ON t.id = upd.id WHEN MATCHED THEN DELETE"
    with pytest.raises(PermissionDenied, match="MODIFY"):
        q(sql, bob)
    q(sql)
    assert rt.store.query_one("SELECT 1 FROM lineage WHERE source='main.default.upd' AND target='main.default.t'")


# ================================================================ COPY
def test_copy_one_file_and_read_it_back(q):
    q("CREATE VOLUME files")
    path = "/Volumes/main/default/files/orders/day=2026-12-22/orders.parquet"
    r = q(f"COPY (SELECT * FROM t) TO '{path}' (FORMAT parquet)")
    assert r.rows_affected == 3 and "3 row(s) written" in r.message
    q(f"COPY (SELECT * FROM t WHERE id < 3) TO '{path}' (FORMAT parquet)")  # the same day again: replaced
    got = q(
        "SELECT id, day FROM read_parquet('/Volumes/main/default/files/orders/*/*.parquet',"
        " hive_partitioning=true) ORDER BY id"
    )
    assert [[r[0], str(r[1])] for r in got.rows] == [[1, "2026-12-22"], [2, "2026-12-22"]]


def test_copy_partitioned(q):
    q("CREATE VOLUME files")
    sql = "COPY t TO '/Volumes/main/default/files/by_id' (FORMAT parquet, PARTITION_BY (id){})"
    q(sql.format(""))
    with pytest.raises(BadRequest, match="(?i)not empty"):
        q(sql.format(""))
    q("DELETE FROM t WHERE id > 1")
    q(sql.format(", OVERWRITE true"))
    assert q("SELECT count(*) FROM '/Volumes/main/default/files/by_id/*/*.parquet'").rows == [[1]]


def test_copy_is_limited_to_writable_volumes(rt, q, tmp_path):
    q("CREATE VOLUME files")
    bob = make_user(rt, "bob", ("CATALOG", "main", ["USE CATALOG", "USE SCHEMA", "SELECT", "READ VOLUME"]))
    for sql, who in (
        (f"COPY t TO '{tmp_path}/x.csv'", None),
        ("COPY t TO 'az://c/x.parquet'", None),
        ("COPY t TO '/Volumes/main/default/files/../../x.csv'", None),
        ("COPY t TO '/Volumes/main/default/files'", None),
        ("COPY t FROM '/Volumes/main/default/files/x.csv'", None),
        ("COPY t TO '/Volumes/main/default/files/x.csv'", bob),
    ):
        with pytest.raises(LiteBricksError):
            q(sql, who) if who else q(sql)
    assert not list(tmp_path.glob("x.csv"))
