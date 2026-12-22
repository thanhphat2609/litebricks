"""The queue and its workers: waiting, dead workers, lost leases, limits, and real `litebricks worker` processes."""

import os
import signal
import subprocess
import sys
import time
from datetime import UTC

import pytest
from test_jobs import T, log, script

from litebricks.config import load_settings
from litebricks.errors import BadRequest
from litebricks.jobs.leases import MAX_LOST_WORKERS
from litebricks.jobs.worker import Worker
from litebricks.runtime import Runtime


@pytest.fixture
def qrt(rt):
    """A server that runs nothing itself (LITEBRICKS_EXECUTION=queue), with a short lease."""
    r = Runtime.open(rt.settings.home, storage_uri=rt.settings.storage_uri, execution="queue", lease_seconds=1.5)
    yield r
    r.close()


def job(rt, admin, *tasks, **kw):
    return rt.jobs.create_job(admin, "j", list(tasks), **kw)["id"]


def claim(rt, queues=("etl",), worker="w1"):
    return rt.jobs.queue.claim(worker, "host", list(queues))


def task(rt, rid, key="a"):
    return next(t for t in rt.jobs._run(rid)["tasks"] if t["task_key"] == key)


def expire(rt, rid):
    """Pretend the worker went silent long ago."""
    rt.store.execute("UPDATE task_runs SET heartbeat_at=1 WHERE run_id=? AND status='RUNNING'", (rid,))
    return rt.jobs.queue.maintain()


# ================================================================ routing and claiming
def test_tasks_wait_in_their_own_queue(qrt, admin):
    script(qrt, "ok.py", "pass")
    rid = qrt.jobs.run_now(admin, job(qrt, admin, T("a", "ok.py"), T("b", "ok.py", queue="heavy")))["id"]
    assert {t["task_key"]: (t["status"], t["queue"]) for t in qrt.jobs._run(rid)["tasks"]} == {
        "a": ("QUEUED", "etl"),
        "b": ("QUEUED", "heavy"),
    }
    waiting = {q["name"]: q["waiting"] for q in qrt.jobs.queue.status(["etl", "heavy"])["queues"]}
    assert waiting == {"etl": 1, "heavy": 1}
    assert claim(qrt, ["heavy"]).key == "b"
    assert claim(qrt, ["heavy"]) is None  # a worker never takes a task from another queue
    assert claim(qrt).key == "a"
    with pytest.raises(BadRequest, match="unknown queue 'gpu'"):
        job(qrt, admin, T("a", "ok.py", queue="gpu"))


def test_oldest_task_first_and_never_twice(qrt, admin):
    script(qrt, "ok.py", "pass")
    jid = job(qrt, admin, T("a", "ok.py"), max_concurrent_runs=50)
    rids = [qrt.jobs.run_now(admin, jid)["id"] for _ in range(5)]
    assert [claim(qrt).run["id"] for _ in range(5)] == rids
    assert claim(qrt) is None


def test_editing_a_job_does_not_change_a_waiting_run(qrt, admin):
    script(qrt, "old.py", "pass")
    script(qrt, "new.py", "pass")
    jid = job(qrt, admin, T("a", "old.py"))
    qrt.jobs.run_now(admin, jid)
    qrt.jobs.update_job(admin, jid, tasks=[T("z", "new.py")])
    c = claim(qrt)
    assert (c.key, c.task["file_path"]) == ("a", "old.py")


# ================================================================ dead workers and leases
def test_dead_worker_task_goes_back_and_late_result_is_ignored(qrt, admin):
    script(qrt, "ok.py", "pass")
    rid = qrt.jobs.run_now(admin, job(qrt, admin, T("a", "ok.py")))["id"]
    old = claim(qrt)
    assert expire(qrt, rid) == 1 and task(qrt, rid)["status"] == "QUEUED"
    new = claim(qrt, worker="w2")
    assert new.attempt == 1  # a dead worker does not use up a retry
    assert qrt.jobs.queue.heartbeat([old.lease, new.lease]) == {old.lease: "lost"}
    assert not qrt.jobs.queue.complete(old, "FAILED", 1, "late")  # the first worker comes back too late
    assert qrt.jobs.queue.complete(new, "SUCCESS", 0, None)
    assert qrt.jobs._run(rid)["status"] == "SUCCESS" and task(qrt, rid)["worker"] == "w2"


