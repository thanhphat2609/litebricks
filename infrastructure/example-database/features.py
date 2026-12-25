"""The rest of the demo, after the job of verify.py: sharing, history, repair, routing, memory and the Admin pages."""

from __future__ import annotations

from collections.abc import Callable

from client import Api, Refused

UC = "/api/2.1/unity-catalog"
GROUP, GUEST = "demo_readers", "demo_guest"


def refused(api: Api, statement: str) -> bool:
    try:
        api.sql(statement)
    except Refused:
        return True
    return False


def sharing(admin: Api, api: Api, _: str) -> bool:
    """A group reads gold, and nothing else."""
    guest = admin.as_user(GUEST)
    gold, raw = "SELECT count(*) FROM demo.gold.daily_sales", "SELECT count(*) FROM demo.raw.orders"
    if GROUP not in {g["name"] for g in admin.call("GET", "/api/2.0/groups")["groups"]}:
        admin.call("POST", "/api/2.0/groups", {"name": GROUP})
    api.call("POST", f"{UC}/permissions/schema/demo.gold/share", {"principal": GROUP})
    before = refused(guest, gold)
    admin.call("POST", f"/api/2.0/groups/{GROUP}/members", {"member": GUEST})
    inside = not refused(guest, gold) and refused(guest, raw)
    admin.call("DELETE", f"/api/2.0/groups/{GROUP}/members/{GUEST}")
    return before and inside and refused(guest, gold)


def history(_: Api, api: Api, __: str) -> bool:
    """Read an old version, break the table, and go back."""
    table, count = "gold.revenue_by_country", "SELECT count(*) FROM gold.revenue_by_country"
    good = api.sql(count)["rows"]
    last = api.sql(f"DESCRIBE HISTORY {table}")["rows"][0][0]
    api.sql(f"DELETE FROM {table}")
    empty = api.sql(count)["rows"] == [[0]]
    old = api.sql(f"{count} VERSION AS OF {last}")["rows"]
    api.sql(f"RESTORE TABLE {table} TO VERSION AS OF {last}")
    return empty and old == good == api.sql(count)["rows"]


def repair(admin: Api, api: Api, job: str) -> bool:
    """One source is closed: its tasks fail, the owner is told, and a repair runs only those."""
    admin.sql("REVOKE USE CONNECTION ON CONNECTION erp_sqlserver FROM demo", "main")
    run = api.call("POST", f"/api/2.1/jobs/{job}/run-now", {"parameters": {}})["id"]
    first = api.wait_for_run(run)
    told = run in str(api.call("GET", "/api/2.0/attention")["failed_runs"])
    admin.sql("GRANT USE CONNECTION ON CONNECTION erp_sqlserver TO demo", "main")
    api.call("POST", f"/api/2.1/jobs/runs/{run}/repair")
    second = api.wait_for_run(run)
    before = {t["task_key"]: t["started_at"] for t in first["tasks"]}
    again = {t["task_key"] for t in second["tasks"] if t["started_at"] != before[t["task_key"]]}
    want = {"load_products", "clean_products", "gold_daily_sales", "gold_revenue_by_country"}
    return (first["status"], told, second["status"], again) == ("FAILED", True, "SUCCESS", want)


def routing(admin: Api, api: Api, job: str) -> bool:
    page = admin.call("GET", "/api/2.0/routing")
    queues = {q for m in page["machines"] for q in m["queues"]}
    print("     ", {m["name"]: m["tasks"] for m in page["machines"]})
    run = next(r for r in api.call("GET", f"/api/2.1/jobs/runs?job_id={job}&limit=1")["runs"])
    route = admin.call("GET", f"/api/2.0/routing/runs/{run['id']}")
    return {"etl", "heavy"} <= queues and {s["task_key"] for s in route["steps"]} == {
        t["task_key"] for t in route["tasks"]
    }


def compute(_: Api, api: Api, __: str) -> bool:
    page = api.call("GET", "/api/2.0/compute")
    return bool(page["machines"] and page["heaviest"]) and all(q["slots"] for q in page["queues"])


def admin_pages(admin: Api, api: Api, _: str) -> bool:
    """Query history, audit log, and a clean-up list. The list deletes nothing by itself."""
    queries = api.call("GET", "/api/2.0/sql/history")["queries"]
    events = {e["action"] for e in admin.call("GET", "/api/2.0/audit?limit=1000")["events"]}
    admin.call("POST", "/api/2.0/cleanup/look", {"keep_days": 90})
    return bool(queries) and {"CREATE_CONNECTION", "ADD_GROUP_MEMBER", "RESTORE_TABLE"} <= events


CHECKS: dict[str, Callable[[Api, Api, str], bool]] = {
    "share gold with a group": sharing,
    "history, time travel, restore": history,
    "a failed run, and its repair": repair,
    "Admin > Routing": routing,
    "Compute": compute,
    "history, audit, clean-up": admin_pages,
}


def check(admin: Api, api: Api, job: str) -> list[str]:
    print("7. the other features")
    failures = []
    for name, test in CHECKS.items():
        ok = test(admin, api, job)
        print(f"   {name:32} {'ok' if ok else 'FAILED'}")
        if not ok:
            failures.append(name)
    return failures
