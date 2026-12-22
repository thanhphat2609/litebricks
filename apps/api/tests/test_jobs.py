import time
from datetime import UTC, datetime

import polars as pl
import pytest
from conftest import make_user

from litebricks.errors import BadRequest, Conflict, NotFound, PermissionDenied


def script(rt, rel, body):
    rt.workspace.fs.write_bytes(rel, body.encode("utf-8"))  # local disk or blob, depending on LITEBRICKS_STORAGE_URI
    return rel


def T(key, path, **kw):
    return {"task_key": key, "file_path": path, **kw}


def run_job(rt, admin, tasks, params=None, timeout=60, **jobkw):
    job = rt.jobs.create_job(admin, "j", tasks, **jobkw)
    run = rt.jobs.run_now(admin, job["id"], params)
    return job, rt.jobs.wait(run["id"], timeout)


def log(rt, admin, run, key):
    return rt.jobs.get_task_log(admin, run["id"], key)["text"]


# ================================================================ the headline feature
def test_job_runs_python_file_that_reads_and_writes_tables(rt, admin):
    rt.tables.write(admin, "main.default.orders", pl.DataFrame({"id": [1, 2, 3], "amount": [5, 50, 500]}))
    script(
        rt,
        "etl/big_orders.py",
        """
import litebricks as lb
threshold = lb.param("threshold", 10)
df = lb.sql(f"SELECT * FROM main.default.orders WHERE amount > {threshold}")
print("rows:", df.height)
lb.write_table(df, "main.default.big_orders", mode="overwrite")
lf = lb.table("main.default.big_orders")
print("count:", lf.collect().height, "user:", lb.current_user())
""",
    )
    job, run = run_job(rt, admin, [T("t", "etl/big_orders.py")], params={"threshold": 100})
    assert run["status"] == "SUCCESS", log(rt, admin, run, "t")
    assert rt.tables.read(admin, "main.default.big_orders")["id"].to_list() == [3]
    assert "rows: 1" in log(rt, admin, run, "t")
    assert run["tasks"][0]["exit_code"] == 0
    lin = rt.catalog.get_lineage(admin, "main.default.big_orders")
    assert lin["upstream"] == [{"name": "main.default.orders", "entity_type": "JOB", "path": None, "cell": None}]


def test_default_param_and_task_params(rt, admin):
    script(rt, "p.py", 'import litebricks as lb\nprint("T=%s,D=%s" % (lb.param("t"), lb.param("d", "dflt")))')
    _, run = run_job(rt, admin, [T("a", "p.py", parameters={"t": "task"})])
    assert "T=task,D=dflt" in log(rt, admin, run, "a")
    job = rt.jobs.create_job(admin, "j2", [T("a", "p.py", parameters={"t": "task"})])
    run = rt.jobs.wait(rt.jobs.run_now(admin, job["id"], {"t": "override"})["id"])
    assert "T=override" in log(rt, admin, run, "a")


def test_failure_captures_traceback_and_exit_code(rt, admin):
    script(rt, "boom.py", 'raise RuntimeError("kaboom")')
    _, run = run_job(rt, admin, [T("a", "boom.py")])
    assert run["status"] == "FAILED" and run["tasks"][0]["exit_code"] == 1
    assert "kaboom" in log(rt, admin, run, "a")


# ================================================================ DAG
def test_dag_order_skip_on_failure_and_parallelism(rt, admin):
    script(rt, "ok.py", "import time; time.sleep(0.2); print('ok')")
    script(rt, "bad.py", "raise SystemExit(3)")
    _, run = run_job(
        rt,
        admin,
        [
            T("a", "ok.py"),
            T("b", "ok.py", depends_on=["a"]),
            T("c", "bad.py", depends_on=["a"]),
            T("d", "ok.py", depends_on=["c"]),
            T("e", "ok.py", depends_on=["b"]),
        ],
    )
    st = {t["task_key"]: t["status"] for t in run["tasks"]}
    assert st == {"a": "SUCCESS", "b": "SUCCESS", "c": "FAILED", "d": "SKIPPED", "e": "SUCCESS"}
    assert run["status"] == "FAILED"
    t = {x["task_key"]: x for x in run["tasks"]}
    assert t["b"]["started_at"] >= t["a"]["ended_at"]


def test_independent_tasks_run_in_parallel(rt, admin):
    script(rt, "slow.py", "import time; time.sleep(1.5)")
    t0 = time.monotonic()
    _, run = run_job(rt, admin, [T("a", "slow.py"), T("b", "slow.py"), T("c", "slow.py")])
    assert run["status"] == "SUCCESS"
    assert time.monotonic() - t0 < 4.2  # sequential would be >= 4.5s + startup


