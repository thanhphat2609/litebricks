"""Alerts for failed runs, and the clean-up that asks first."""

import http.server
import json
import threading
import time

import pytest
from conftest import make_user

from litebricks.errors import BadRequest, Conflict, PermissionDenied
from litebricks.upkeep import webhook

OLD = "2020-01-01T00:00:00+00:00"


@pytest.fixture
def alerts(rt):
    return rt.upkeep.alerts


@pytest.fixture
def sent(monkeypatch):
    out = []
    monkeypatch.setattr(webhook, "send", lambda url, text: out.append((url, text)))
    return out


def a_job(rt, p, code, name="nightly"):
    path = f"Users/{p.name}/{name}.py"
    rt.workspace.write(p, path, code)
    return rt.jobs.create_job(p, name, [{"task_key": "load", "file_path": path}])


def a_run(rt, p, job):
    run = rt.jobs.run_now(p, job["id"])
    return rt.jobs.wait(run["id"], 40)


# ================================================================ alerts
def test_a_failed_run_alerts_its_owner_and_the_channel(rt, admin, alerts, sent):
    alerts.set_channel(admin, "https://hooks.slack.com/services/T0/B0/secret")
    job = a_job(rt, admin, "raise SystemExit('the password is 1234')")
    run = a_run(rt, admin, job)
    assert run["status"] == "FAILED"
    assert [a["run_id"] for a in alerts.unseen(admin)] == [run["id"]]
    assert alerts.unseen(make_user(rt, "bob")) == []

    assert alerts.send_due() == 1 and alerts.send_due() == 0  # once
    url, text = sent[0]
    assert url.endswith("/secret") and "job nightly failed" in text and "load" in text
    assert "1234" not in text  # an error can hold data

    alerts.seen(rt.principal("bob"), run["id"])  # not theirs
    assert alerts.unseen(admin)
    alerts.seen(admin, run["id"])
    assert alerts.unseen(admin) == []


def test_a_repair_that_works_takes_the_alert_back(rt, admin, alerts):
    job = a_job(rt, admin, "raise SystemExit(1)")
    run = a_run(rt, admin, job)
    rt.workspace.write(admin, "Users/admin/nightly.py", "print('fine')")
    rt.jobs.repair_run(admin, run["id"])
    assert rt.jobs.wait(run["id"], 40)["status"] == "SUCCESS"
    assert alerts.unseen(admin) == []


def test_a_channel_that_does_not_answer_is_tried_again(rt, admin, alerts, monkeypatch):
    def broken(url, text):
        raise BadRequest("hooks.slack.com answered with error 500")

    a_run(rt, admin, a_job(rt, admin, "raise SystemExit(1)", "before"))
    time.sleep(1.1)
    alerts.set_channel(admin, "https://hooks.slack.com/x")
    monkeypatch.setattr(webhook, "send", broken)
    a_run(rt, admin, a_job(rt, admin, "raise SystemExit(1)"))
    assert alerts.send_due() == 0
    assert "error 500" in alerts.channel(admin)["error"]
    tries = {r["tries"] for r in rt.store.query("SELECT tries FROM alerts")}
    assert tries == {0, 1}  # what failed before the channel was set is not sent
    rt.store.execute("UPDATE alerts SET next_at=0")
    out = []
    monkeypatch.setattr(webhook, "send", lambda url, text: out.append(text))
    assert alerts.send_due() == 1 and "nightly" in out[0]


def test_the_address_is_a_secret_of_admins(rt, admin, alerts):
    bob = make_user(rt, "bob")
    for call in (lambda: alerts.channel(bob), lambda: alerts.set_channel(bob, "https://x.y"), lambda: alerts.test(bob)):
        with pytest.raises(PermissionDenied):
            call()
    for bad in ("http://hooks.slack.com/x", "ftp://x", "https://", "https://me:pw@host/x", "nonsense"):
        with pytest.raises(BadRequest):
            alerts.set_channel(admin, bad)
    shown = alerts.set_channel(admin, "https://hooks.slack.com/services/very-secret")
    assert shown["host"] == "hooks.slack.com" and "very-secret" not in json.dumps(shown)
    assert not any("very-secret" in r["value"] for r in rt.store.query("SELECT value FROM meta"))
    assert alerts.set_channel(admin, "")["host"] is None


def test_what_goes_over_the_wire(monkeypatch):
    assert webhook.body("discord.com", "hi") == {"content": "hi"}
    assert webhook.body("hooks.slack.com", "hi") == {"text": "hi"}
    assert (
        webhook.body("prod-1.westeurope.logic.azure.com", "hi")["attachments"][0]["content"]["type"] == "AdaptiveCard"
    )
    got = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            got.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(302 if self.path == "/moved" else 200)
            self.send_header("Location", "/ok")
            self.end_headers()

        def log_message(self, *_):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(webhook, "check", lambda url: "127.0.0.1")
    base = f"http://127.0.0.1:{server.server_port}"
    webhook.send(f"{base}/ok", "hello")
    with pytest.raises(BadRequest, match="error 302"):  # it must not be led somewhere else
        webhook.send(f"{base}/moved", "hello")
    server.shutdown()
    server.server_close()
    assert got == [{"text": "hello"}] * 2
    with pytest.raises(BadRequest) as e:
        webhook.send(f"{base}/secret-path", "hello")
    assert "secret-path" not in str(e.value)


