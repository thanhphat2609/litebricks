"""A small client of the REST API for verify.py and features.py (stdlib only)."""

from __future__ import annotations

import json
import ssl
import time
import urllib.error
import urllib.request


class Refused(SystemExit):
    """The server said no. Nobody has to catch it: the text ends the script."""


class Api:
    def __init__(self, url: str, token: str, insecure: bool = False):
        self.url, self.token, self.insecure = url.rstrip("/"), token, insecure
        self.tls = ssl._create_unverified_context() if insecure else None  # noqa: S323 - only for CI

    def as_user(self, name: str) -> Api:
        """The same server for another user, who is created when missing. Only an admin can do this."""
        if name not in {x["name"] for x in self.call("GET", "/api/2.0/principals")["principals"]}:
            self.call("POST", "/api/2.0/users", {"name": name})
        body = {"user": name, "comment": "verify.py", "lifetime_seconds": 3600}
        return Api(self.url, self.call("POST", "/api/2.0/tokens", body)["token"], self.insecure)

    def call(self, method: str, path: str, body=None, raw: bytes | None = None, params: str = ""):
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        req = urllib.request.Request(f"{self.url}{path}{params}", data=data, method=method)
        req.add_header("Authorization", f"Bearer {self.token}")
        if body is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=300, context=self.tls) as r:
                text = r.read().decode()
                return json.loads(text) if text else {}
        except urllib.error.HTTPError as e:
            raise Refused(f"{method} {path} -> HTTP {e.code}: {e.read().decode()[:600]}") from None
        except urllib.error.URLError as e:
            raise SystemExit(f"cannot reach {self.url}: {e.reason}. Is LiteBricks running?") from None

    def sql(self, statement: str, catalog: str = "demo"):
        return self.call("POST", "/api/2.0/sql/statements", {"statement": statement, "catalog": catalog})

    def wait_for_run(self, run_id: str) -> dict:
        for _ in range(900):
            run = self.call("GET", f"/api/2.1/jobs/runs/{run_id}")
            if run["status"] not in ("PENDING", "RUNNING"):
                break
            time.sleep(1)
        return run


def run_open_notebook(api: Api, path: str) -> bool:
    """Open one notebook and press "Run all"."""
    cells = api.call("GET", f"/api/2.0/notebooks?path={path}")["cells"]
    body = [{"id": str(i), **{k: c[k] for k in ("kind", "source", "name", "connection")}} for i, c in enumerate(cells)]
    state = api.call("POST", "/api/2.0/notebooks/run", {"path": path, "cells": body})
    for _ in range(240):
        if not any(c["status"] in ("QUEUED", "RUNNING") for c in state["cells"]):
            break
        time.sleep(0.5)
        state = api.call("GET", f"/api/2.0/notebooks/state?path={path}")
    for c in state["cells"]:
        print(f"   cell {c['id']}  {c['status']}")
        if c["status"] != "SUCCESS":
            print(json.dumps(c["outputs"], indent=2)[-2500:])
    api.call("POST", "/api/2.0/notebooks/restart", {"path": path})
    return all(c["status"] == "SUCCESS" for c in state["cells"])
