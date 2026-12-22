"""The metastore in Postgres, and worker VMs that share only Postgres and the blob storage with the master.

Needs LITEBRICKS_TEST_POSTGRES (see conftest.py). It then also runs the rest of the suite on Postgres.
"""

import os
import signal
import subprocess
import sys
import threading
import time

import psycopg2
import pytest
from conftest import AZURE_ALL, POSTGRES
from test_jobs import T, script

from litebricks import backup
from litebricks.catalog.postgres import _ddl, _marks
from litebricks.config import load_settings
from litebricks.errors import BadRequest, Conflict
from litebricks.runtime import Runtime

needs_postgres = pytest.mark.skipif(not POSTGRES, reason="set LITEBRICKS_TEST_POSTGRES")


def test_sql_is_translated():
    assert _marks("SELECT 1 FROM t WHERE a=? AND b LIKE 'x?%' AND c % ? = 0") == (
        "SELECT 1 FROM t WHERE a=%s AND b LIKE 'x?%%' AND c %% %s = 0"
    )
    ddl = _ddl("CREATE TABLE IF NOT EXISTS task_runs (\n id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL, n INTEGER)")
    assert "rowid BIGINT GENERATED" in ddl and "id BIGINT GENERATED" in ddl
    assert "at DOUBLE PRECISION, n BIGINT)" in ddl


def test_the_address_is_checked_and_not_shown(tmp_path, monkeypatch):
    monkeypatch.setenv("LITEBRICKS_METASTORE_URL", "postgresql://u:pw-1@h/db")
    assert "pw-1" not in repr(load_settings(tmp_path))
    monkeypatch.setenv("LITEBRICKS_METASTORE_URL", "mysql://h/db")
    with pytest.raises(ValueError, match="postgresql://"):
        load_settings(tmp_path)


