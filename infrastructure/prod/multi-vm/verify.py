#!/usr/bin/env python3
"""Test of a master and two workers, for CI (stdlib only). It runs a job, kills the VM that runs it, and checks that the
other one finishes it. "Killing a VM" is killing all containers of one compose project.

  python verify.py --url https://localhost --token lbt_... --database-ip 10.0.0.4 --workers vm-a=project-a,vm-b=...
"""

from __future__ import annotations

import argparse
import json
import ssl
import subprocess
import time
import urllib.error
import urllib.request

FOLDER = "Users/admin/multi-vm"
SLOW = """# %% [sql] n
# SELECT 41 AS n

# %%
import time

import polars as pl

for i in range(25):
    print("second", i, flush=True)
    time.sleep(1)
answer = n.collect().with_columns(n=pl.col("n") + 1)

# %% [sql]
# CREATE OR REPLACE TABLE main.default.moved AS SELECT * FROM answer
"""
REACH = """# %%
import socket

for host, port in (("{ip}", 5432), ("169.254.169.254", 80)):
    try:
        socket.create_connection((host, port), timeout=4).close()
    except OSError as e:
        print("blocked", host, type(e).__name__)
    else:
        raise RuntimeError(f"a Python cell can reach {{host}}:{{port}}")
"""


class Api:
    def __init__(self, url: str, token: str):
        self.url, self.token = url.rstrip("/"), token
        self.tls = ssl.create_default_context()
        self.tls.check_hostname, self.tls.verify_mode = (
            False,
            ssl.CERT_NONE,
        )  # localhost: Caddy signs it itself

    def call(self, method: str, path: str, body: dict | None = None) -> dict:
        req = urllib.request.Request(
            self.url + path,
            method=method,
            data=json.dumps(body).encode() if body else None,
        )
        req.add_header("Authorization", f"Bearer {self.token}")
        req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=60, context=self.tls) as r:
                return json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            raise SystemExit(f"{method} {path} -> {e.code}: {e.read().decode()[:600]}") from None

    def job(self, name: str, source: str, queue: str) -> str:
        """Make a job of one notebook and start it."""
        path = f"{FOLDER}/{name}.nb.py"
        self.call("PUT", "/api/2.0/workspace/file", {"path": path, "content": source})
        task = {"task_key": "t", "file_path": path, "queue": queue}
        job = self.call("POST", "/api/2.1/jobs", {"name": name, "tasks": [task]})
        return self.call("POST", f"/api/2.1/jobs/{job['id']}/run-now", {})["id"]

    def run(self, run_id: str) -> dict:
        return self.call("GET", f"/api/2.1/jobs/runs/{run_id}")

    def log(self, run_id: str) -> str:
        return self.call("GET", f"/api/2.1/jobs/runs/{run_id}/tasks/t/log")["text"]


def wait(what: str, check, seconds: int = 120):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        if found := check():
            print(f"ok: {what}")
            return found
        time.sleep(1)
    raise SystemExit(f"FAILED: {what} (waited {seconds} s)")


def finished(api: Api, run_id: str) -> dict | None:
    run = api.run(run_id)
    return run if run["status"] not in ("PENDING", "RUNNING") else None


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", required=True)
    ap.add_argument("--token", required=True)
    ap.add_argument("--database-ip", required=True)
    ap.add_argument("--workers", required=True, help="name of the VM=compose project, ...")
    a = ap.parse_args()
    api, projects = (
        Api(a.url, a.token),
        dict(x.split("=") for x in a.workers.split(",")),
    )

    def machines() -> set[str]:
        return {m["name"] for m in api.call("GET", "/api/2.0/compute")["machines"]}

    wait("the master sees both worker VMs", lambda: set(projects) <= machines())

    reach = api.job("reach", REACH.format(ip=a.database_ip), "etl")
    run = wait("a job ran on a worker VM", lambda: finished(api, reach))
    print(api.log(reach))
    if run["status"] != "SUCCESS" or run["tasks"][0]["host"] not in projects:
        raise SystemExit(f"FAILED: {run}")

    slow = api.job("slow", SLOW, "heavy")
    wait(
        "the log can be read while the task runs on another VM",
        lambda: "second 3" in api.log(slow),
    )
    first = api.run(slow)["tasks"][0]["host"]
    ids = subprocess.run(
        [
            "docker",
            "ps",
            "-q",
            "--filter",
            f"label=com.docker.compose.project={projects[first]}",
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    subprocess.run(["docker", "kill", *ids], check=True, stdout=subprocess.DEVNULL)
    print(f"killed {first} ({len(ids)} containers)")
    run = wait("the other VM finished the job", lambda: finished(api, slow), 180)
    print(api.log(slow))
    second = run["tasks"][0]["host"]
    if run["status"] != "SUCCESS" or second == first or second not in projects:
        raise SystemExit(f"FAILED: it ran on {first}, then on {second}: {run['status']} {run['tasks'][0]['message']}")
    steps = [(s["host"], s["outcome"]) for s in api.call("GET", f"/api/2.0/routing/runs/{slow}")["steps"]]
    if steps != [(first, "LOST"), (second, "SUCCESS")]:
        raise SystemExit(f"FAILED: Admin > Routing shows {steps}")
    print("ok: Admin > Routing shows both VMs")
    if api.log(slow).count("=== ") < 2:
        raise SystemExit("FAILED: the log of the first attempt is gone")
    r = api.call(
        "POST",
        "/api/2.0/sql/statements",
        {"statement": "SELECT n FROM main.default.moved"},
    )
    if r["rows"] != [[42]]:
        raise SystemExit(f"FAILED: the table has {r['rows']}")
    wait("the dead VM is no longer listed", lambda: first not in machines())
    print("PASS")


if __name__ == "__main__":
    main()
