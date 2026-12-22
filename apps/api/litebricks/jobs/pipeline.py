"""Pipeline definitions as YAML files in the workspace (the source of truth for a job).

    name: lakehouse_demo                  # required
    description: Bronze to gold
    schedule:                             # optional
      cron: "0 2 * * *"
      timezone: UTC
      paused: true
    max_concurrent_runs: 1
    timeout_seconds: 7200
    tasks:
      - key: bronze_orders                # required, letters/digits/_/-
        file: Users/admin/etl/bronze.py   # required, path in the workspace
        depends_on: []
        parameters: {day: "2024-01-01"}
        retries: 0
        retry_delay_seconds: 0
        timeout_seconds: 600
        queue: heavy                      # optional; default: etl

Unknown keys are rejected so a typo (``depend_on``) is an error instead of a silently ignored setting.
"""

from __future__ import annotations

import hashlib
from typing import Any

import yaml

from ..errors import BadRequest

_TOP = {"name", "description", "schedule", "max_concurrent_runs", "timeout_seconds", "tasks"}
_SCHEDULE = {"cron", "timezone", "paused"}
_TASK = {"key", "file", "depends_on", "parameters", "retries", "retry_delay_seconds", "timeout_seconds", "queue"}


def sha(text: str | bytes) -> str:
    """Short content hash used as the version of a YAML file or script."""
    data = text.encode("utf-8") if isinstance(text, str) else text
    return hashlib.sha256(data).hexdigest()[:12]


def _int(v: Any, where: str, lo: int = 0, hi: int | None = None) -> int:
    if isinstance(v, bool) or not isinstance(v, int):
        raise BadRequest(f"Pipeline YAML: {where} must be a whole number")
    if v < lo or (hi is not None and v > hi):
        raise BadRequest(f"Pipeline YAML: {where} must be between {lo} and {hi if hi is not None else 'unlimited'}")
    return v


def _unknown(d: dict, allowed: set[str], where: str) -> None:
    bad = sorted(str(k) for k in d if k not in allowed)
    if bad:
        raise BadRequest(f"Pipeline YAML: unknown key(s) {bad} in {where}; allowed: {sorted(allowed)}")