@needs_postgres
def test_one_writer_at_a_time(rt):
    rt.store.execute("INSERT INTO meta(key, value) VALUES ('n', '0')")

    def add():
        for _ in range(20):
            with rt.store.tx() as c:
                n = int(c.execute("SELECT value FROM meta WHERE key='n'").fetchone()["value"])
                c.execute("UPDATE meta SET value=? WHERE key='n'", (str(n + 1),))

    threads = [threading.Thread(target=add) for _ in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert rt.store.query_one("SELECT value FROM meta WHERE key='n'")["value"] == "120"
    assert not (rt.settings.home / "metastore.db").exists()


@needs_postgres
def test_a_failed_transaction_leaves_nothing_and_text_may_hold_a_zero_byte(rt):
    with pytest.raises(ZeroDivisionError), rt.store.tx() as c:
        c.execute("INSERT INTO meta(key, value) VALUES ('x', 'y')")
        _ = 1 / 0
    assert rt.store.query_one("SELECT 1 FROM meta WHERE key='x'") is None
    rt.store.execute("INSERT INTO meta(key, value) VALUES ('x', ?)", ("a\0b",))
    assert rt.store.query_one("SELECT value FROM meta WHERE key='x'")["value"] == "ab"


@needs_postgres
def test_goes_on_after_postgres_dropped_the_connections(rt):
    rt.store.query("SELECT 1 AS x")
    server = psycopg2.connect(rt.settings.metastore_url)
    server.autocommit = True
    end = "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=current_database() AND pid<>%s"
    server.cursor().execute(end, (server.info.backend_pid,))
    rt.store.execute("INSERT INTO meta(key, value) VALUES ('x', 'y')")  # a write first
    server.cursor().execute(end, (server.info.backend_pid,))
    assert rt.store.query_one("SELECT value FROM meta WHERE key='x'")["value"] == "y"
    server.close()


@needs_postgres
def test_silence_after_a_restart_of_postgres_does_not_mean_dead(rt, monkeypatch):
    rt.jobs.queue.register_worker("w", "vm-1", ["etl"], 1)
    rt.store.execute("UPDATE workers SET heartbeat_at=1")
    monkeypatch.setattr(rt.store.db, "up_since", lambda: time.time() - 5)
    rt.jobs.queue.maintain()
    assert rt.store.query("SELECT * FROM workers")
    monkeypatch.setattr(rt.store.db, "up_since", lambda: 0.0)
    rt.jobs.queue.maintain()
    assert not rt.store.query("SELECT * FROM workers")


@needs_postgres
def test_from_one_vm_to_postgres(tmp_path, monkeypatch):
    """A backup of a SQLite installation is restored into Postgres; a database in use is refused."""
    url = os.environ["LITEBRICKS_METASTORE_URL"]
    monkeypatch.delenv("LITEBRICKS_METASTORE_URL")
    old = Runtime.open(tmp_path / "old")
    old.catalog.create_user("ann")
    old.connections.box.encrypt("x")  # makes the key
    script(old, "Users/ann/a.py", "print(1)")
    p = old.principal("ann")
    old.jobs.create_job(p, "nightly", [T("a", "Users/ann/a.py")])
    file = backup.create(old.settings, tmp_path / "b")
    old.close()
    monkeypatch.setenv("LITEBRICKS_METASTORE_URL", url)
    key = tmp_path / "vm.key"
    key.write_text("another key")
    monkeypatch.setenv("LITEBRICKS_SECRET_KEY_FILE", str(key))
    with pytest.raises(BadRequest, match="not the key"):
        backup.restore(file, load_settings(tmp_path / "new", create=False))
    key.write_bytes((tmp_path / "old" / "secret.key").read_bytes())
    backup.restore(file, load_settings(tmp_path / "new", create=False))
    new = Runtime.open(tmp_path / "new")
    assert not (tmp_path / "new" / "metastore.db").exists()
    assert [j["name"] for j in new.jobs.list_jobs(new.principal("ann"))] == ["nightly"]
    new.close()
    with pytest.raises(BadRequest, match="in use"):
        backup.restore(file, load_settings(tmp_path / "again", create=False))
    assert not any((tmp_path / "again").iterdir())  # so that it can be tried again


# ================================================================ several VMs
def start_vm(rt, home, name, key):
    env = {
        **os.environ,
        "LITEBRICKS_VM": name,
        "LITEBRICKS_LEASE_SECONDS": "3",
        "LITEBRICKS_STORAGE_URI": rt.settings.storage_uri,
        "LITEBRICKS_SECRET_KEY_FILE": str(key),
    }
    cmd = [sys.executable, "-m", "litebricks", "--home", str(home), "worker", "--queue", "heavy"]
    p = subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    assert "LiteBricks worker" in p.stdout.readline()
    return p


def until(check, seconds=40):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if found := check():
            return found
        time.sleep(0.2)
    raise AssertionError("waited too long")


@needs_postgres
@pytest.mark.skipif(not AZURE_ALL, reason="the VMs share the blob storage: set LITEBRICKS_TEST_AZURE=all")
def test_a_job_moves_to_another_vm_when_its_vm_dies(rt, admin, tmp_path, monkeypatch):
    key = rt.settings.home / "secret.key"
    rt.connections.box.encrypt("x")  # makes the key
    monkeypatch.setattr(rt.jobs.queue, "lease_seconds", 3)
    script(
        rt,
        "Users/admin/slow.nb.py",
        "# %%\nimport time\nimport polars as pl\n"
        "for i in range(8):\n    print('second', i, flush=True)\n    time.sleep(1)\n"
        "df = pl.DataFrame({'n': [42]})\n\n"
        "# %% [sql]\n# CREATE OR REPLACE TABLE main.default.moved AS SELECT * FROM df\n",
    )
    vms = {n: start_vm(rt, tmp_path / n, n, key) for n in ("vm-a", "vm-b")}
    try:
        job = rt.jobs.create_job(admin, "slow", [T("t", "Users/admin/slow.nb.py", queue="heavy")])
        monkeypatch.setattr(rt.jobs, "ensure_workers", lambda: None)  # the master runs no tasks
        rid = rt.jobs.run_now(admin, job["id"])["id"]

        def log():
            return rt.jobs.get_task_log(admin, rid, "t")["text"]

        until(lambda: "second 2" in log())  # while it runs, on another machine
        first = rt.jobs.get_run(admin, rid)["tasks"][0]["host"]
        assert {m["name"] for m in rt.jobs.queue.status([])["machines"]} == set(vms)
        vms[first].send_signal(signal.SIGKILL)
        run = rt.jobs.wait(rid, 60)
        assert run["status"] == "SUCCESS", log()
        assert run["tasks"][0]["host"] == ({*vms} - {first}).pop()
        assert log().count("=== ") == 2 and log().count("second 7") == 1  # both attempts
        assert rt.sql.execute(admin, "SELECT n FROM main.default.moved").rows == [[42]]
        assert not list((rt.settings.home / "runs").glob("*/*.log"))
    finally:
        for p in vms.values():
            p.kill()
            p.wait()


@needs_postgres
def test_a_worker_without_the_key_makes_no_new_one(tmp_path):
    rt = Runtime.open(tmp_path / "home", secret_key_file=str(tmp_path / "none.key"))
    with pytest.raises(Conflict, match="does not exist"):
        rt.connections.box.encrypt("x")
    assert not (tmp_path / "none.key").exists()
    rt.close()
