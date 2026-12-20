"""CPU collector: usage, I/O wait, steal, frequency, context switches and interrupts.

Sources:

* ``/proc/stat`` — cumulative jiffies per state for all CPUs (``cpu``) and each core
  (``cpu0``..), plus the ``ctxt`` and ``intr`` counters;
* ``/sys/devices/system/cpu/cpu*/cpufreq/scaling_cur_freq`` (kHz), falling back to the
  ``cpu MHz`` lines of ``/proc/cpuinfo`` when cpufreq is not available (many VMs).
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from systrail.collectors.base import COLLECTORS, Collector, CommandRunner, RateCounter, SysFS
from systrail.core.clock import Clock
from systrail.core.model import Sample
from systrail.errors import CollectorError

log = logging.getLogger(__name__)

PROC_STAT = "/proc/stat"
PROC_CPUINFO = "/proc/cpuinfo"
CPUFREQ_GLOB = "/sys/devices/system/cpu/cpu[0-9]*/cpufreq/scaling_cur_freq"

_CPU_LINE = re.compile(r"^cpu(\d*)$")
_CPUFREQ_INDEX = re.compile(r"/cpu(\d+)/cpufreq/")


@dataclass(frozen=True)
class CpuTimes:
    """Cumulative jiffies of one CPU line of ``/proc/stat``.

    ``guest`` and ``guest_nice`` are already accounted in ``user`` and ``nice`` by the kernel,
    so they are deliberately left out of :attr:`total` to avoid counting them twice.
    """

    user: int
    nice: int
    system: int
    idle: int
    iowait: int = 0
    irq: int = 0
    softirq: int = 0
    steal: int = 0

    @property
    def total(self) -> int:
        return (self.user + self.nice + self.system + self.idle + self.iowait + self.irq
                + self.softirq + self.steal)

    @classmethod
    def parse(cls, fields: List[str]) -> "CpuTimes":
        """Build from the numeric fields of a ``cpuN`` line (at least 4 are required)."""
        if len(fields) < 4:
            raise ValueError(f"expected at least 4 CPU time fields, got {len(fields)}")
        values = [int(value) for value in fields[:8]]
        return cls(*values)


@dataclass(frozen=True)
class CpuShares:
    """Shares (0..100 %) of the elapsed CPU time between two :class:`CpuTimes` readings."""

    usage: float
    iowait: float
    steal: float


def compute_shares(previous: CpuTimes, current: CpuTimes) -> Optional[CpuShares]:
    """Return the CPU shares between two readings, or None when no time elapsed.

    Usage is ``1 - (idle + iowait) / total``: time spent waiting for I/O is idle time from the
    CPU's point of view. Per-state deltas are clamped at zero because the per-CPU ``iowait``
    counter is known to go backwards on some kernels, and a counter reset (CPU hot-unplug)
    yields a negative total, which is treated as "no data".
    """
    total = current.total - previous.total
    if total <= 0:
        return None

    def delta(name: str) -> int:
        return max(0, getattr(current, name) - getattr(previous, name))

    idle = delta("idle") + delta("iowait")
    usage = 100.0 * (1.0 - min(idle, total) / total)
    return CpuShares(usage=_clamp(usage), iowait=_clamp(100.0 * delta("iowait") / total),
                     steal=_clamp(100.0 * delta("steal") / total))


def _clamp(value: float) -> float:
    return max(0.0, min(100.0, value))


def parse_proc_stat(text: str) -> Tuple[Dict[str, CpuTimes], Dict[str, int]]:
    """Parse ``/proc/stat`` into ``({"cpu": .., "cpu0": ..}, {"ctxt": .., "intr": ..})``.

    Raises:
        ValueError: when a CPU line or a counter is malformed.
    """
    cpus: Dict[str, CpuTimes] = {}
    counters: Dict[str, int] = {}
    for line in text.splitlines():
        parts = line.split()
        if not parts:
            continue
        head = parts[0]
        if _CPU_LINE.match(head):
            cpus[head] = CpuTimes.parse(parts[1:])
        elif head in ("ctxt", "intr") and len(parts) >= 2:
            counters[head] = int(parts[1])  # intr: the first number is the total
    return cpus, counters


@COLLECTORS.register("cpu")
class CpuCollector(Collector):
    """Computes CPU shares from ``/proc/stat`` deltas, plus frequency and event rates.

    The shares and rates need two readings: the first :meth:`collect` returns only the
    frequency. ``cpu.usage`` carries one detail per core (``cpu0``, ``cpu1``...), and
    ``cpu.frequency`` one detail per core whose frequency is known.
    """

    name = "cpu"
    keys = ("cpu.usage", "cpu.iowait", "cpu.steal", "cpu.frequency",
            "cpu.context_switches", "cpu.interrupts")

    def __init__(self, fs: Optional[SysFS] = None, runner: Optional[CommandRunner] = None,
                 clock: Optional[Clock] = None) -> None:
        super().__init__(fs, runner, clock)
        self._previous: Dict[str, CpuTimes] = {}
        self._rates = RateCounter()

    def available(self) -> bool:
        return self.fs.exists(PROC_STAT)

    def _collect(self, now: float) -> List[Sample]:
        cpus, counters = parse_proc_stat(self.fs.read_text(PROC_STAT))
        if "cpu" not in cpus:
            raise CollectorError(self.name, f"no aggregate 'cpu' line in {PROC_STAT}")
        samples: List[Sample] = []

        shares = {name: compute_shares(self._previous[name], times)
                  for name, times in cpus.items() if name in self._previous}
        self._previous = cpus
        overall = shares.get("cpu")
        if overall is not None:
            per_core = {name: s.usage for name, s in sorted(shares.items(), key=_core_order)
                        if name != "cpu" and s is not None}
            samples.append(self.sample("cpu.usage", overall.usage, now, per_core))
            samples.append(self.sample("cpu.iowait", overall.iowait, now))
            samples.append(self.sample("cpu.steal", overall.steal, now))

        for key, counter in (("cpu.context_switches", "ctxt"), ("cpu.interrupts", "intr")):
            if counter in counters:
                rate = self._rates.update(counter, counters[counter], now)
                if rate is not None:
                    samples.append(self.sample(key, rate, now))

        frequency = self._frequency()
        if frequency is not None:
            average, per_core_mhz = frequency
            samples.append(self.sample("cpu.frequency", average, now, per_core_mhz))
        return samples

    def _frequency(self) -> Optional[Tuple[float, Dict[str, float]]]:
        """Average current frequency in MHz and per-core values, or None when unknown."""
        per_core: Dict[str, float] = {}
        for path in self.fs.glob(CPUFREQ_GLOB):
            khz = self.fs.read_int(path)
            match = _CPUFREQ_INDEX.search(path)
            if khz is not None and khz > 0 and match:
                per_core[f"cpu{match.group(1)}"] = khz / 1000.0
        if not per_core:
            text = self.fs.read_optional(PROC_CPUINFO, "") or ""
            index = 0
            for line in text.splitlines():
                key, sep, value = line.partition(":")
                if sep and key.strip() == "cpu MHz":
                    try:
                        per_core[f"cpu{index}"] = float(value)
                    except ValueError:
                        log.debug("ignoring malformed cpuinfo line %r", line)
                    index += 1
        if not per_core:
            return None
        ordered = dict(sorted(per_core.items(), key=_core_order))
        return sum(ordered.values()) / len(ordered), ordered


def _core_order(item: Tuple[str, object]) -> Tuple[int, str]:
    """Sort key putting ``cpu2`` before ``cpu10`` (natural order)."""
    digits = item[0][3:]
    return (int(digits) if digits.isdigit() else -1, item[0])
