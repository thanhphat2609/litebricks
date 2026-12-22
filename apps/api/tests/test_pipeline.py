"""YAML pipelines (source of truth for jobs) and the per-run lineage view. Runs on local disk or blob (see conftest)."""

import socket
import sqlite3

import polars as pl
import pytest
import yaml
from conftest import POSTGRES, make_user

from litebricks.errors import BadRequest, Conflict, PermissionDenied
from litebricks.jobs.pipeline import dump_pipeline, parse_pipeline

GOOD = """
name: demo
description: two steps
schedule: {cron: "0 2 * * *", timezone: UTC, paused: true}
max_concurrent_runs: 2
tasks:
  - key: a
    file: etl/a.py
    parameters: {n: 3}
    retries: 1
    retry_delay_seconds: 2
    timeout_seconds: 60
  - key: b
    file: etl/b.py
    depends_on: [a]
"""


def put(rt, rel, text):
    rt.workspace.fs.write_bytes(rel, text.encode("utf-8"))


# ================================================================ parsing
def test_parse_valid():
    spec = parse_pipeline(GOOD)
    assert spec["name"] == "demo" and spec["cron"] == "0 2 * * *" and spec["schedule_paused"] is True
    assert spec["max_concurrent_runs"] == 2
    a, b = spec["tasks"]
    assert (
        a["task_key"],
        a["file_path"],
        a["parameters"],
        a["max_retries"],
        a["retry_delay_seconds"],
        a["timeout_seconds"],
    ) == ("a", "etl/a.py", {"n": 3}, 1, 2, 60)
    assert b["depends_on"] == ["a"] and b["max_retries"] == 0


@pytest.mark.parametrize(
    "text,msg",
    [
        ("name: x\ntasks: []", "non-empty list"),
        ("tasks: [{key: a, file: a.py}]", "'name' is required"),
        ("name: x\ntasks: [{key: a, file: a.py}]\nbogus: 1", "unknown key"),
        ("name: x\ntasks: [{key: a, file: a.py, depend_on: [b]}]", "unknown key"),  # typo is an error, not ignored
        ("name: x\ntasks: [{key: a, file: a.py}, {key: a, file: b.py}]", "duplicate task key"),
        ("name: x\ntasks: [{key: a}]", "needs a 'file'"),
        ("name: x\ntasks: [{file: a.py}]", "needs a 'key'"),
        ("name: x\ntasks: [{key: a, file: a.py, retries: lots}]", "whole number"),
        ("name: x\ntasks: [{key: a, file: a.py, retries: true}]", "whole number"),
        ("name: x\ntasks: [{key: a, file: a.py, retries: 99}]", "between 0 and 10"),
        ("name: x\nschedule: {timezone: UTC}\ntasks: [{key: a, file: a.py}]", "cron is required"),
        ("name: x\ntasks: [{key: a, file: a.py, depends_on: a}]", "list of task keys"),
        ("- just\n- a list", "mapping"),
    ],
)
def test_parse_rejects(text, msg):
    with pytest.raises(BadRequest, match=msg):
        parse_pipeline(text)


def test_parse_reports_yaml_syntax_error_with_line():
    with pytest.raises(BadRequest, match=r"line [0-9]+, column [0-9]+"):
        parse_pipeline("name: x\ntasks:\n  - key: [unclosed\n")


def test_dump_roundtrip():
    spec = parse_pipeline(GOOD)
    job = {
        "name": spec["name"],
        "description": spec["description"],
        "schedule": {"cron": spec["cron"], "timezone": "UTC", "paused": True},
        "max_concurrent_runs": 2,
        "timeout_seconds": None,
        "tasks": spec["tasks"],
    }
    again = parse_pipeline(dump_pipeline(job))
    assert again["tasks"] == spec["tasks"] and again["cron"] == spec["cron"] and again["name"] == "demo"


# ================================================================ sync = create / update the job from the file
def test_sync_creates_then_updates_same_job(rt, admin):
    put(rt, "etl/a.py", "print('a')\n")
    put(rt, "etl/b.py", "print('b')\n")
    put(rt, "jobs/demo.yaml", GOOD)
    r1 = rt.jobs.sync_yaml(admin, "jobs/demo.yaml")
    job = r1["job"]
    assert r1["created"] and job["yaml_path"] == "jobs/demo.yaml" and len(job["yaml_sha"]) == 12
    assert [t["task_key"] for t in job["tasks"]] == ["a", "b"] and job["schedule"]["paused"] is True

    put(
        rt,
        "jobs/demo.yaml",
        GOOD.replace("max_concurrent_runs: 2", "max_concurrent_runs: 3").replace("retries: 1", "retries: 2"),
    )
    r2 = rt.jobs.sync_yaml(admin, "jobs/demo.yaml")
    assert not r2["created"] and r2["job"]["id"] == job["id"]
    assert r2["job"]["max_concurrent_runs"] == 3 and r2["job"]["tasks"][0]["max_retries"] == 2
    assert r2["job"]["yaml_sha"] != job["yaml_sha"]
    assert len(rt.jobs.list_jobs(admin)) == 1  # still one job for one file


