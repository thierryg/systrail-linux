"""Load average collector (``/proc/loadavg``)."""

from __future__ import annotations

import logging
from typing import List

from systrail.collectors.base import COLLECTORS, Collector
from systrail.core.model import Sample
from systrail.errors import CollectorError

log = logging.getLogger(__name__)

LOADAVG = "/proc/loadavg"


@COLLECTORS.register("load")
class LoadCollector(Collector):
    """Reports the 1, 5 and 15 minute run-queue load averages.

    ``/proc/loadavg`` looks like ``5.83 5.06 4.81 8/3620 2709795``: three load averages, the
    number of runnable / existing scheduling entities, and the last allocated PID. The runnable
    and total entity counts are attached as details of ``cpu.load1``.
    """

    name = "load"
    keys = ("cpu.load1", "cpu.load5", "cpu.load15")

    def available(self) -> bool:
        return self.fs.exists(LOADAVG)

    def _collect(self, now: float) -> List[Sample]:
        fields = self.fs.read_text(LOADAVG).split()
        if len(fields) < 3:
            raise CollectorError(self.name, f"malformed {LOADAVG}: {' '.join(fields)!r}")
        load1, load5, load15 = (float(value) for value in fields[:3])
        details = {}
        if len(fields) >= 4 and "/" in fields[3]:
            running, _, total = fields[3].partition("/")
            if running.isdigit() and total.isdigit():
                details = {"running": float(running), "entities": float(total)}
        return [
            self.sample("cpu.load1", load1, now, details),
            self.sample("cpu.load5", load5, now),
            self.sample("cpu.load15", load15, now),
        ]
