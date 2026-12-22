"""Jobs made of notebooks: parameters, data checks, repair runs and lineage per cell."""

from datetime import UTC, datetime

import pytest
from conftest import make_user
from test_jobs import T, log, script

from litebricks.errors import BadRequest, Conflict, PermissionDenied
from litebricks.notebooks.format import Cell, dump, parse
from litebricks.notebooks.params import fill
from litebricks.notebooks.runner import CellError, NotebookRunner


def notebook(rt, path, *cells):
    script(rt, path, dump([Cell(*c) for c in cells]))


def statuses(run):
    return {t["task_key"]: t["status"] for t in run["tasks"]}


# ================================================================ parameters
def test_fill_replaces_only_parameters():
    p = {"day": "2024-01-01", "n": 3, "who": "O'Brien", "x": None}
    assert (
        fill("a = :day AND b=:n AND c=:who AND d IS :x", p) == "a = '2024-01-01' AND b=3 AND c='O''Brien' AND d IS NULL"
    )
    for same in ("x::DATE", "'text :day'", '":day"', "-- :day", "/* :day */", "a[1:n]", "{'k':n}", "'it''s :day'"):
        assert fill(same, p) == same
    assert fill("FROM '/Volumes/a/b/c/day=:day/x:unknown'", p) == "FROM '/Volumes/a/b/c/day=2024-01-01/x:unknown'"
    assert fill(":who", {"who": "a\\' OR 1=1"}, backslash=True) == "'a\\\\'' OR 1=1'"
    with pytest.raises(BadRequest, match="'nope' has no value"):
        fill("SELECT :nope", p)


def test_parameters_in_an_open_notebook(rt, admin):
    r = NotebookRunner(rt, "admin")
    out = []
    r.run(Cell("python", "params.setdefault('country', 'VN')"), out.append)
    r.run(Cell("sql", "SELECT :country AS c, CAST(:run_date AS DATE) = current_date AS today"), out.append)
    assert out[-1]["rows"] == [["VN", True]]
    with pytest.raises(CellError, match="params.setdefault"):
        r.run(Cell("sql", "SELECT :other"), out.append)


def test_job_parameters_and_run_date(rt, admin):
    notebook(
        rt,
        "p.nb.py",
        ("python", "params.setdefault('country', 'default')\nprint('py', params['run_date'], params['country'])"),
        ("sql", "SELECT 'sql ' || :run_date || ' ' || :country || ' ' || :size AS v"),
    )
    job = rt.jobs.create_job(
        admin,
        "j",
        [{**T("p", "p.nb.py"), "parameters": {"size": "S"}}],
        cron="0 2 * * *",
        timezone_name="Asia/Ho_Chi_Minh",
        parameters={"country": "SG"},
    )
    assert job["parameters"] == {"country": "SG"}
    # 02:00 on the 5th in Ho Chi Minh City is still the 4th in UTC
    [rid] = rt.jobs.tick(datetime(2026, 1, 4, 19, 0, 30, tzinfo=UTC))
    run = rt.jobs.wait(rid, 60)
    text = log(rt, admin, run, "p")
    assert "py 2026-01-05 SG" in text and "sql 2026-01-05 SG S" in text, text
    run = rt.jobs.wait(rt.jobs.run_now(admin, job["id"], {"run_date": "2020-02-02", "country": "VN"})["id"], 60)
    assert "sql 2020-02-02 VN S" in log(rt, admin, run, "p")
    rt.jobs.update_job(admin, job["id"], parameters={})
    run = rt.jobs.wait(rt.jobs.run_now(admin, job["id"])["id"], 60)
    assert " default" in log(rt, admin, run, "p")
    with pytest.raises(BadRequest, match="Invalid parameter name"):
        rt.jobs.create_job(admin, "k", [T("p", "p.nb.py")], parameters={"a b": 1})


# ================================================================ checks
def test_check_cells(rt, admin):
    text = dump([Cell("check", "SELECT 1 AS id WHERE false", "all_good")])
    assert text.startswith("# %% [check] all_good\n# SELECT") and parse(text)[0].kind == "check"
    notebook(
        rt,
        "c.nb.py",
        ("check", "SELECT 1 AS id WHERE false", "all_good"),
        ("check", "SELECT range AS id FROM range(3)", "no_rows"),
        ("python", "print('never')"),
    )
    job = rt.jobs.create_job(admin, "j", [T("c", "c.nb.py")])
    run = rt.jobs.wait(rt.jobs.run_now(admin, job["id"])["id"], 60)
    assert run["status"] == "FAILED"
    assert run["tasks"][0]["checks"] == [{"name": "all_good", "bad_rows": 0}, {"name": "no_rows", "bad_rows": 3}]
    text = log(rt, admin, run, "c")
    assert "Check 'all_good' passed" in text and "Check 'no_rows' failed: 3 bad rows" in text and "never" not in text
    with pytest.raises(CellError, match="must be a SELECT"):
        NotebookRunner(rt, "admin").run(Cell("check", "SHOW CATALOGS"), lambda o: None)