def test_invalid_yaml_leaves_job_untouched(rt, admin):
    put(rt, "etl/a.py", "pass\n")
    put(rt, "etl/b.py", "pass\n")
    put(rt, "jobs/demo.yaml", GOOD)
    job = rt.jobs.sync_yaml(admin, "jobs/demo.yaml")["job"]
    put(rt, "jobs/demo.yaml", GOOD.replace("etl/b.py", "etl/missing.py"))
    with pytest.raises(BadRequest, match="does not exist"):
        rt.jobs.sync_yaml(admin, "jobs/demo.yaml")
    put(rt, "jobs/demo.yaml", GOOD.replace("depends_on: [a]", "depends_on: [nope]"))
    with pytest.raises(BadRequest):
        rt.jobs.sync_yaml(admin, "jobs/demo.yaml")
    assert rt.jobs.get_job(admin, job["id"])["yaml_sha"] == job["yaml_sha"]


def test_yaml_job_cannot_be_edited_by_hand_but_can_be_deleted(rt, admin):
    put(rt, "etl/a.py", "pass\n")
    put(rt, "jobs/one.yaml", "name: one\ntasks: [{key: a, file: etl/a.py}]\n")
    job = rt.jobs.sync_yaml(admin, "jobs/one.yaml")["job"]
    with pytest.raises(Conflict, match="jobs/one.yaml"):
        rt.jobs.update_job(admin, job["id"], name="renamed")
    rt.jobs.delete_job(admin, job["id"])
    assert rt.jobs.list_jobs(admin) == []


def test_sync_rejects_non_yaml_and_missing_file(rt, admin):
    with pytest.raises(BadRequest, match=".yaml"):
        rt.jobs.sync_yaml(admin, "jobs/x.json")
    with pytest.raises(Exception, match="does not exist"):
        rt.jobs.sync_yaml(admin, "jobs/none.yaml")


def test_user_syncs_only_own_files(rt, admin):
    u = make_user(rt, "ann", ("CATALOG", "main", ["USE CATALOG"]))
    put(rt, "Users/ann/etl/a.py", "pass\n")
    put(rt, "Users/ann/jobs/p.yaml", "name: ann_job\ntasks: [{key: a, file: Users/ann/etl/a.py}]\n")
    assert rt.jobs.sync_yaml(u, "Users/ann/jobs/p.yaml")["job"]["owner"] == "ann"
    put(rt, "Users/ann/jobs/evil.yaml", "name: evil\ntasks: [{key: a, file: Users/admin/etl/a.py}]\n")
    put(rt, "Users/admin/etl/a.py", "pass\n")
    with pytest.raises(PermissionDenied):
        rt.jobs.sync_yaml(u, "Users/ann/jobs/evil.yaml")
    put(rt, "Users/admin/jobs/theirs.yaml", "name: t\ntasks: [{key: a, file: Users/admin/etl/a.py}]\n")
    with pytest.raises(PermissionDenied):
        rt.jobs.sync_yaml(u, "Users/admin/jobs/theirs.yaml")


def test_export_yaml_of_a_hand_made_job(rt, admin):
    put(rt, "etl/a.py", "pass\n")
    job = rt.jobs.create_job(
        admin, "manual", [{"task_key": "a", "file_path": "etl/a.py", "max_retries": 1}], cron="*/5 * * * *"
    )
    text = rt.jobs.export_yaml(admin, job["id"])
    doc = yaml.safe_load(text)
    assert doc["name"] == "manual" and doc["tasks"][0] == {"key": "a", "file": "etl/a.py", "retries": 1}
    assert parse_pipeline(text)["cron"] == "*/5 * * * *"


# ================================================================ a run records which YAML / script / node
def test_run_records_yaml_script_and_node(rt, admin):
    put(rt, "etl/a.py", "print('a')\n")
    put(rt, "jobs/r.yaml", "name: r\ntasks: [{key: a, file: etl/a.py}]\n")
    job = rt.jobs.sync_yaml(admin, "jobs/r.yaml")["job"]
    run = rt.jobs.wait(rt.jobs.run_now(admin, job["id"])["id"], 120)
    assert run["status"] == "SUCCESS"
    assert run["yaml_path"] == "jobs/r.yaml" and run["yaml_sha"] == job["yaml_sha"]
    t = run["tasks"][0]
    assert t["script_path"] == "etl/a.py" and len(t["script_sha"]) == 12
    assert t["host"] == socket.gethostname() and t["worker"] and t["queue"] == "etl"