def test_cycle_and_unknown_dependency_rejected(rt, admin):
    script(rt, "ok.py", "pass")
    with pytest.raises(BadRequest, match="cycle"):
        rt.jobs.create_job(admin, "j", [T("a", "ok.py", depends_on=["b"]), T("b", "ok.py", depends_on=["a"])])
    with pytest.raises(BadRequest, match="unknown"):
        rt.jobs.create_job(admin, "j", [T("a", "ok.py", depends_on=["zzz"])])
    with pytest.raises(BadRequest, match="itself"):
        rt.jobs.create_job(admin, "j", [T("a", "ok.py", depends_on=["a"])])
    with pytest.raises(BadRequest, match="Duplicate"):
        rt.jobs.create_job(admin, "j", [T("a", "ok.py"), T("a", "ok.py")])
    with pytest.raises(BadRequest):
        rt.jobs.create_job(admin, "j", [])


# ================================================================ retries / timeout / cancel
def test_retry_then_succeed(rt, admin, tmp_path):
    marker = (tmp_path / "marker").as_posix()
    script(
        rt,
        "flaky.py",
        f'''
import os, sys
m = r"{marker}"
if not os.path.exists(m):
    open(m, "w").write("x"); sys.exit(1)
print("second time lucky")
''',
    )
    _, run = run_job(rt, admin, [T("a", "flaky.py", max_retries=2, retry_delay_seconds=0)])
    assert run["status"] == "SUCCESS" and run["tasks"][0]["attempt"] == 2
    text = log(rt, admin, run, "a")
    assert "attempt 1" in text and "attempt 2" in text and "second time lucky" in text


def test_retries_exhausted(rt, admin):
    script(rt, "bad.py", "raise SystemExit(2)")
    _, run = run_job(rt, admin, [T("a", "bad.py", max_retries=1)])
    assert run["status"] == "FAILED" and run["tasks"][0]["attempt"] == 2


def test_timeout_kills_process(rt, admin):
    script(rt, "hang.py", "import time; print('start', flush=True); time.sleep(60)")
    t0 = time.monotonic()
    _, run = run_job(rt, admin, [T("a", "hang.py", timeout_seconds=1)])
    assert run["tasks"][0]["status"] == "TIMED_OUT" and run["status"] == "FAILED"
    assert time.monotonic() - t0 < 15
    assert "timed out" in log(rt, admin, run, "a")


def test_cancel_running_run(rt, admin):
    script(rt, "hang.py", "import time; time.sleep(60)")
    script(rt, "ok.py", "pass")
    job = rt.jobs.create_job(admin, "j", [T("a", "hang.py"), T("b", "ok.py", depends_on=["a"])])
    run = rt.jobs.run_now(admin, job["id"])
    for _ in range(100):
        if rt.jobs.get_run(admin, run["id"])["tasks"][0]["status"] == "RUNNING":
            break
        time.sleep(0.1)
    rt.jobs.cancel_run(admin, run["id"])
    done = rt.jobs.wait(run["id"], 20)
    assert done["status"] == "CANCELED"
    assert {t["task_key"]: t["status"] for t in done["tasks"]} == {"a": "CANCELED", "b": "CANCELED"}
    with pytest.raises(Conflict):
        rt.jobs.cancel_run(admin, run["id"])


def test_runs_over_the_limit_wait_and_start_in_order(rt, admin):
    script(rt, "nap.py", "import time; time.sleep(0.5)")
    job = rt.jobs.create_job(admin, "j", [T("a", "nap.py")], max_concurrent_runs=1)
    runs = [rt.jobs.run_now(admin, job["id"])["id"] for _ in range(3)]
    assert [rt.jobs._run(r)["status"] for r in runs[1:]] == ["PENDING", "PENDING"]
    rt.jobs.cancel_run(admin, runs[1])  # a waiting run can be canceled
    assert rt.jobs._run(runs[1])["status"] == "CANCELED"
    first, last = rt.jobs.wait(runs[0], 20), rt.jobs.wait(runs[2], 20)
    assert first["status"] == last["status"] == "SUCCESS"
    assert last["started_at"] >= first["ended_at"]


# ================================================================ validation / safety
def test_task_file_must_be_py_inside_workspace(rt, admin, tmp_path):
    (tmp_path / "evil.py").write_text("print('x')")
    for bad in ["../evil.py", "..\\evil.py", "/etc/passwd.py", "notes.txt", "", "missing.py"]:
        with pytest.raises((BadRequest, PermissionDenied)):
            rt.jobs.create_job(admin, "j", [T("a", bad)])