def test_task_that_keeps_killing_workers_fails(qrt, admin):
    script(qrt, "ok.py", "pass")
    rid = qrt.jobs.run_now(admin, job(qrt, admin, T("a", "ok.py")))["id"]
    for _ in range(MAX_LOST_WORKERS):
        assert claim(qrt)
        expire(qrt, rid)
    assert claim(qrt) is None
    assert qrt.jobs._run(rid)["status"] == "FAILED" and "worker died" in task(qrt, rid)["message"]


def test_cancel_reaches_a_worker_and_a_lost_one(qrt, admin):
    script(qrt, "ok.py", "pass")
    jid = job(qrt, admin, T("a", "ok.py"), T("b", "ok.py", depends_on=["a"]))
    rid = qrt.jobs.run_now(admin, jid)["id"]
    c = claim(qrt)
    qrt.jobs.cancel_run(admin, rid)
    assert (task(qrt, rid)["status"], task(qrt, rid, "b")["status"]) == ("RUNNING", "CANCELED")
    assert qrt.jobs.queue.check([c.lease]) == {c.lease: "canceled"}
    expire(qrt, rid)  # the worker died before it could react: canceled, not run again
    assert qrt.jobs._run(rid)["status"] == "CANCELED" and claim(qrt) is None


def test_stopping_server_puts_running_tasks_back(rt, admin):
    script(rt, "slow.py", "import time; print('go', flush=True); time.sleep(3)")
    rid = rt.jobs.run_now(admin, job(rt, admin, T("a", "slow.py")))["id"]
    deadline = time.monotonic() + 15
    while "go" not in rt.jobs.get_task_log(admin, rid, "a")["text"] and time.monotonic() < deadline:
        time.sleep(0.05)
    rt.close()
    assert task(rt, rid)["status"] == "QUEUED" and rt.jobs.queue.status(["etl"])["workers"] == []
    again = Runtime.open(rt.settings.home, storage_uri=rt.settings.storage_uri)  # the server starts again
    try:
        again.jobs.start(scheduler=False)
        done = again.jobs.wait(rid, 30)
        assert done["status"] == "SUCCESS" and done["tasks"][0]["attempt"] == 1
    finally:
        again.close()


def test_schedule_keeps_one_waiting_run(qrt, admin):
    from datetime import datetime

    script(qrt, "ok.py", "pass")
    job(qrt, admin, T("a", "ok.py"), cron="* * * * *")
    fired = [len(qrt.jobs.tick(datetime(2025, 1, 1, 0, m, 1, tzinfo=UTC))) for m in range(4)]
    assert fired == [1, 1, 0, 0]  # one runs, one waits, the rest are skipped


# ================================================================ limits
def test_limits_come_from_the_environment(tmp_path, monkeypatch):
    for k, v in {
        "LITEBRICKS_DUCKDB_MEMORY_LIMIT": "700MB",
        "LITEBRICKS_DUCKDB_THREADS": "3",
        "LITEBRICKS_QUEUES": "etl,team-x",
        "LITEBRICKS_EXECUTION": "queue",
    }.items():
        monkeypatch.setenv(k, v)
    s = load_settings(tmp_path)
    assert (s.duckdb_memory_limit, s.duckdb_threads, s.queues, s.execution) == ("700MB", 3, ("etl", "team-x"), "queue")
    for k, bad in {
        "LITEBRICKS_DUCKDB_MEMORY_LIMIT": "lots",
        "LITEBRICKS_DUCKDB_THREADS": "0",
        "LITEBRICKS_QUEUES": "Bad Name",
        "LITEBRICKS_EXECUTION": "cloud",
    }.items():
        with monkeypatch.context() as m:
            m.setenv(k, bad)
            with pytest.raises(ValueError, match=k):
                load_settings(tmp_path)


