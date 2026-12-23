"""The lists of jobs and runs: quick, and nobody's runs are hidden by those of others."""

import json

import pytest
from conftest import make_user


@pytest.fixture
def busy(rt):
    """Bob has 60 new runs; Ann has 3 older ones."""
    make_user(rt, "bob"), make_user(rt, "ann")
    for owner, count, day in (("bob", 60, "2026-06-01"), ("ann", 3, "2026-01-01")):
        rt.store.execute(
            "INSERT INTO jobs(id, name, owner, created_at, updated_at) VALUES (?,?,?,?,?)",
            (owner, owner, owner, day, day),
        )
        rt.store.execute(
            "INSERT INTO job_tasks(job_id, task_key, file_path, position) VALUES (?,'t','x.py',0)", (owner,)
        )
        for i in range(count):
            rt.store.execute(
                "INSERT INTO job_runs(id, job_id, status, trigger, run_as, created_at, definition)"
                " VALUES (?,?,?,'MANUAL',?,?,?)",
                (
                    f"{owner}{i}",
                    owner,
                    "RUNNING" if i == 0 else "SUCCESS",
                    owner,
                    f"{day}T00:00:{i:02d}",
                    json.dumps({"tasks": [{"task_key": "t"}]}),
                ),
            )


def test_everybody_sees_their_own_runs(rt, admin, busy):
    ann, bob = rt.principal("ann"), rt.principal("bob")
    assert [r["id"] for r in rt.jobs.list_runs(ann, None, 5)] == ["ann2", "ann1", "ann0"]
    assert {r["run_as"] for r in rt.jobs.list_runs(bob, None, 500)} == {"bob"}
    assert [r["id"] for r in rt.jobs.list_runs(admin, None, 2)] == ["bob59", "bob58"]
    assert [rt.jobs.count_active(p) for p in (ann, bob, admin)] == [1, 1, 2]
    assert [j["id"] for j in rt.jobs.list_jobs(ann)] == ["ann"]
    assert rt.jobs.list_jobs(ann)[0]["last_run"]["id"] == "ann2"


def test_lists_do_not_ask_the_database_for_each_run(rt, admin, busy, monkeypatch):
    asked, query = [], rt.store.query
    monkeypatch.setattr(rt.store, "query", lambda *a: asked.append(a) or query(*a))
    assert len(rt.jobs.list_runs(admin, None, 50)) == 50
    assert len(asked) == 1
