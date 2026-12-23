"""Notebooks: the file format, cells that share results, live sessions, and notebooks as job tasks."""

import os
import signal
import time

import pytest
from conftest import make_user
from fastapi.testclient import TestClient
from test_jobs import T, log, script

from litebricks.api.app import create_app
from litebricks.errors import BadRequest, NotFound, PermissionDenied
from litebricks.notebooks.format import Cell, dump, parse
from litebricks.notebooks.runner import CellError, NotebookRunner
from litebricks.runtime import Runtime

NB = "demo.nb.py"


# ================================================================ file format
def test_format_round_trip():
    cells = [
        Cell("markdown", "# Title\n\nSome *text*"),
        Cell("sql", "SELECT 1 AS id\n\n-- comment\n# odd", "orders"),
        Cell("sql", "SELECT * FROM x", "remote", "shop_mysql"),
        Cell("python", "import polars as pl\n\n\nx = 1  # note"),
        Cell("sql", ""),
        Cell("python", ""),
    ]
    text = dump(cells)
    assert parse(text) == cells and dump(parse(text)) == text
    compile(text, "nb", "exec")  # the file is valid Python
    assert "# %% [sql shop_mysql] remote\n# SELECT * FROM x\n" in text


def test_format_accepts_hand_written_files():
    cells = parse("import os\n\n# %%\r\nprint(1)\n# %% [sql] a\nSELECT 1\n#SELECT 2\n# %% [md]\n# hi")
    assert [(c.kind, c.source, c.name) for c in cells] == [
        ("python", "import os", None),
        ("python", "print(1)", None),
        ("sql", "SELECT 1\nSELECT 2", "a"),
        ("markdown", "hi", None),
    ]
    assert parse("") == []


@pytest.mark.parametrize("bad", ["1a", "a b", "class", "a-b", "__x"])
def test_bad_result_names(bad):
    with pytest.raises(BadRequest, match="Invalid result name"):
        Cell("sql", "SELECT 1", bad)


# ================================================================ cells sharing results
@pytest.fixture
def nb(rt):
    """Run cells in one notebook as a normal user ("an")."""
    make_user(rt, "an")
    runner = NotebookRunner(rt, "an")

    def run(source, kind="sql", name=None, connection=None):
        out = []
        runner.run(Cell(kind, source, name, connection), out.append)
        return out

    run.runner = runner
    return run


def test_sql_to_polars_to_sql(rt, nb):
    nb("CREATE TABLE an.silver.orders AS SELECT * FROM (VALUES (1, 10.5), (1, 4.5), (2, 1.0)) t(customer_id, amount)")
    out = nb("SELECT * FROM an.silver.orders", name="orders")
    assert out[0]["type"] == "table" and len(out[0]["rows"]) == 3
    assert nb("type(orders).__name__", "python")[0]["text"] == "LazyFrame\n"
    out = nb(
        "import polars as pl\ntop = orders.group_by('customer_id').agg(pl.col('amount').sum().alias('total'))\n"
        "print('ready')\ntop.sort('customer_id')",
        "python",
    )
    assert out[0] == {"type": "text", "text": "ready"} or out[0]["text"].startswith("ready")
    assert [[r[0], float(r[1])] for r in out[-1]["rows"]] == [[1, 15.0], [2, 1.0]]
    out = nb("CREATE OR REPLACE TABLE an.gold.top AS SELECT * FROM top; SELECT count(*) AS n FROM an.gold.top")
    assert out == [{"type": "table", "columns": [{"name": "n", "type": "BIGINT"}], "rows": [[2]], "truncated": False}]
    # the tables behind the Python frame are known, without a library in the user's code
    assert rt.store.query_one("SELECT 1 FROM lineage WHERE source='an.silver.orders' AND target='an.gold.top'")