def test_task_processes_get_the_limits(rt, admin):
    script(
        rt,
        "limits.py",
        "import os, litebricks as lb\n"
        "print(lb.sql(\"SELECT current_setting('threads') AS t\")['t'][0], os.environ['POLARS_MAX_THREADS'])",
    )
    small = Runtime.open(rt.settings.home, storage_uri=rt.settings.storage_uri, duckdb_threads=1)
    try:
        run = small.jobs.wait(small.jobs.run_now(admin, job(small, admin, T("a", "limits.py")))["id"], 60)
        assert run["status"] == "SUCCESS" and "\n1 1\n" in log(small, admin, run, "a")
    finally:
        small.close()


def test_worker_runs_no_more_than_its_concurrency(qrt, admin):
    script(qrt, "nap.py", "import time; time.sleep(0.4)")
    jid = job(qrt, admin, T("a", "nap.py"), max_concurrent_runs=50)
    rids = [qrt.jobs.run_now(admin, jid)["id"] for _ in range(6)]
    w = Worker(qrt, ["etl"], 2)
    w.start()
    try:
        most = 0
        while any(qrt.jobs._run(r)["status"] == "RUNNING" for r in rids):
            most = max(most, qrt.store.query_one("SELECT COUNT(*) n FROM task_runs WHERE status='RUNNING'")["n"])
            time.sleep(0.05)
        assert most == 2 and all(qrt.jobs._run(r)["status"] == "SUCCESS" for r in rids)
    finally:
        w.stop()


# ================================================================ real worker processes
def start_worker(rt, name, *args):
    env = {**os.environ, "LITEBRICKS_LEASE_SECONDS": "1.5", "LITEBRICKS_WORKER_ID": name}
    if rt.settings.storage_uri:
        env["LITEBRICKS_STORAGE_URI"] = rt.settings.storage_uri
    p = subprocess.Popen(
        [sys.executable, "-m", "litebricks", "--home", str(rt.settings.home), "worker", *args],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    assert "LiteBricks worker" in p.stdout.readline()
    return p


def alive(pid):
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().rsplit(")", 1)[1].split()[0] != "Z"
    except FileNotFoundError:
        return False


@pytest.mark.skipif(os.name == "nt", reason="uses POSIX signals")
def test_fifty_runs_finish_although_a_worker_is_killed(qrt, admin, tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    script(
        qrt,
        "work.py",
        "import os, sys, time\nt = os.environ['LITEBRICKS_RUN_ID']\n"
        f"open(r'{out}/' + t + '.pid', 'w').write(str(os.getpid()))\ntime.sleep(0.3)\n"
        f"open(r'{out}/' + t + '.done', 'a').write('x')",
    )
    jid = job(qrt, admin, T("a", "work.py"), max_concurrent_runs=50)
    rids = [qrt.jobs.run_now(admin, jid)["id"] for _ in range(50)]
    victim, other = start_worker(qrt, "victim", "--concurrency", "3"), start_worker(qrt, "other", "--concurrency", "3")
    try:
        deadline = time.monotonic() + 40
        busy = "SELECT COUNT(*) n FROM task_runs WHERE worker='victim' AND status='RUNNING'"
        while (len(list(out.glob("*.done"))) < 5 or not qrt.store.query_one(busy)["n"]) and time.monotonic() < deadline:
            time.sleep(0.02)
        os.kill(victim.pid, signal.SIGKILL)
        victim.wait()
        runs = [qrt.jobs.wait(r, 60) for r in rids]
        assert [r["status"] for r in runs] == ["SUCCESS"] * 50
        assert len(list(out.glob("*.done"))) == 50
        assert qrt.store.query_one("SELECT SUM(lost_workers) n FROM task_runs")["n"] >= 1  # it did die in mid-task
        assert not any(alive(int(p.read_text())) for p in out.glob("*.pid"))  # no task outlived its worker
    finally:
        victim.kill()
        other.send_signal(signal.SIGTERM)
        assert other.wait(20) == 0
        assert "Stopping" in other.stdout.read()


def test_worker_command_rejects_bad_arguments(tmp_path, capsys):
    from litebricks.__main__ import main

    assert main(["--home", str(tmp_path), "worker", "--queue", "gpu"]) == 2
    assert "Unknown queue: gpu" in capsys.readouterr().err
    assert main(["--home", str(tmp_path), "worker", "--concurrency", "0"]) == 2
