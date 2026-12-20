"""Disk I/O collector (``/proc/diskstats``): throughput, IOPS and busy time of physical disks."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Dict, List, Optional

from systrail.collectors.base import COLLECTORS, Collector, CommandRunner, RateCounter, SysFS
from systrail.core.clock import Clock
from systrail.core.model import Sample
from systrail.errors import CollectorError

log = logging.getLogger(__name__)

DISKSTATS = "/proc/diskstats"
SYS_BLOCK = "/sys/block"
#: ``/proc/diskstats`` sectors are always 512 bytes, whatever the device's sector size.
SECTOR_SIZE = 512
#: Virtual or stacked block devices: counting them would count the same I/O twice (dm, md)
#: or report I/O that never reaches a disk (loop, ram, zram).
VIRTUAL_DEVICE = re.compile(r"^(loop|ram|zram|dm-|md|nbd|fd)\d*")


@dataclass(frozen=True)
class DiskCounters:
    """Cumulative counters of one ``/proc/diskstats`` line."""

    reads: int
    sectors_read: int
    writes: int
    sectors_written: int
    io_ticks_ms: int

    @classmethod
    def parse(cls, fields: List[str]) -> "DiskCounters":
        """Build from the fields following the device name (at least 10 are required)."""
        if len(fields) < 10:
            raise ValueError(f"expected at least 10 diskstats fields, got {len(fields)}")
        numbers = [int(value) for value in fields[:10]]
        return cls(reads=numbers[0], sectors_read=numbers[2], writes=numbers[4],
                   sectors_written=numbers[6], io_ticks_ms=numbers[9])


def parse_diskstats(text: str) -> Dict[str, DiskCounters]:
    """Parse ``/proc/diskstats`` into ``{device: counters}`` for every listed device.

    Raises:
        ValueError: on a line with too few or non-numeric fields.
    """
    devices: Dict[str, DiskCounters] = {}
    for line in text.splitlines():
        parts = line.split()
        if not parts:
            continue
        if len(parts) < 14:
            raise ValueError(f"malformed diskstats line {line.strip()!r}")
        devices[parts[2]] = DiskCounters.parse(parts[3:])
    return devices


@COLLECTORS.register("disk")
class DiskCollector(Collector):
    """Reports read/write throughput, IOPS and busy time over the physical disks.

    A device is a physical disk when ``/sys/block/<name>`` exists (partitions only exist as
    ``/sys/block/<disk>/<partition>``) and its name is not a virtual device (loop, ram, zram,
    device-mapper, md RAID, nbd). Throughput, IOPS are summed over the disks; busy time is the
    maximum over the disks of the share of wall time with I/O in flight. Every metric carries a
    per-disk breakdown in its details. Rates need two readings.
    """

    name = "disk"
    keys = ("disk.read", "disk.write", "disk.iops", "disk.busy")

    def __init__(self, fs: Optional[SysFS] = None, runner: Optional[CommandRunner] = None,
                 clock: Optional[Clock] = None) -> None:
        super().__init__(fs, runner, clock)
        self._rates = RateCounter()

    def available(self) -> bool:
        return self.fs.exists(DISKSTATS)

    def is_physical(self, device: str) -> bool:
        """Whether ``device`` is a whole physical disk (see the class documentation)."""
        if VIRTUAL_DEVICE.match(device):
            return False
        return self.fs.isdir(f"{SYS_BLOCK}/{device}")

    def _collect(self, now: float) -> List[Sample]:
        try:
            stats = parse_diskstats(self.fs.read_text(DISKSTATS))
        except ValueError as exc:
            raise CollectorError(self.name, f"{DISKSTATS}: {exc}") from exc
        disks = {name: counters for name, counters in stats.items() if self.is_physical(name)}
        self._forget_missing(disks)

        per_key: Dict[str, Dict[str, float]] = {key: {} for key in self.keys}
        for disk, counters in disks.items():
            read = self._rates.update(f"{disk} read", counters.sectors_read * SECTOR_SIZE, now)
            write = self._rates.update(f"{disk} write", counters.sectors_written * SECTOR_SIZE,
                                       now)
            ops = self._rates.update(f"{disk} ops", counters.reads + counters.writes, now)
            ticks = self._rates.update(f"{disk} ticks", counters.io_ticks_ms, now)
            if read is not None:
                per_key["disk.read"][disk] = read
            if write is not None:
                per_key["disk.write"][disk] = write
            if ops is not None:
                per_key["disk.iops"][disk] = ops
            if ticks is not None:
                # io_ticks is in milliseconds: ms per second / 10 = percent of the interval.
                per_key["disk.busy"][disk] = min(100.0, ticks / 10.0)

        samples: List[Sample] = []
        for key in self.keys:
            details = per_key[key]
            if not details:
                continue  # first reading (or no physical disk): no rate yet
            value = max(details.values()) if key == "disk.busy" else sum(details.values())
            samples.append(self.sample(key, value, now, details))
        return samples

    def _forget_missing(self, disks: Dict[str, DiskCounters]) -> None:
        """Drop the counters of removed disks so that a re-plugged disk starts fresh."""
        for name in self._rates.names():
            if name.partition(" ")[0] not in disks:
                self._rates.forget(name)