def test_script_deleted_after_creation_fails_fast(rt, admin):
    script(rt, "gone.py", "pass")
    job = rt.jobs.create_job(admin, "j", [T("a", "gone.py")])
    rt.workspace.fs.rm("gone.py")
    with pytest.raises(BadRequest, match="does not exist"):
        rt.jobs.run_now(admin, job["id"])


def test_job_runs_as_owner_and_enforces_catalog_privileges(rt, admin):
    rt.tables.write(admin, "main.default.secret", pl.DataFrame({"x": [1]}))
    script(
        rt,
        "Users/analyst/peek.py",
        'import litebricks as lb\nprint("user", lb.current_user())\nprint(lb.sql("SELECT * FROM main.default.secret"))',
    )
    u = make_user(rt, "analyst", ("CATALOG", "main", ["USE CATALOG"]), ("SCHEMA", "main.default", ["USE SCHEMA"]))
    job = rt.jobs.create_job(u, "peek", [T("a", "Users/analyst/peek.py")])
    run = rt.jobs.wait(rt.jobs.run_now(u, job["id"])["id"])
    assert run["status"] == "FAILED" and run["run_as"] == "analyst"
    text = rt.jobs.get_task_log(u, run["id"], "a")["text"]
    assert "user analyst" in text and "PermissionDenied" in text
    rt.catalog.grant(admin, "TABLE", "main.default.secret", "analyst", ["SELECT"])
    run = rt.jobs.wait(rt.jobs.run_now(u, job["id"])["id"])
    assert run["status"] == "SUCCESS"


def test_job_access_control(rt, admin):
    script(rt, "Users/alice/ok.py", "pass")
    a = make_user(rt, "alice")
    b = make_user(rt, "bob")
    job = rt.jobs.create_job(a, "mine", [T("a", "Users/alice/ok.py")])
    assert [j["id"] for j in rt.jobs.list_jobs(a)] == [job["id"]]
    assert rt.jobs.list_jobs(b) == []
    assert [j["id"] for j in rt.jobs.list_jobs(admin)] == [job["id"]]
    for fn in (
        lambda: rt.jobs.get_job(b, job["id"]),
        lambda: rt.jobs.run_now(b, job["id"]),
        lambda: rt.jobs.delete_job(b, job["id"]),
        lambda: rt.jobs.update_job(b, job["id"], name="x"),
    ):
        with pytest.raises(PermissionDenied):
            fn()


def test_log_path_traversal_rejected(rt, admin):
    script(rt, "ok.py", "pass")
    _, run = run_job(rt, admin, [T("a", "ok.py")])
    with pytest.raises(BadRequest):
        rt.jobs.get_task_log(admin, run["id"], "../../metastore")


def test_log_offset_tailing(rt, admin):
    script(rt, "ok.py", "print('hello')")
    _, run = run_job(rt, admin, [T("a", "ok.py")])
    first = rt.jobs.get_task_log(admin, run["id"], "a")
    again = rt.jobs.get_task_log(admin, run["id"], "a", offset=first["offset"])
    assert "hello" in first["text"] and again["text"] == ""


def test_update_and_delete_job(rt, admin):
    script(rt, "ok.py", "pass")
    script(rt, "two.py", "pass")
    job = rt.jobs.create_job(admin, "j", [T("a", "ok.py")])
    new = rt.jobs.update_job(admin, job["id"], name="renamed", tasks=[T("x", "two.py")], cron="0 * * * *")
    assert new["name"] == "renamed" and new["tasks"][0]["task_key"] == "x" and new["schedule"]["cron"] == "0 * * * *"
    run = rt.jobs.wait(rt.jobs.run_now(admin, job["id"])["id"])
    rt.jobs.delete_job(admin, job["id"])
    with pytest.raises(NotFound):
        rt.jobs.get_job(admin, job["id"])
    assert not (rt.settings.runs_dir / run["id"]).exists()
    if rt.settings.storage.remote:
        assert not rt.settings.storage.fs("runs").is_dir(run["id"])


# ================================================================ scheduler
def test_invalid_schedule_rejected(rt, admin):
    script(rt, "ok.py", "pass")
    for cron in ["* * * *", "61 * * * *", "nonsense", "* * * * * *"]:
        with pytest.raises(BadRequest):
            rt.jobs.create_job(admin, "j", [T("a", "ok.py")], cron=cron)
    with pytest.raises(BadRequest, match="timezone"):
        rt.jobs.create_job(admin, "j", [T("a", "ok.py")], cron="* * * * *", timezone_name="Mars/Base")