# ================================================================ repair
def test_repair_runs_only_what_did_not_succeed(rt, admin):
    notebook(rt, "a.nb.py", ("sql", "CREATE TABLE main.default.a AS SELECT 1 AS id"))  # would fail if it ran twice
    notebook(rt, "b.nb.py", ("sql", "SELECT * FROM main.default.missing"))
    notebook(rt, "c.nb.py", ("sql", "CREATE OR REPLACE TABLE main.default.c AS SELECT * FROM main.default.b"))
    notebook(rt, "d.nb.py", ("python", "print('d')"))
    job = rt.jobs.create_job(
        admin,
        "j",
        [
            T("a", "a.nb.py"),
            T("b", "b.nb.py", depends_on=["a"]),
            T("c", "c.nb.py", depends_on=["b"]),
            T("d", "d.nb.py", depends_on=["a"]),
        ],
    )
    first = rt.jobs.wait(rt.jobs.run_now(admin, job["id"], {"day": "x"})["id"], 60)
    assert statuses(first) == {"a": "SUCCESS", "b": "FAILED", "c": "SKIPPED", "d": "SUCCESS"}
    with pytest.raises(PermissionDenied):
        rt.jobs.repair_run(make_user(rt, "eve"), first["id"])

    notebook(
        rt, "b.nb.py", ("sql", "CREATE OR REPLACE TABLE main.default.b AS SELECT :day AS day, * FROM main.default.a")
    )
    fixed = rt.jobs.wait(rt.jobs.repair_run(admin, first["id"])["id"], 60)
    assert fixed["id"] == first["id"] and fixed["status"] == "SUCCESS" and fixed["repairs"] == 1
    before, after = ({t["task_key"]: (t["started_at"], t["ended_at"]) for t in r["tasks"]} for r in (first, fixed))
    assert before["a"] == after["a"] and before["d"] == after["d"] and before["b"] != after["b"]
    assert rt.sql.execute(admin, "SELECT * FROM main.default.c").rows == [["x", 1]]  # the same parameters
    with pytest.raises(Conflict, match="Nothing to repair"):
        rt.jobs.repair_run(admin, first["id"])


def test_repair_a_canceled_run_and_wait_for_a_free_slot(rt, admin):
    script(
        rt,
        "slow.py",
        "import time, os\ntime.sleep(60 if not os.path.exists(os.environ['LITEBRICKS_HOME'] + '/go') else 0)",
    )
    job = rt.jobs.create_job(admin, "j", [T("s", "slow.py")])
    one = rt.jobs.run_now(admin, job["id"])
    with pytest.raises(Conflict, match="still active"):
        rt.jobs.repair_run(admin, one["id"])
    rt.jobs.cancel_run(admin, one["id"])
    assert rt.jobs.wait(one["id"], 30)["status"] == "CANCELED"
    two = rt.jobs.run_now(admin, job["id"])
    assert rt.jobs.repair_run(admin, one["id"])["status"] == "PENDING"  # max_concurrent_runs is 1
    (rt.settings.home / "go").write_text("")
    rt.jobs.cancel_run(admin, two["id"])
    assert rt.jobs.wait(one["id"], 30)["status"] == "SUCCESS"


# ================================================================ lineage per cell
def test_lineage_per_cell_and_engines(rt, admin):
    an = make_user(rt, "an")
    path = "Users/an/n.nb.py"
    notebook(
        rt,
        path,
        ("sql", "CREATE OR REPLACE TABLE raw.t AS SELECT 1 AS id"),
        ("sql", "SELECT * FROM raw.t", "t"),
        ("python", "u = t.with_columns(two=2)"),
        ("sql", "CREATE OR REPLACE TABLE silver.u AS SELECT * FROM u"),
    )
    job = rt.jobs.create_job(an, "j", [T("n", path)])
    run = rt.jobs.wait(rt.jobs.run_now(an, job["id"])["id"], 60)
    assert run["tasks"][0]["engines"] == "DuckDB,Polars", log(rt, an, run, "n")
    [task] = rt.jobs.run_lineage(admin, job_id=job["id"])[0]["tasks"]
    assert task["cells"] == [
        {"cell": "1", "reads": [], "writes": ["an.raw.t"]},
        {"cell": "4", "reads": ["an.raw.t"], "writes": ["an.silver.u"]},
    ]
    up = rt.catalog.get_lineage(an, "an.silver.u")["upstream"]
    assert up == [{"name": "an.raw.t", "entity_type": "JOB", "path": path, "cell": "4"}]
    rt.sql.execute(an, "GRANT USE CATALOG, USE SCHEMA, SELECT ON CATALOG an TO bob") if make_user(rt, "bob") else None
    assert (
        rt.catalog.get_lineage(rt.principal("bob"), "an.silver.u")["upstream"][0]["path"] is None
    )  # not their notebook