# ================================================================ Admin lineage view
def test_run_lineage_shows_reads_writes_and_connection_sources(rt, admin, tmp_path):
    db = tmp_path / "src.db"
    c = sqlite3.connect(db)
    c.execute("create table orders(id integer, customer text)")
    c.executemany("insert into orders values (?,?)", [(1, "a"), (2, "b")])
    c.commit()
    c.close()
    rt.connections.create(admin, "shop", "sqlite", {"path": str(db)})
    rt.tables.write(admin, "main.default.dim", pl.DataFrame({"k": [1]}))
    put(
        rt,
        "etl/bronze.py",
        "import litebricks as lb\n"
        "df = lb.read_sql('shop', 'select * from orders')\n"
        "lb.write_table(df, 'main.default.bronze_orders', mode='overwrite')\n",
    )
    put(
        rt,
        "etl/silver.py",
        "import litebricks as lb\n"
        "df = lb.read_table('main.default.bronze_orders')\n"
        "d = lb.read_table('main.default.dim')\n"
        "lb.write_table(df, 'main.default.silver_orders', mode='overwrite')\n",
    )
    put(
        rt,
        "jobs/etl.yaml",
        "name: etl\ntasks:\n  - {key: bronze, file: etl/bronze.py}\n"
        "  - {key: silver, file: etl/silver.py, depends_on: [bronze]}\n",
    )
    job = rt.jobs.sync_yaml(admin, "jobs/etl.yaml")["job"]
    run = rt.jobs.wait(rt.jobs.run_now(admin, job["id"])["id"], 180)
    assert run["status"] == "SUCCESS", [rt.jobs.get_task_log(admin, run["id"], k)["text"] for k in ("bronze", "silver")]

    rep = rt.jobs.run_lineage(admin, 10)
    r = next(x for x in rep if x["id"] == run["id"])
    assert r["job_name"] == "etl" and r["yaml_path"] == "jobs/etl.yaml"
    by = {t["task_key"]: t for t in r["tasks"]}
    assert by["bronze"]["reads"] == ["connection:shop"] and by["bronze"]["writes"] == ["main.default.bronze_orders"]
    assert by["silver"]["reads"] == ["main.default.bronze_orders", "main.default.dim"]
    assert by["silver"]["writes"] == ["main.default.silver_orders"]
    assert by["silver"]["script_path"] == "etl/silver.py" and by["silver"]["host"] == socket.gethostname()

    # the table-level view now starts at the external database
    lin = rt.catalog.get_lineage(admin, "main.default.bronze_orders")
    assert {"name": "connection:shop", "entity_type": "JOB", "path": None, "cell": None} in lin["upstream"]


def test_run_lineage_is_admin_only(rt, admin):
    u = make_user(rt, "bob")
    with pytest.raises(PermissionDenied):
        rt.jobs.run_lineage(u)


@pytest.mark.skipif(POSTGRES is not None, reason="files of SQLite")
def test_old_database_files_are_migrated(tmp_path):
    """A metastore created before these columns existed must open and work (ALTER TABLE migration)."""
    from litebricks.runtime import Runtime

    home = tmp_path / "old"
    r = Runtime.open(home)
    r.close()
    con = sqlite3.connect(home / "metastore.db")
    con.executescript("""
        DROP INDEX IF EXISTS idx_jobs_yaml;
        ALTER TABLE jobs DROP COLUMN yaml_path; ALTER TABLE jobs DROP COLUMN yaml_sha;
        ALTER TABLE job_runs DROP COLUMN yaml_path; ALTER TABLE job_runs DROP COLUMN yaml_sha;
        ALTER TABLE task_runs DROP COLUMN script_path; ALTER TABLE task_runs DROP COLUMN script_sha;
        ALTER TABLE task_runs DROP COLUMN host; ALTER TABLE task_runs DROP COLUMN worker;
        ALTER TABLE task_runs DROP COLUMN queue;
        DROP INDEX IF EXISTS idx_lineage_run;
        ALTER TABLE lineage DROP COLUMN run_id; ALTER TABLE lineage DROP COLUMN task_key;
    """)
    con.commit()
    con.close()
    r2 = Runtime.open(home)
    try:
        cols = {row[1] for row in sqlite3.connect(home / "metastore.db").execute("pragma table_info(task_runs)")}
        assert {"script_sha", "host", "worker", "queue", "script_path"} <= cols
        assert r2.jobs.list_jobs(r2.principal("admin")) == []
    finally:
        r2.close()


def test_run_lineage_records_a_write_that_reads_nothing(rt, admin):
    put(
        rt,
        "etl/const.py",
        "import litebricks as lb\nlb.write_table(lb.sql('select 1 as x'), 'main.default.const', mode='overwrite')\n",
    )
    put(rt, "jobs/const.yaml", "name: const\ntasks: [{key: c, file: etl/const.py}]\n")
    job = rt.jobs.sync_yaml(admin, "jobs/const.yaml")["job"]
    run = rt.jobs.wait(rt.jobs.run_now(admin, job["id"])["id"], 120)
    assert run["status"] == "SUCCESS"
    t = next(x for x in rt.jobs.run_lineage(admin, 5) if x["id"] == run["id"])["tasks"][0]
    assert t["reads"] == [] and t["writes"] == ["main.default.const"]
    assert rt.catalog.get_lineage(admin, "main.default.const")["upstream"] == []  # the empty source is not shown
