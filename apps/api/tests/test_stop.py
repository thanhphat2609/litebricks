"""Stopping a statement of the SQL editor."""

import threading
import time

import pytest

from litebricks.errors import BadRequest

LONG = "SELECT count(*) FROM range(10000000) a, range(1000000) b WHERE a.range + b.range = 3"


def start(rt, user, sql, stop_id="q1"):
    out = {}

    def work():
        try:
            out["result"] = rt.sql.execute(user, sql, stop_id=stop_id)
        except Exception as e:  # noqa: BLE001 - the test looks at it
            out["error"] = e

    t = threading.Thread(target=work, daemon=True)
    t.start()
    end = time.monotonic() + 10
    while (user.name, stop_id) not in rt.sql.stops._running and time.monotonic() < end:
        time.sleep(0.01)
    return t, out


@pytest.mark.parametrize("sql", [LONG, f"CREATE TABLE main.default.never AS {LONG}", f"{LONG}; SELECT 1"])
def test_stop_a_statement(rt, admin, sql):
    t, out = start(rt, admin, sql)
    time.sleep(0.3)
    assert rt.sql.stops.stop(admin.name, "q1")
    t.join(5)
    assert isinstance(out["error"], BadRequest) and str(out["error"]) == "Query stopped"
    assert rt.sql.execute(admin, "SHOW TABLES IN main.default").rows == []
    assert rt.sql.stops._running == {}
    assert "CANCELED" in [q["status"] for q in rt.catalog.list_query_history(admin, 10)]
    assert rt.sql.execute(admin, "SELECT 1 AS x").rows == [[1]]


def test_only_your_own(rt, admin):
    t, out = start(rt, admin, LONG)
    assert rt.sql.stops.stop("somebody", "q1")  # nothing of theirs is running
    time.sleep(0.2)
    assert t.is_alive() and not out
    assert rt.sql.stops.stop(admin.name, "q1")
    t.join(5)
    assert "error" in out


def test_every_statement_has_a_result(rt, admin):
    r = rt.sql.execute(admin, "SELECT 1 AS a; SELECT 2 AS b; SELECT 3 AS c").to_dict()
    assert r["rows"] == [[3]] and [e["rows"] for e in r["earlier"]] == [[[1]], [[2]]]
    assert all(e["earlier"] == [] for e in r["earlier"])
