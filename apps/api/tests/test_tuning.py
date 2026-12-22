"""Milestone 6: writes that stream, compaction, waiting time and memory of tasks."""

import _thread
import os
import threading
import time
from dataclasses import replace

import pyarrow as pa
import pytest
from conftest import make_user, rows, sql
from test_jobs import T, script
from test_notebook_jobs import notebook

from litebricks.engine import compaction
from litebricks.engine.compaction import small_files
from litebricks.engine.sql.query import clean_spill, spill_dir
from litebricks.engine.stream import BATCH_ROWS, Stream
from litebricks.errors import BadRequest, PermissionDenied
from litebricks.jobs.memory import machine, peak


def delta(rt, name="main.default.t"):
    return rt.tables.open_delta(rt.catalog.find_table(name))


# ================================================================ writes
def test_a_write_takes_one_batch_at_a_time(rt, admin):
    waiting = most = 0

    def batches():
        nonlocal waiting, most
        for i in range(50):
            waiting += 1
            most = max(most, waiting)
            yield pa.record_batch({"x": pa.array([i] * 1000)})
            waiting -= 1

    s = Stream(pa.RecordBatchReader.from_batches(pa.schema({"x": pa.int64()}), batches()))
    assert rt.tables.write(admin, "main.default.t", s)["rows"] == 50_000
    assert most == 1
    assert rows(sql(rt, admin, "SELECT count(*), max(x) FROM main.default.t")) == [(50_000, 49)]


def test_large_results_are_written_completely(rt, admin):
    n = BATCH_ROWS * 3 + 7
    sql(rt, admin, f"CREATE TABLE main.default.t AS SELECT i, 'v' || i AS s FROM range({n}) t(i)")
    r = sql(rt, admin, "INSERT INTO main.default.t (s) SELECT s FROM main.default.t")
    assert r.rows_affected == n
    assert rows(sql(rt, admin, "SELECT count(*), count(i), count(DISTINCT s) FROM main.default.t")) == [(2 * n, n, n)]
    sql(rt, admin, "CREATE TABLE main.default.empty AS SELECT * FROM main.default.t WHERE false")
    assert rows(sql(rt, admin, "SELECT count(*) FROM main.default.empty")) == [(0,)]


def test_an_error_in_the_middle_leaves_the_table_as_it_was(rt, admin):
    """The first rows are already on their way to storage when the last one fails."""
    value = f"CASE WHEN i = {BATCH_ROWS * 4} THEN 'oops' ELSE '1' END"
    bad = f"SELECT CAST({value} AS INT) AS x FROM range({BATCH_ROWS * 5}) t(i)"
    with pytest.raises(BadRequest, match="Could not convert string 'oops'"):
        sql(rt, admin, f"CREATE TABLE main.default.t AS {bad}")
    assert not rt.sql._exists("main.default.t")
    sql(rt, admin, "CREATE TABLE main.default.t AS SELECT 1 AS x")
    for write in ("INSERT INTO main.default.t", "CREATE OR REPLACE TABLE main.default.t AS"):
        with pytest.raises(BadRequest, match="Could not convert string 'oops'"):
            sql(rt, admin, f"{write} {bad}")
    assert rows(sql(rt, admin, "SELECT * FROM main.default.t")) == [(1,)]
    assert delta(rt).version() == 0


def test_stop_and_the_time_limit_end_a_write(rt, admin):
    long = "CREATE TABLE main.default.t AS SELECT i, i % 7 AS h FROM range(100000000000) t(i)"
    threading.Timer(1, _thread.interrupt_main).start()  # what the Stop button of a notebook does
    started = time.monotonic()
    with pytest.raises(KeyboardInterrupt):
        sql(rt, admin, long)
    rt.sql.settings = replace(rt.settings, query_timeout_seconds=1)
    with pytest.raises(BadRequest, match="exceeded the time limit"):
        sql(rt, admin, long)
    assert time.monotonic() - started < 15
    assert not rt.sql._exists("main.default.t")
    assert not list(rt.settings.catalogs_dir.rglob("*.parquet"))


def test_what_does_not_fit_in_memory_goes_to_disk(rt, admin):
    rt.sql.settings = replace(rt.settings, duckdb_memory_limit="100MB", duckdb_threads=2)
    q = "SELECT count(*) FROM (SELECT i, sum(i) FROM range(6000000) t(i) GROUP BY i)"
    assert rows(sql(rt, admin, q)) == [(6_000_000,)]
    root = spill_dir(rt.settings.home)
    assert list(root.iterdir()) == []  # DuckDB removes its files
    left = root / "of-a-killed-process"
    left.mkdir()
    clean_spill(rt.settings.home)
    assert left.exists()  # it may belong to a query that still runs
    clean_spill(rt.settings.home, now=time.time() + 3 * 24 * 3600)
    assert not left.exists()


def test_too_little_disk_gives_advice_that_users_can_follow(rt, admin, monkeypatch):
    monkeypatch.setattr("litebricks.engine.sql.query.SPILL_SHARE", 0)
    rt.sql.settings = replace(rt.settings, duckdb_memory_limit="100MB", duckdb_threads=2)
    q = "SELECT i, sum(i) s FROM range(6000000) t(i) GROUP BY i"
    for statement in (f"SELECT count(*) FROM ({q})", f"CREATE TABLE main.default.t AS {q}"):
        with pytest.raises(BadRequest, match="work in parts") as e:
            sql(rt, admin, statement)
        assert "SET " not in str(e.value)


