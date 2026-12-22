"""Checks a job before it is saved: files, task graph, parameters and schedule."""

from __future__ import annotations

import re
from zoneinfo import ZoneInfo

from croniter import croniter

from ..errors import BadRequest, PermissionDenied
from ..notebooks.format import is_notebook

_KEY_RE = re.compile(r"^[A-Za-z0-9_\-]{1,64}$")


class JobChecks:
    def _norm_task(self, raw: dict, position: int, owner: str) -> dict:
        key = str(raw.get("task_key", "")).strip()
        if not _KEY_RE.match(key):
            raise BadRequest(f"Invalid task_key '{key}': use letters, digits, '_' or '-' (max 64)")
        path = self.check_script(str(raw.get("file_path", "")), must_exist=True, owner=owner)
        params = raw.get("parameters") or {}
        deps = raw.get("depends_on") or []
        if not isinstance(params, dict):
            raise BadRequest(f"Task '{key}': parameters must be an object")
        if not isinstance(deps, list) or not all(isinstance(d, str) for d in deps):
            raise BadRequest(f"Task '{key}': depends_on must be a list of task keys")
        retries = int(raw.get("max_retries") or 0)
        delay = int(raw.get("retry_delay_seconds") or 0)
        timeout = raw.get("timeout_seconds")
        if not 0 <= retries <= 10 or delay < 0:
            raise BadRequest(f"Task '{key}': max_retries must be 0-10 and retry_delay_seconds >= 0")
        if timeout is not None and int(timeout) <= 0:
            raise BadRequest(f"Task '{key}': timeout_seconds must be positive")
        queue = str(raw.get("queue") or self.settings.default_queue)
        if queue not in self.settings.queues:
            raise BadRequest(f"Task '{key}': unknown queue '{queue}'; choose one of {', '.join(self.settings.queues)}")
        return {
            "task_key": key,
            "file_path": path,
            "parameters": params,
            "depends_on": list(dict.fromkeys(deps)),
            "max_retries": retries,
            "retry_delay_seconds": delay,
            "timeout_seconds": int(timeout) if timeout is not None else None,
            "position": position,
            "queue": queue,
        }

    def _check_owner_path(self, owner: str, rel: str) -> None:
        """Scripts run with the owner's privileges, so only the owner may be able to edit them.

        Users/<x>/... may only be run by x; anything else only by admins (who alone can write there).
        """
        parts = rel.split("/")
        if len(parts) >= 3 and parts[0] == "Users":
            if parts[1] != owner:
                raise PermissionDenied(f"A job owned by '{owner}' cannot run files from 'Users/{parts[1]}/'")
        elif not self.rt.catalog.get_principal(owner).is_admin:
            raise PermissionDenied(f"Jobs owned by '{owner}' can only run files from 'Users/{owner}/'")

    def check_script(self, file_path: str, must_exist: bool, owner: str) -> str:
        rel = file_path.replace("\\", "/").strip().lstrip("/")
        if not rel or not rel.lower().endswith(".py"):
            raise BadRequest(f"Task file must be a .py file in the workspace (got '{file_path}')")
        if any(seg == ".." for seg in rel.split("/")):
            raise PermissionDenied(f"Task file '{file_path}' is outside the workspace")
        self._check_owner_path(owner, rel)
        # a script uses the litebricks library, so it runs next to the storage key
        trusted = self.settings.sandbox == "process" or self.rt.catalog.get_principal(owner).is_admin
        if not is_notebook(rel) and not trusted:
            raise PermissionDenied(f"'{rel}': on this server only admins can run .py files. Use a notebook")
        if must_exist and not self.rt.workspace.fs.is_file(rel):
            raise BadRequest(f"Task file '{rel}' does not exist in the workspace")
        return rel

    @staticmethod
    def _validate_dag(tasks: list[dict]) -> None:
        keys = [t["task_key"] for t in tasks]
        if not keys:
            raise BadRequest("A job needs at least one task")
        if len(set(keys)) != len(keys):
            raise BadRequest("Duplicate task_key")
        for t in tasks:
            for d in t["depends_on"]:
                if d not in keys:
                    raise BadRequest(f"Task '{t['task_key']}' depends on unknown task '{d}'")
                if d == t["task_key"]:
                    raise BadRequest(f"Task '{d}' cannot depend on itself")
        indeg = {t["task_key"]: len(t["depends_on"]) for t in tasks}
        children: dict[str, list[str]] = {k: [] for k in keys}
        for t in tasks:
            for d in t["depends_on"]:
                children[d].append(t["task_key"])
        ready, seen = [k for k, n in indeg.items() if n == 0], 0
        while ready:
            k = ready.pop()
            seen += 1
            for c in children[k]:
                indeg[c] -= 1
                if indeg[c] == 0:
                    ready.append(c)
        if seen != len(keys):
            raise BadRequest("Task dependencies contain a cycle")

    @staticmethod
    def _validate_parameters(parameters: dict | None) -> None:
        if parameters is not None and not isinstance(parameters, dict):
            raise BadRequest("parameters must be an object")
        for name in parameters or {}:
            if not re.fullmatch(r"[A-Za-z_]\w{0,63}", str(name)):
                raise BadRequest(
                    f"Invalid parameter name '{name}': use letters, digits and '_', starting with a letter"
                )

    @staticmethod
    def _validate_schedule(cron: str | None, tz: str) -> None:
        if cron is None:
            return
        if not croniter.is_valid(cron) or len(cron.split()) != 5:
            raise BadRequest(f"Invalid cron expression '{cron}' (use 5 fields: min hour day month weekday)")
        try:
            ZoneInfo(tz)
        except Exception:
            raise BadRequest(f"Unknown timezone '{tz}'") from None