def parse_pipeline(text: str) -> dict:
    """Parse and validate YAML. Returns the keyword arguments for ``JobService.create_job`` (plus ``tasks``)."""
    try:
        doc = yaml.safe_load(text)
    except yaml.YAMLError as e:
        mark = getattr(e, "problem_mark", None)
        where = f" (line {mark.line + 1}, column {mark.column + 1})" if mark else ""
        raise BadRequest(f"Pipeline YAML is not valid YAML{where}: {getattr(e, 'problem', None) or e}") from None
    if not isinstance(doc, dict):
        raise BadRequest("Pipeline YAML must be a mapping with at least 'name' and 'tasks'")
    _unknown(doc, _TOP, "the top level")
    name = doc.get("name")
    if not isinstance(name, str) or not name.strip():
        raise BadRequest("Pipeline YAML: 'name' is required")
    desc = doc.get("description")
    if desc is not None and not isinstance(desc, str):
        raise BadRequest("Pipeline YAML: 'description' must be text")

    cron, tz, paused = None, "UTC", False
    sched = doc.get("schedule")
    if sched is not None:
        if not isinstance(sched, dict):
            raise BadRequest("Pipeline YAML: 'schedule' must be a mapping (cron, timezone, paused)")
        _unknown(sched, _SCHEDULE, "schedule")
        cron = sched.get("cron")
        if not isinstance(cron, str) or not cron.strip():
            raise BadRequest("Pipeline YAML: schedule.cron is required when 'schedule' is present")
        tz = sched.get("timezone", "UTC")
        paused = sched.get("paused", False)
        if not isinstance(tz, str) or not isinstance(paused, bool):
            raise BadRequest("Pipeline YAML: schedule.timezone must be text and schedule.paused true/false")

    mcr = _int(doc.get("max_concurrent_runs", 1), "max_concurrent_runs", 1, 50)
    timeout = doc.get("timeout_seconds")
    timeout = _int(timeout, "timeout_seconds", 1) if timeout is not None else None

    raw_tasks = doc.get("tasks")
    if not isinstance(raw_tasks, list) or not raw_tasks:
        raise BadRequest("Pipeline YAML: 'tasks' must be a non-empty list")
    tasks, seen = [], set()
    for i, t in enumerate(raw_tasks, 1):
        if not isinstance(t, dict):
            raise BadRequest(f"Pipeline YAML: task #{i} must be a mapping with 'key' and 'file'")
        _unknown(t, _TASK, f"task #{i}")
        key, file = t.get("key"), t.get("file")
        if not isinstance(key, str) or not key:
            raise BadRequest(f"Pipeline YAML: task #{i} needs a 'key'")
        if key in seen:
            raise BadRequest(f"Pipeline YAML: duplicate task key '{key}'")
        seen.add(key)
        if not isinstance(file, str) or not file:
            raise BadRequest(f"Pipeline YAML: task '{key}' needs a 'file' (a .py path in the workspace)")
        deps = t.get("depends_on") or []
        if not isinstance(deps, list) or not all(isinstance(d, str) for d in deps):
            raise BadRequest(f"Pipeline YAML: task '{key}': depends_on must be a list of task keys")
        params = t.get("parameters") or {}
        if not isinstance(params, dict):
            raise BadRequest(f"Pipeline YAML: task '{key}': parameters must be a mapping")
        tt = t.get("timeout_seconds")
        queue = t.get("queue")
        if queue is not None and not isinstance(queue, str):
            raise BadRequest(f"Pipeline YAML: task '{key}': queue must be a queue name")
        tasks.append(
            {
                "task_key": key,
                "file_path": file,
                "depends_on": deps,
                "parameters": params,
                "max_retries": _int(t.get("retries", 0), f"task '{key}' retries", 0, 10),
                "retry_delay_seconds": _int(t.get("retry_delay_seconds", 0), f"task '{key}' retry_delay_seconds", 0),
                "timeout_seconds": _int(tt, f"task '{key}' timeout_seconds", 1) if tt is not None else None,
                "queue": queue,
            }
        )
    return {
        "name": name.strip(),
        "description": desc,
        "cron": cron,
        "timezone_name": tz,
        "schedule_paused": paused,
        "max_concurrent_runs": mcr,
        "timeout_seconds": timeout,
        "tasks": tasks,
    }


def dump_pipeline(job: dict) -> str:
    """Render an existing job (the dict returned by ``JobService.get_job``) as pipeline YAML."""
    doc: dict[str, Any] = {"name": job["name"]}
    if job.get("description"):
        doc["description"] = job["description"]
    if job.get("schedule"):
        s = job["schedule"]
        doc["schedule"] = {"cron": s["cron"], "timezone": s["timezone"], "paused": bool(s["paused"])}
    if job.get("max_concurrent_runs", 1) != 1:
        doc["max_concurrent_runs"] = job["max_concurrent_runs"]
    if job.get("timeout_seconds"):
        doc["timeout_seconds"] = job["timeout_seconds"]
    doc["tasks"] = []
    for t in job["tasks"]:
        item: dict[str, Any] = {"key": t["task_key"], "file": t["file_path"]}
        if t["depends_on"]:
            item["depends_on"] = list(t["depends_on"])
        parameters = {**t["parameters"], **job.get("parameters", {})}  # YAML has parameters per task only
        if parameters:
            item["parameters"] = parameters
        if t["max_retries"]:
            item["retries"] = t["max_retries"]
        if t["retry_delay_seconds"]:
            item["retry_delay_seconds"] = t["retry_delay_seconds"]
        if t["timeout_seconds"]:
            item["timeout_seconds"] = t["timeout_seconds"]
        if t.get("queue") not in (None, "etl"):
            item["queue"] = t["queue"]
        doc["tasks"].append(item)
    return yaml.safe_dump(doc, sort_keys=False, allow_unicode=True, default_flow_style=False)