# ================================================================ clean-up
@pytest.fixture
def old_things(rt, admin):
    """A job with 23 old runs and one new one, an old query, and a table with an old version."""
    job = a_job(rt, admin, "print('x')")
    now = rt.store.query_one("SELECT created_at FROM jobs")["created_at"]
    for i in range(24):
        at = now if i == 23 else f"2020-01-{i + 1:02d}T00:00:00+00:00"
        rt.store.execute(
            "INSERT INTO job_runs(id, job_id, status, trigger, run_as, created_at, ended_at) VALUES (?,?,?,?,?,?,?)",
            (f"run{i:02d}", job["id"], "SUCCESS", "MANUAL", "admin", at, at),
        )
        folder = rt.settings.runs_dir / f"run{i:02d}"
        folder.mkdir()
        (folder / "load.log").write_text("log")
    rt.sql.execute(admin, "SELECT 1")
    rt.store.execute("UPDATE query_history SET started_at=?", (OLD,))
    return job


def finish(rt, admin):
    end = time.monotonic() + 30
    while (r := rt.upkeep.cleanup.state(admin)["request"])["status"] == "RUNNING" and time.monotonic() < end:
        time.sleep(0.05)
    return r


def runs(rt):
    return {r["id"] for r in rt.store.query("SELECT id FROM job_runs")}


def test_nothing_is_deleted_before_a_yes(rt, admin, old_things):
    clean = rt.upkeep.cleanup
    clean.daily()
    request = clean.state(admin)["request"]
    assert request["status"] == "WAITING"
    assert request["found"]["runs"] == 4 and request["found"]["queries"] == 1  # 20 runs of each job stay
    clean.daily()  # the same day: the same list
    assert clean.state(admin)["request"]["id"] == request["id"]
    assert len(runs(rt)) == 24

    clean.approve(admin, request["id"], runs=True, queries=False, tables=[])
    r = finish(rt, admin)
    assert (r["status"], r["approved_by"], r["result"]["runs"]) == ("DONE", "admin", 4)
    assert runs(rt) == {f"run{i:02d}" for i in range(4, 24)}
    assert not (rt.settings.runs_dir / "run00").exists() and (rt.settings.runs_dir / "run04").exists()
    assert rt.store.query_one("SELECT COUNT(*) n FROM query_history WHERE started_at=?", (OLD,))["n"] == 1  # not chosen
    assert rt.store.query_one("SELECT 1 FROM audit_log WHERE action='APPROVE_CLEAN_UP'")
    with pytest.raises(Conflict):  # one yes is for one list
        clean.approve(admin, request["id"], runs=False, queries=True, tables=[])


def test_a_table_is_cleaned_only_when_it_is_on_the_list(rt, admin, monkeypatch):
    clean = rt.upkeep.cleanup
    for name in ("one", "two"):
        rt.sql.execute(admin, f"CREATE TABLE main.default.{name} AS SELECT 1 AS a")
        rt.sql.execute(admin, f"CREATE OR REPLACE TABLE main.default.{name} AS SELECT 2 AS a")
    assert clean.look()["found"]["tables"] == []  # all files are younger than seven days
    monkeypatch.setattr(rt.tables, "old_files", lambda name, hours: 3 if name.endswith("one") else 0)
    cleaned = []
    monkeypatch.setattr(rt.tables, "vacuum", lambda p, name, hours: cleaned.append((name, hours)) or {"files": 3})
    request = clean.look()
    assert [t["name"] for t in request["found"]["tables"]] == ["main.default.one"]
    with pytest.raises(BadRequest, match="Not on the list"):
        clean.approve(admin, request["id"], False, False, ["main.default.two"])
    clean.approve(admin, request["id"], False, False, ["main.default.one"])
    assert finish(rt, admin)["result"]["files"] == 3
    assert cleaned == [("main.default.one", 169)]  # never younger than what was on the list


def test_later_other_people_and_a_new_list(rt, admin, old_things):
    clean, bob = rt.upkeep.cleanup, make_user(rt, "bob")
    for call in (lambda: clean.state(bob), lambda: clean.ask(bob), lambda: clean.approve(bob, "x", True, True, [])):
        with pytest.raises(PermissionDenied):
            call()
    first = clean.ask(admin)["request"]
    assert clean.later(admin, first["id"])["request"]["status"] == "LATER"
    rt.store.execute("UPDATE cleanups SET found_time=found_time-?", (2 * 24 * 3600,))
    clean.daily()
    assert clean.state(admin)["request"]["id"] == first["id"]  # "not now" holds for a week
    second = clean.ask(admin, keep_days=30)
    assert second["keep_days"] == 30 and second["request"]["status"] == "WAITING"
    with pytest.raises(Conflict, match="has changed"):
        clean.approve(admin, first["id"], True, False, [])
    with pytest.raises(BadRequest):
        clean.ask(admin, keep_days=1)