def test_frames_win_over_tables_but_not_inside_views(nb):
    nb("CREATE TABLE t AS SELECT 'table' AS v")  # an.raw.t: the default schema
    nb("CREATE VIEW an.raw.vw AS SELECT * FROM an.raw.t")
    nb("import polars as pl\nt = pl.DataFrame({'v': ['frame']})", "python")
    assert nb("SELECT * FROM t")[0]["rows"] == [["frame"]]
    assert nb("SELECT * FROM an.raw.t")[0]["rows"] == [["table"]]
    assert nb("SELECT * FROM vw")[0]["rows"] == [["table"]]
    assert nb("SELECT a.v, b.v FROM t a JOIN T b USING (v)")[0]["rows"] == [["frame", "frame"]]


def test_use_and_large_results(nb):
    nb("USE an.gold")
    nb("CREATE TABLE here AS SELECT 1 AS x")
    assert nb("SELECT x FROM an.gold.here")[0]["rows"] == [[1]]
    out = nb("SELECT * FROM range(5000)", name="big")
    assert len(out[0]["rows"]) == 1000 and out[0]["truncated"]
    assert nb("big.collect().height", "python")[0]["text"] == "5000\n"  # Python gets every row


def test_connection_cell(rt, nb, tmp_path):
    import sqlite3

    with sqlite3.connect(tmp_path / "src.db") as c:
        c.execute("CREATE TABLE items (id INTEGER, v TEXT)")
        c.executemany("INSERT INTO items VALUES (?,?)", [(1, "a"), (2, "b")])
    admin = rt.principal("admin")
    rt.connections.create(admin, "shop", "sqlite", {"path": str(tmp_path / "src.db")}, None)
    with pytest.raises(CellError, match="USE CONNECTION"):
        nb("SELECT * FROM items", name="items", connection="shop")
    rt.catalog.grant(admin, "connection", "shop", "an", ["USE CONNECTION"])
    assert nb("SELECT * FROM items WHERE id > 1;", name="items", connection="shop")[0]["rows"] == [[2, "b"]]
    nb("CREATE TABLE an.raw.items AS SELECT * FROM items")
    assert rt.store.query_one("SELECT 1 FROM lineage WHERE source='connection:shop' AND target='an.raw.items'")


def test_errors_are_readable(rt, nb):
    with pytest.raises(CellError) as e:
        nb("def f():\n    return 1 / 0\nf()", "python")
    assert "line 2, in f" in str(e.value) and "return 1 / 0" in str(e.value) and "litebricks" not in str(e.value)
    with pytest.raises(CellError, match="SyntaxError"):
        nb("x = = 1", "python")
    with pytest.raises(CellError) as e:  # the web app marks this line
        nb("-- totals\nSELECT 1 AS a;\nSELECT a,\nFROM WHERE")
    assert str(e.value).endswith('SQL syntax error near "WHERE"\nFROM WHERE\n     ^^^^^')
    with pytest.raises(CellError, match="last statement must be a SELECT"):
        nb("CREATE TABLE an.raw.z AS SELECT 1 a", name="z")
    rt.sql.execute(rt.principal("admin"), "CREATE TABLE main.default.secret AS SELECT 1 AS x")
    with pytest.raises(CellError, match="USE CATALOG"):
        nb("SELECT * FROM main.default.secret")


# ================================================================ live sessions
def wait_idle(rt, p, path=NB, seconds=40):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        s = rt.notebooks.state(p, path)
        if s["session"] and not any(c["status"] in ("QUEUED", "RUNNING") for c in s["cells"]):
            return s
        time.sleep(0.05)
    raise AssertionError(f"still running: {rt.notebooks.state(p, path)}")


def cells(*sources):
    return [{"id": str(i), "kind": "python", "source": s} for i, s in enumerate(sources)]


@pytest.fixture
def live(rt, admin):
    rt.notebooks.write(admin, NB, [])
    return rt


