"""Memory collector (``/proc/meminfo``): RAM usage, available memory, swap and dirty pages."""

from __future__ import annotations

import logging
from typing import Dict, List

from systrail.collectors.base import COLLECTORS, Collector
from systrail.core.model import Sample
from systrail.errors import CollectorError

log = logging.getLogger(__name__)

MEMINFO = "/proc/meminfo"


def parse_meminfo(text: str) -> Dict[str, int]:
    """Parse ``/proc/meminfo`` into bytes (``kB`` values are multiplied by 1024).

    Lines that do not parse are skipped: new kernels keep adding fields and an unexpected
    format in one of them must not break the whole collector.
    """
    values: Dict[str, int] = {}
    for line in text.splitlines():
        name, sep, rest = line.partition(":")
        if not sep:
            continue
        parts = rest.split()
        if not parts:
            continue
        try:
            number = int(parts[0])
        except ValueError:
            log.debug("ignoring malformed meminfo line %r", line)
            continue
        if len(parts) > 1 and parts[1].lower() == "kb":
            number *= 1024
        values[name.strip()] = number
    return values


def available_bytes(info: Dict[str, int]) -> int:
    """Memory available for new workloads.

    ``MemAvailable`` exists since Linux 3.14. Older kernels get the classic approximation
    ``MemFree + Buffers + Cached + SReclaimable``.
    """
    if "MemAvailable" in info:
        return info["MemAvailable"]
    return (info.get("MemFree", 0) + info.get("Buffers", 0) + info.get("Cached", 0)
            + info.get("SReclaimable", 0))


@COLLECTORS.register("memory")
class MemoryCollector(Collector):
    """Reports RAM usage (``MemTotal - MemAvailable``), available bytes, swap usage and Dirty.

    Swap usage is 0 % on machines without swap (``SwapTotal`` = 0) rather than missing, so that
    a configured swap indicator keeps a meaningful value.
    """

    name = "memory"
    keys = ("memory.usage", "memory.available", "memory.swap", "memory.dirty")

    def available(self) -> bool:
        return self.fs.exists(MEMINFO)

    def _collect(self, now: float) -> List[Sample]:
        info = parse_meminfo(self.fs.read_text(MEMINFO))
        total = info.get("MemTotal", 0)
        if total <= 0:
            raise CollectorError(self.name, f"no valid MemTotal in {MEMINFO}")
        available = min(available_bytes(info), total)
        used = total - available
        usage_details = {"total": float(total), "used": float(used),
                         "available": float(available)}
        for name, label in (("Buffers", "buffers"), ("Cached", "cached"), ("Shmem", "shared")):
            if name in info:
                usage_details[label] = float(info[name])

        swap_total = info.get("SwapTotal", 0)
        swap_used = max(0, swap_total - info.get("SwapFree", 0))
        swap_percent = 100.0 * swap_used / swap_total if swap_total > 0 else 0.0

        samples = [
            self.sample("memory.usage", 100.0 * used / total, now, usage_details),
            self.sample("memory.available", available, now),
            self.sample("memory.swap", swap_percent, now,
                        {"total": float(swap_total), "used": float(swap_used)}),
        ]
        if "Dirty" in info:
            samples.append(self.sample("memory.dirty", info["Dirty"], now,
                                       {"writeback": float(info.get("Writeback", 0))}))
        return samples
