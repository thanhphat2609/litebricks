"""Alerts for failed runs. The queue writes a row in ``alerts`` in the same transaction that ends the run
(``jobs/queue.py``), so none is lost. The owner sees it in the web app; if an admin has set a channel, it goes
there too.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from ..catalog.models import Principal
from ..catalog.store import utcnow
from ..errors import BadRequest, PermissionDenied
from . import values, webhook

if TYPE_CHECKING:
    from ..runtime import Runtime

log = logging.getLogger("litebricks.alerts")
KEY = "alert_channel"
TRIES = 5
WAIT_SECONDS = 60.0  # doubled after each try
TOO_OLD_SECONDS = 24 * 3600.0  # yesterday's news helps nobody
_UNSEEN = (
    "SELECT a.run_id, j.name AS job_name, r.ended_at FROM alerts a JOIN job_runs r ON r.id=a.run_id"
    " JOIN jobs j ON j.id=r.job_id"
)


def _admin(p: Principal) -> None:
    if not p.is_admin:
        raise PermissionDenied("Only admins can change where alerts go")


class Alerts:
    def __init__(self, rt: Runtime):
        self.rt = rt
        self.store = rt.store
        self.box = rt.connections.box

    # ================================================================== in the web app
    def unseen(self, p: Principal) -> list[dict]:
        """Failed runs of this person's jobs that they have not looked at."""
        marks = ",".join("?" * len(p.names))
        rows = self.store.query(
            f"{_UNSEEN} WHERE a.seen=0 AND j.owner IN ({marks}) ORDER BY a.created_at DESC LIMIT 100", tuple(p.names)
        )
        return [dict(r) for r in rows]

    def seen(self, p: Principal, run_id: str) -> None:
        marks = ",".join("?" * len(p.names))
        self.store.execute(
            "UPDATE alerts SET seen=1 WHERE run_id=? AND run_id IN (SELECT r.id FROM job_runs r"
            f" JOIN jobs j ON j.id=r.job_id WHERE j.owner IN ({marks}))",
            (run_id, *p.names),
        )

    # ================================================================== the channel
    def channel(self, p: Principal) -> dict:
        """Where alerts go. The address is never shown again: whoever has it can post there."""
        _admin(p)
        c = values.get(self.store, KEY)
        last = self.store.query_one("SELECT error FROM alerts WHERE error IS NOT NULL ORDER BY created_at DESC LIMIT 1")
        return {"host": c["host"] if c else None, "since": c["since"] if c else None, "error": last and last["error"]}

    def set_channel(self, p: Principal, url: str | None) -> dict:
        _admin(p)
        url = (url or "").strip()
        new = None
        if url:
            host = webhook.check(url)
            new = {"host": host, "url": self.box.encrypt(url), "since": utcnow(), "from": self.store.now()}
        values.put(self.store, KEY, new)
        self.store.execute("UPDATE alerts SET error=NULL")
        self.store.audit(p.name, "SET_ALERT_CHANNEL", None, detail={"host": new["host"] if new else None})
        return self.channel(p)

    def test(self, p: Principal) -> None:
        _admin(p)
        c = values.get(self.store, KEY)
        if not c:
            raise BadRequest("Save an address first")
        webhook.send(self.box.decrypt(c["url"]), "LiteBricks: this is a test. Failed job runs will be shown here.")

    def _text(self, run_id: str) -> str:
        """Names only. An error message can hold data, and the channel may have other readers than the job."""
        run = self.store.query_one(
            "SELECT j.name, j.owner FROM job_runs r JOIN jobs j ON j.id=r.job_id WHERE r.id=?", (run_id,)
        )
        failed = self.store.query(
            "SELECT task_key FROM task_runs WHERE run_id=? AND status IN ('FAILED','TIMED_OUT') ORDER BY task_key",
            (run_id,),
        )
        lines = [f"LiteBricks: job {run['name']} failed (owner {run['owner']})"]
        if failed:
            lines.append("Failed: " + ", ".join(r["task_key"] for r in failed))
        if self.rt.settings.public_url:
            lines.append(f"{self.rt.settings.public_url}/jobs/runs/{run_id}")
        return "\n".join(lines)

    def send_due(self) -> int:
        """Send what is waiting. Returns how many were sent."""
        c = values.get(self.store, KEY)
        if not c:
            return 0
        now, sent = self.store.now(), 0
        for r in self.store.query(
            "SELECT run_id, tries FROM alerts WHERE sent=0 AND tries<? AND next_at<=? AND created_at>=?"
            " ORDER BY created_at",
            (TRIES, now, max(c["from"], now - TOO_OLD_SECONDS)),
        ):
            # counted before it is sent: a crash in between must not send it for ever
            mine = self.store.execute(
                "UPDATE alerts SET tries=tries+1, next_at=? WHERE run_id=? AND tries=? AND sent=0",
                (now + WAIT_SECONDS * 2 ** r["tries"], r["run_id"], r["tries"]),
            )
            if not mine:
                continue
            try:
                webhook.send(self.box.decrypt(c["url"]), self._text(r["run_id"]))
                self.store.execute("UPDATE alerts SET sent=1, error=NULL WHERE run_id=?", (r["run_id"],))
                sent += 1
            except Exception as e:  # noqa: BLE001 - the next one may work
                log.warning("Alert for run %s was not sent: %s", r["run_id"], e)
                self.store.execute("UPDATE alerts SET error=? WHERE run_id=?", (str(e), r["run_id"]))
        return sent