def test_session_keeps_variables_and_stops_after_a_failure(live, admin):
    live.notebooks.run(admin, NB, cells("x = 20", "x + 1", "boom", "print('never')"))
    s = wait_idle(live, admin)
    assert [c["status"] for c in s["cells"]] == ["SUCCESS", "SUCCESS", "FAILED", "CANCELED"]
    assert (
        s["cells"][1]["outputs"] == [{"type": "text", "text": "21\n"}]
        and "NameError" in s["cells"][2]["outputs"][0]["text"]
    )
    live.notebooks.run(admin, NB, [{"id": "9", "kind": "python", "source": "x * 2"}])  # the session is still there
    s2 = wait_idle(live, admin)
    assert s2["cells"][-1]["outputs"][0]["text"] == "40\n" and s2["session"]["id"] == s["session"]["id"]
    newer = live.notebooks.state(admin, NB, s["session"]["id"], s["session"]["rev"])
    assert [c["id"] for c in newer["cells"]] == ["9"]  # only what changed
    live.notebooks.close(admin, NB)
    live.notebooks.run(admin, NB, cells("x"))
    assert wait_idle(live, admin)["cells"][0]["status"] == "FAILED"  # restarted: no variables


def test_stop_a_cell_and_keep_the_variables(live, admin):
    live.notebooks.run(
        admin, NB, cells("y = 7", "import time\nprint('on', flush=True)\ntime.sleep(60)", "print('never')")
    )
    end = time.monotonic() + 30
    while time.monotonic() < end and "on" not in str(live.notebooks.state(admin, NB)["cells"][1]["outputs"]):
        time.sleep(0.05)  # output shows up while the cell still runs
    live.notebooks.interrupt(admin, NB)
    assert [c["status"] for c in wait_idle(live, admin)["cells"]] == ["SUCCESS", "CANCELED", "CANCELED"]
    live.notebooks.run(admin, NB, cells("y"))
    assert wait_idle(live, admin)["cells"][-1]["outputs"][0]["text"] == "7\n"


def test_stop_a_long_query(live, admin):
    live.notebooks.run(
        admin,
        NB,
        [
            {
                "id": "q",
                "kind": "sql",
                "source": "SELECT sum(a.range * b.range) FROM range(10000000) a, range(1000000) b",
            }
        ],
    )
    end = time.monotonic() + 30
    while time.monotonic() < end and live.notebooks.state(admin, NB)["cells"][0]["status"] != "RUNNING":
        time.sleep(0.05)
    time.sleep(0.5)
    live.notebooks.interrupt(admin, NB)
    s = wait_idle(live, admin, seconds=15)
    assert s["cells"][0]["status"] in ("CANCELED", "FAILED")


@pytest.mark.skipif(os.name == "nt", reason="uses POSIX signals")
def test_a_killed_process_is_reported(live, admin):
    live.notebooks.run(admin, NB, cells(f"import os\nos.kill(os.getpid(), {int(signal.SIGKILL)})"))
    s = wait_idle(live, admin)
    assert s["cells"][0]["status"] == "FAILED" and "too much memory" in s["cells"][0]["outputs"][0]["text"]
    assert s["session"]["status"] == "RUNNING"  # only Python ended; the next cell starts it again
    live.notebooks.run(admin, NB, cells("'fine again'"))
    assert wait_idle(live, admin)["cells"][0]["status"] == "SUCCESS"


def test_slots_idle_timeout_and_dead_worker(rt, admin):
    small = Runtime.open(rt.settings.home, storage_uri=rt.settings.storage_uri, max_notebooks=1)
    try:
        for n in ("a.nb.py", "b.nb.py"):
            small.notebooks.write(admin, n, [])
            small.notebooks.run(admin, n, cells("1"))
        wait_idle(small, admin, "a.nb.py")
        assert small.notebooks.state(admin, "b.nb.py")["session"]["status"] == "QUEUED"  # waits for a free slot
        small.store.execute("UPDATE nb_sessions SET used_at=1 WHERE path='a.nb.py'")
        wait_idle(small, admin, "b.nb.py")
        assert "without use" in small.notebooks.state(admin, "a.nb.py")["session"]["message"]
    finally:
        small.close()
    assert "server was stopped" in rt.notebooks.state(admin, "b.nb.py")["session"]["message"]
    rt.store.execute("UPDATE nb_sessions SET status='RUNNING', heartbeat_at=1 WHERE path='b.nb.py'")
    rt.notebooks.maintain(30)
    assert "worker of this notebook stopped" in rt.notebooks.state(admin, "b.nb.py")["session"]["message"]


