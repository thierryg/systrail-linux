"""System collector: processes, threads, zombies, file handles and uptime (``/proc``)."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from systrail.collectors.base import COLLECTORS, Collector
from systrail.core.model import Sample
from systrail.errors import CollectorError

log = logging.getLogger(__name__)

PROC = "/proc"
LOADAVG = "/proc/loadavg"
FILE_NR = "/proc/sys/fs/file-nr"
FILE_MAX = "/proc/sys/fs/file-max"
UPTIME = "/proc/uptime"


@dataclass(frozen=True)
class ProcessScan:
    """Result of one walk over ``/proc/<pid>``."""

    processes: int
    zombies: int
    threads: int


def parse_stat_state(text: str) -> Tuple[str, int]:
    """Return ``(state, num_threads)`` from a ``/proc/<pid>/stat`` line.

    The command name (2nd field) is in parentheses and may contain spaces and parentheses
    itself (``(my (weird) cmd)``), so the fields are split after the *last* ``)``.

    Raises:
        ValueError: when the line does not have the expected layout.
    """
    end = text.rfind(")")
    if end < 0:
        raise ValueError("no command name in stat line")
    fields = text[end + 1:].split()
    # After the comm: state(3) ppid(4) ... num_threads(20) -> indexes 0 and 17.
    if len(fields) < 18:
        raise ValueError(f"stat line too short ({len(fields)} fields after comm)")
    return fields[0], int(fields[17])


@COLLECTORS.register("system")
class SystemCollector(Collector):
    """Reports process, thread and zombie counts, file handle usage and uptime.

    The process scan reads every ``/proc/<pid>/stat``; processes exiting during the scan are
    silently skipped. The thread count comes from the total of scheduling entities in
    ``/proc/loadavg`` (one per thread), falling back to the sum of ``num_threads``.
    """

    name = "system"
    keys = ("system.processes", "system.threads", "system.zombies",
            "system.file_descriptors", "system.uptime")

    def available(self) -> bool:
        return self.fs.isdir(PROC)

    def scan_processes(self) -> ProcessScan:
        """Count processes, zombies and threads by walking ``/proc``."""
        processes = zombies = threads = 0
        for entry in self.fs.listdir(PROC):
            if not entry.isdigit():
                continue
            text = self.fs.read_optional(f"{PROC}/{entry}/stat")
            if text is None:
                continue  # the process exited between listdir() and open()
            try:
                state, num_threads = parse_stat_state(text)
            except ValueError as exc:
                log.debug("ignoring malformed /proc/%s/stat: %s", entry, exc)
                continue
            processes += 1
            threads += num_threads
            if state == "Z":
                zombies += 1
        return ProcessScan(processes, zombies, threads)

    def _threads_from_loadavg(self) -> Optional[int]:
        fields = (self.fs.read_optional(LOADAVG) or "").split()
        if len(fields) >= 4 and "/" in fields[3]:
            total = fields[3].partition("/")[2]
            if total.isdigit():
                return int(total)
        return None

    def _file_descriptors(self) -> Optional[Tuple[float, Dict[str, float]]]:
        fields = (self.fs.read_optional(FILE_NR) or "").split()
        if len(fields) < 3:
            return None
        allocated, free, maximum = (int(value) for value in fields[:3])
        file_max = self.fs.read_int(FILE_MAX, maximum) or maximum
        if file_max <= 0:
            return None
        in_use = max(0, allocated - free)  # "free" is always 0 since Linux 2.6
        return 100.0 * in_use / file_max, {"allocated": float(in_use), "max": float(file_max)}

    def _collect(self, now: float) -> List[Sample]:
        samples: List[Sample] = []
        scan = self.scan_processes()
        if scan.processes == 0:
            raise CollectorError(self.name, f"no process found in {PROC}")
        samples.append(self.sample("system.processes", scan.processes, now))
        threads = self._threads_from_loadavg()
        samples.append(self.sample("system.threads", threads if threads is not None
                                   else scan.threads, now))
        samples.append(self.sample("system.zombies", scan.zombies, now))
        fds = self._file_descriptors()
        if fds is not None:
            samples.append(self.sample("system.file_descriptors", fds[0], now, fds[1]))
        uptime = (self.fs.read_optional(UPTIME) or "").split()
        if uptime:
            samples.append(self.sample("system.uptime", float(uptime[0]), now))
        return samples