# ================================================================ compaction
def fill(rt, admin, n, start=0):
    for i in range(start, n):
        sql(rt, admin, f"INSERT INTO main.default.t VALUES ({i})")


def test_a_write_that_leaves_too_many_small_files_joins_them(rt, admin):
    rt.settings = replace(rt.settings, compact_files=5)
    sql(rt, admin, "CREATE TABLE main.default.t (x BIGINT)")
    fill(rt, admin, 5)
    assert small_files(delta(rt)) == 4
    fill(rt, admin, 6, start=5)
    assert small_files(delta(rt)) == 0
    assert rows(sql(rt, admin, "SELECT count(*), sum(x) FROM main.default.t")) == [(6, 15)]
    actions = [e["action"] for e in rt.catalog.list_audit(admin, 5)]
    assert "AUTO_OPTIMIZE" in actions


def test_zero_turns_it_off_and_a_problem_does_not_fail_the_write(rt, admin, monkeypatch):
    rt.settings = replace(rt.settings, compact_files=0)
    sql(rt, admin, "CREATE TABLE main.default.t (x BIGINT)")
    fill(rt, admin, 3)
    assert small_files(delta(rt)) == 2
    rt.settings = replace(rt.settings, compact_files=1)
    monkeypatch.setattr(compaction.Compaction, "_compact", lambda *a: 1 / 0)
    fill(rt, admin, 4, start=3)
    assert rows(sql(rt, admin, "SELECT count(*) FROM main.default.t")) == [(4,)]


def test_optimize_button_needs_the_right_to_change_the_table(rt, admin):
    from litebricks.engine.tables import DeltaTable

    lan = make_user(rt, "lan")
    sql(rt, admin, "CREATE TABLE main.default.t (x BIGINT)")
    fill(rt, admin, 3)
    with pytest.raises(PermissionDenied):
        rt.tables.optimize(lan, "main.default.t")
    assert rt.tables.describe(admin, "main.default.t")["small_files"] == 2
    assert rt.tables.optimize(admin, "main.default.t") == {"files_removed": 3, "files_added": 1}
    assert "good size" in sql(rt, admin, "OPTIMIZE main.default.t").message
    assert isinstance(delta(rt), DeltaTable)


def test_files_are_only_counted_inside_their_partition(tmp_path):
    from deltalake import DeltaTable, write_deltalake

    for i in range(3):  # three days with one file each: nothing to join
        write_deltalake(str(tmp_path / "t"), pa.table({"d": [i], "x": [1]}), partition_by=["d"], mode="append")
    assert small_files(DeltaTable(str(tmp_path / "t"))) == 0
    write_deltalake(str(tmp_path / "t"), pa.table({"d": [1], "x": [2]}), mode="append")
    assert small_files(DeltaTable(str(tmp_path / "t"))) == 1


# ================================================================ memory and waiting
linux = pytest.mark.skipif(not os.path.exists("/proc/self/status"), reason="needs /proc")


@linux
def test_memory_of_a_process_and_the_machine():
    assert peak() > 10 * 2**20
    assert peak(2**22 + 1) is None  # no such process
    m = machine()
    assert 0 < m["memory_available"] < m["memory_total"]


@linux
def test_a_run_shows_the_memory_of_both_engines(rt, admin):
    notebook(
        rt,
        "nb.nb.py",
        ("sql", "SELECT i FROM range(10) t(i)", "some"),
        ("python", "big = bytearray(300 * 1024 * 1024)"),
        ("python", "del big"),
    )
    script(rt, "s.py", "x = bytearray(200 * 1024 * 1024)\nimport time; time.sleep(1)")
    jid = rt.jobs.create_job(admin, "j", [T("nb", "nb.nb.py"), T("py", "s.py")])["id"]
    run = rt.jobs.wait(rt.jobs.run_now(admin, jid)["id"], 60)
    assert run["status"] == "SUCCESS"
    nb, py = run["tasks"]
    assert nb["sql_memory"] > 50 * 2**20
    assert nb["python_memory"] > 300 * 2**20  # the most, although it was given back
    assert py["sql_memory"] > 200 * 2**20
    assert py["python_memory"] is None
    assert nb["wait_seconds"] < 30

    heavy = rt.jobs.queue.heaviest(None)
    assert [t["task_key"] for t in heavy] == ["nb", "py"]
    assert rt.jobs.queue.heaviest(["lan"]) == []
    assert len(rt.jobs.queue.heaviest(["admin"])) == 2


def test_the_queue_shows_how_long_tasks_wait(rt, admin):
    script(rt, "ok.py", "pass")
    queue = rt.jobs.queue
    rt.jobs.ensure_workers = lambda: None  # nobody takes the task but this test
    jid = rt.jobs.create_job(admin, "j", [T("a", "ok.py"), T("b", "ok.py")])["id"]
    rid = rt.jobs.run_now(admin, jid)["id"]

    def etl():
        return next(q for q in queue.status(["etl"])["queues"] if q["name"] == "etl")

    rt.store.execute("UPDATE task_runs SET available_at=available_at-60 WHERE run_id=? AND task_key='a'", (rid,))
    rt.store.execute("UPDATE task_runs SET available_at=available_at+60 WHERE run_id=? AND task_key='b'", (rid,))
    assert 60 <= etl()["waiting_seconds"] < 90  # b waits for its retry, not for a worker
    assert etl()["day"] is None
    assert queue.claim("w1", "host", ["etl"]).key == "a"
    assert etl()["waiting_seconds"] is None
    assert etl()["day"]["tasks"] == 1
    assert 60 <= etl()["day"]["longest_wait_seconds"] < 90
