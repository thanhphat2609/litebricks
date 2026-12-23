"""Runs the alerts and the daily look for old things, in threads of the server: neither may slow down the queue."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import TYPE_CHECKING

from .alerts import Alerts
from .cleanup import Cleanup

if TYPE_CHECKING:
    from ..runtime import Runtime

log = logging.getLogger("litebricks.upkeep")
ALERT_SECONDS = 5.0
LOOK_SECONDS = 3600.0
FIRST_LOOK_SECONDS = 120.0  # not while the server starts


class Upkeep:
    def __init__(self, rt: Runtime):
        self.alerts = Alerts(rt)
        self.cleanup = Cleanup(rt)
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []

    def start(self) -> None:
        if self._threads:
            return
        self._stop.clear()
        self.cleanup.start()
        for name, work, first, every in (
            ("lb-alerts", self.alerts.send_due, ALERT_SECONDS, ALERT_SECONDS),
            ("lb-look", self.cleanup.daily, FIRST_LOOK_SECONDS, LOOK_SECONDS),
        ):
            t = threading.Thread(target=self._loop, args=(work, first, every), name=name, daemon=True)
            t.start()
            self._threads.append(t)

    def _loop(self, work: Callable, first: float, every: float) -> None:
        wait = first
        while not self._stop.wait(wait):
            wait = every
            try:
                work()
            except Exception:  # noqa: BLE001
                log.exception("Upkeep failed; trying again later")

    def stop(self) -> None:
        self._stop.set()
        self.cleanup.stop()
        for t in self._threads:
            t.join(timeout=15)
        self._threads = []