def test_scheduler_fires_once_per_slot_and_respects_pause_and_timezone(rt, admin):
    script(rt, "ok.py", "print('scheduled')")
    job = rt.jobs.create_job(admin, "nightly", [T("a", "ok.py")], cron="30 2 * * *", timezone_name="America/New_York")
    # 02:30 New York in January == 07:30 UTC
    just_after = datetime(2025, 1, 15, 7, 30, 20, tzinfo=UTC)
    assert rt.jobs.tick(datetime(2025, 1, 15, 2, 30, 20, tzinfo=UTC)) == []  # that is 21:30 NY, not due
    fired = rt.jobs.tick(just_after)
    assert len(fired) == 1
    rt.jobs.wait(fired[0])
    assert rt.jobs.tick(just_after) == []  # same slot never fires twice
    run = rt.jobs.get_run(admin, fired[0])
    assert run["trigger"] == "SCHEDULE" and run["scheduled_for"] == "2025-01-15T07:30:00+00:00"
    assert rt.jobs.tick(datetime(2025, 1, 15, 7, 45, tzinfo=UTC)) == []  # outside grace window
    rt.jobs.update_job(admin, job["id"], schedule_paused=True)
    assert rt.jobs.tick(datetime(2025, 1, 16, 7, 30, 5, tzinfo=UTC)) == []


def test_runs_left_by_a_version_without_the_queue_are_closed(rt, admin):
    script(rt, "ok.py", "pass")
    job = rt.jobs.create_job(admin, "j", [T("a", "ok.py")])
    rt.store.execute(
        "INSERT INTO job_runs(id, job_id, status, trigger, run_as, created_at) "
        "VALUES ('orphan', ?, 'RUNNING', 'MANUAL', 'admin', '2025-01-01T00:00:00+00:00')",
        (job["id"],),
    )
    rt.store.execute("INSERT INTO task_runs(run_id, task_key, status) VALUES ('orphan', 'a', 'RUNNING')")
    rt.jobs.queue.maintain()
    assert rt.jobs._run("orphan")["status"] == "FAILED"
    assert rt.jobs._run("orphan")["tasks"][0]["status"] == "FAILED"


# ================================================================ privilege-escalation guards
def test_user_cannot_run_files_outside_own_folder(rt, admin):
    script(rt, "shared/admin_tool.py", "pass")
    script(rt, "Users/bob/b.py", "pass")
    script(rt, "Users/alice/a.py", "pass")
    alice = make_user(rt, "alice")
    for path in ["shared/admin_tool.py", "Users/bob/b.py", "Users/x.py"]:
        with pytest.raises(PermissionDenied):
            rt.jobs.create_job(alice, "j", [T("a", path)])
    rt.jobs.create_job(alice, "ok", [T("a", "Users/alice/a.py")])
    # even an admin-owned job may not run a file a non-admin can edit
    with pytest.raises(PermissionDenied):
        rt.jobs.create_job(admin, "j", [T("a", "Users/bob/b.py")])


def test_ownership_rule_rechecked_at_run_time(rt, admin):
    script(rt, "Users/alice/a.py", "print('ran')")
    alice = make_user(rt, "alice")
    job = rt.jobs.create_job(alice, "j", [T("a", "Users/alice/a.py")])
    # tamper with the stored definition directly: run must still refuse
    rt.store.execute("UPDATE job_tasks SET file_path='Users/bob/evil.py' WHERE job_id=?", (job["id"],))
    script(rt, "Users/bob/evil.py", "print('pwned')")
    with pytest.raises(PermissionDenied):
        rt.jobs.run_now(alice, job["id"])


def test_next_run_is_shown_unless_paused(rt, admin):
    rt.workspace.write(admin, "a.py", "print(1)")
    j = rt.jobs.create_job(admin, "nightly", [T("a", "a.py")], cron="0 2 * * *", timezone_name="Asia/Ho_Chi_Minh")
    at = datetime.fromisoformat(j["next_run_at"])
    assert (at.hour, at.minute, at.utcoffset().total_seconds()) == (19, 0, 0)  # 02:00 in Vietnam, in UTC
    assert 0 < (at - datetime.now(UTC)).total_seconds() <= 24 * 3600
    assert rt.jobs.update_job(admin, j["id"], schedule_paused=True)["next_run_at"] is None
    assert rt.jobs.create_job(admin, "by hand", [T("a", "a.py")])["next_run_at"] is None