def test_only_your_own_notebooks(rt, admin):
    bob, eve = make_user(rt, "bob"), make_user(rt, "eve")
    rt.notebooks.write(bob, "Users/bob/a.nb.py", [])
    for call in (
        lambda: rt.notebooks.read(eve, "Users/bob/a.nb.py"),
        lambda: rt.notebooks.write(eve, "Users/bob/a.nb.py", []),
        lambda: rt.notebooks.run(eve, "Users/bob/a.nb.py", cells("1")),
    ):
        with pytest.raises(PermissionDenied):
            call()
    with pytest.raises(NotFound):
        rt.notebooks.run(bob, "Users/bob/missing.nb.py", cells("1"))
    with pytest.raises(BadRequest, match="ends in"):
        rt.notebooks.write(bob, "Users/bob/a.py", [])


def test_http(rt):
    c = TestClient(create_app(rt, run_scheduler=False))
    c.headers["Authorization"] = f"Bearer {(rt.settings.home / 'admin_token').read_text()}"
    body = {
        "path": NB,
        "cells": [
            {"kind": "sql", "source": "SELECT 1 AS one", "name": "o"},
            {"kind": "python", "source": "o.collect()"},
        ],
    }
    assert c.put("/api/2.0/notebooks", json=body).status_code == 200
    got = c.get("/api/2.0/notebooks", params={"path": NB}).json()["cells"]
    assert [x["engine"] for x in got] == ["DuckDB", "Polars"]
    r = c.post(
        "/api/2.0/notebooks/run",
        json={
            "path": NB,
            "cells": [{"id": str(i), **{k: x[k] for k in ("kind", "source", "name")}} for i, x in enumerate(got)],
        },
    )
    assert r.status_code == 200 and len(r.json()["cells"]) == 2
    s = wait_idle(rt, rt.principal("admin"))
    assert s["cells"][1]["outputs"][0]["rows"] == [[1]]
    q = {x["name"]: x for x in c.get("/api/2.0/compute").json()["queues"]}
    assert q["interactive"]["running"] == 1 and q["interactive"]["slots"] == 8
    assert c.post("/api/2.0/notebooks/restart", json={"path": NB}).status_code == 200


# ================================================================ as a job task
def test_notebook_as_job_task(rt, admin):
    script(rt, "helper.py", "FACTOR = 3")
    script(rt, "nb/helper2.py", "FACTOR = 5")
    ok = dump(
        [
            Cell("markdown", "Load"),
            Cell("sql", "SELECT 2 AS n", "src"),
            Cell(
                "python",
                "from helper2 import FACTOR\nout = src.with_columns(n=src.collect()['n'] * FACTOR)\nprint('hello')",
            ),
            Cell("sql", "CREATE OR REPLACE TABLE main.default.res AS SELECT * FROM out"),
        ]
    )
    script(rt, "nb/ok.nb.py", ok)
    script(rt, "nb/bad.nb.py", dump([Cell("sql", "SELECT 1"), Cell("python", "1/0"), Cell("python", "print('never')")]))
    job = rt.jobs.create_job(admin, "j", [T("ok", "nb/ok.nb.py"), T("bad", "nb/bad.nb.py")])
    run = rt.jobs.wait(rt.jobs.run_now(admin, job["id"])["id"], 60)
    assert {t["task_key"]: t["status"] for t in run["tasks"]} == {"ok": "SUCCESS", "bad": "FAILED"}, log(
        rt, admin, run, "ok"
    )
    text = log(rt, admin, run, "ok")
    assert "--- cell 2 | DuckDB | src" in text and "--- cell 3 | Polars" in text and "hello" in text
    bad = log(rt, admin, run, "bad")
    assert "Cell 2 failed" in bad and "ZeroDivisionError" in bad and "never" not in bad
    assert rt.sql.execute(admin, "SELECT * FROM main.default.res").rows == [[10]]
    assert rt.store.query_one("SELECT 1 FROM lineage WHERE target='main.default.res' AND run_id=?", (run["id"],))
