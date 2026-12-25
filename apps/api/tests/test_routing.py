"""Admin > Routing: which worker took which task, also when the task moved."""

from conftest import make_user
from fastapi.testclient import TestClient
from test_jobs import T, script
from test_queue import expire, job, qrt  # noqa: F401 - qrt is a fixture

from litebricks.api.app import create_app


def work(rt, vm, queues=("etl",), places=2):
    """A worker on this VM, by its id."""
    rt.jobs.queue.register_worker(f"{vm}-1", vm, list(queues), places)
    return f"{vm}-1"


def take(rt, vm, queue="etl"):
    return rt.jobs.queue.claim(f"{vm}-1", vm, [queue])


def machines(rt, days=1):
    return {m["name"]: m for m in rt.jobs.queue.routing(["etl", "heavy"], days)["machines"]}


def steps(rt, rid):
    return [(s["task_key"], s["host"], s["outcome"]) for s in rt.jobs.queue.route(rid)["steps"]]


def test_tasks_are_counted_for_the_machine_that_took_them(qrt, admin):  # noqa: F811
    script(qrt, "ok.py", "pass")
    work(qrt, "vm-a"), work(qrt, "vm-b", ("etl", "heavy")), work(qrt, "vm-c")
    tasks = [T(k, "ok.py") for k in "abc"] + [T("h", "ok.py", queue="heavy"), T("z", "ok.py", depends_on=["a"])]
    rid = qrt.jobs.run_now(admin, job(qrt, admin, *tasks))["id"]
    a, b, c, h = take(qrt, "vm-a"), take(qrt, "vm-b"), take(qrt, "vm-a"), take(qrt, "vm-b", "heavy")

    now = qrt.jobs.queue.routing(["etl", "heavy"], 1)
    assert {w["host"]: [t["task_key"] for t in w["tasks"]] for w in now["workers"]} == {
        "vm-a": ["a", "c"],
        "vm-b": ["b", "h"],
        "vm-c": [],
    }
    assert [(s["task_key"], s["busy"], s["places"]) for s in qrt.jobs.queue.route(rid)["steps"]] == [
        ("a", 1, 2),
        ("b", 1, 2),
        ("c", 2, 2),
        ("h", 2, 2),
    ]
    for claimed, status in ((a, "FAILED"), (b, "SUCCESS"), (c, "SUCCESS"), (h, "SUCCESS")):
        assert qrt.jobs.queue.complete(claimed, status, 0, None)
    m = machines(qrt)
    assert {k: (v["tasks"], v["failed"], v["queues"]) for k, v in m.items()} == {
        "vm-a": (2, 1, {"etl": 2}),
        "vm-b": (2, 0, {"etl": 1, "heavy": 1}),
        "vm-c": (0, 0, {}),
    }
    assert m["vm-a"]["mean_wait_seconds"] >= 0 and m["vm-c"]["mean_wait_seconds"] is None
    route = qrt.jobs.queue.route(rid)
    assert {t["task_key"]: t["status"] for t in route["tasks"]}["z"] == "SKIPPED"  # no worker ever took it
    assert route["status"] == "FAILED" and len(route["steps"]) == 4
    [run] = qrt.jobs.queue.routing(["etl", "heavy"], 1)["runs"]
    assert (run["id"], run["machines"], run["moved"]) == (rid, {"vm-a": 2, "vm-b": 2}, 0)


def test_a_task_that_moves_shows_both_machines(qrt, admin):  # noqa: F811
    script(qrt, "ok.py", "pass")
    work(qrt, "vm-a"), work(qrt, "vm-b")
    rid = qrt.jobs.run_now(admin, job(qrt, admin, T("a", "ok.py", max_retries=1)))["id"]
    dead = take(qrt, "vm-a")
    expire(qrt, rid)  # vm-a dies
    stopped = take(qrt, "vm-b")
    qrt.jobs.queue.release(stopped)  # vm-b is updated
    assert qrt.jobs.queue.complete(take(qrt, "vm-b"), "FAILED", 1, "Exited with code 1")
    assert not qrt.jobs.queue.complete(dead, "SUCCESS", 0, None)  # too late: it changes nothing
    assert qrt.jobs.queue.complete(take(qrt, "vm-b"), "SUCCESS", 0, None)
    assert steps(qrt, rid) == [
        ("a", "vm-a", "LOST"),
        ("a", "vm-b", "RETURNED"),
        ("a", "vm-b", "FAILED"),
        ("a", "vm-b", "SUCCESS"),
    ]
    assert qrt.jobs.queue.routing(["etl"], 1)["runs"][0]["moved"] == 2
    qrt.jobs.queue.unregister_worker("vm-a-1")
    m = machines(qrt)
    assert (m["vm-a"]["online"], m["vm-a"]["moved"], m["vm-b"]["online"]) == (False, 1, True)

    qrt.store.execute("UPDATE task_routes SET ready_at=ready_at-200000, taken_at=taken_at-200000 WHERE host='vm-a'")
    assert "vm-a" not in machines(qrt) and "vm-a" in machines(qrt, days=7)


def test_a_repair_adds_steps_and_an_old_run_takes_them_along(qrt, admin):  # noqa: F811
    script(qrt, "ok.py", "pass")
    work(qrt, "vm-a")
    rid = qrt.jobs.run_now(admin, job(qrt, admin, T("a", "ok.py")))["id"]
    qrt.jobs.queue.complete(take(qrt, "vm-a"), "FAILED", 1, None)
    qrt.jobs.repair_run(admin, rid)
    qrt.jobs.queue.complete(take(qrt, "vm-a"), "SUCCESS", 0, None)
    assert [s[2] for s in steps(qrt, rid)] == ["FAILED", "SUCCESS"]
    assert qrt.jobs.forget_run(rid, "2999-01-01")
    assert qrt.store.query_one("SELECT COUNT(*) n FROM task_routes")["n"] == 0


def test_only_admins_see_it(rt, admin):
    make_user(rt, "ann")
    script(rt, "ok.py", "pass")
    run = rt.jobs.wait(rt.jobs.run_now(admin, job(rt, admin, T("a", "ok.py")))["id"], 30)
    app = TestClient(create_app(rt))
    head = {name: {"Authorization": f"Bearer {rt.catalog.create_token(admin, name)}"} for name in ("admin", "ann")}
    for url in ("/api/2.0/routing", f"/api/2.0/routing/runs/{run['id']}"):
        assert app.get(url, headers=head["ann"]).status_code == 403
        assert app.get(url, headers=head["admin"]).status_code == 200
    answer = app.get("/api/2.0/routing?days=7", headers=head["admin"]).json()
    assert answer["master"] == rt.settings.vm and answer["machines"][0]["tasks"] == 1
    assert "interactive" not in {q["name"] for q in answer["queues"]}
    assert app.get("/api/2.0/routing/runs/none", headers=head["admin"]).status_code == 404
