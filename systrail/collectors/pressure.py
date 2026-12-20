"""Pressure Stall Information collector (``/proc/pressure/{cpu,memory,io}``, Linux >= 4.20)."""

from __future__ import annotations

import logging
from typing import Dict, List, Optional

from systrail.collectors.base import COLLECTORS, Collector
from systrail.core.model import Sample
from systrail.errors import CollectorError

log = logging.getLogger(__name__)

PRESSURE_DIR = "/proc/pressure"
#: metric key -> PSI resource file name.
RESOURCES = (("pressure.cpu", "cpu"), ("pressure.memory", "memory"), ("pressure.io", "io"))


def parse_psi(text: str) -> Dict[str, Dict[str, float]]:
    """Parse a PSI file into ``{"some": {"avg10": .., "avg60": .., ...}, "full": {...}}``.

    Raises:
        ValueError: when a line is not in the ``kind key=value ...`` format.
    """
    result: Dict[str, Dict[str, float]] = {}
    for line in text.splitlines():
        parts = line.split()
        if not parts:
            continue
        values: Dict[str, float] = {}
        for item in parts[1:]:
            key, sep, value = item.partition("=")
            if not sep:
                raise ValueError(f"malformed PSI field {item!r}")
            values[key] = float(value)
        result[parts[0]] = values
    return result


@COLLECTORS.register("pressure")
class PressureCollector(Collector):
    """Reports the ``some avg10`` PSI value of CPU, memory and I/O.

    ``some`` is the share of wall time during which at least one task was stalled on the
    resource; ``avg10`` is its 10 second moving average, already in percent. The 60 s and 300 s
    averages and the ``full`` line are attached as details. On kernels booted with ``psi=0``
    the files exist but reading them fails with ``EOPNOTSUPP``: the collector is then reported
    as unavailable.
    """

    name = "pressure"
    keys = tuple(key for key, _ in RESOURCES)

    def available(self) -> bool:
        return self.fs.read_optional(f"{PRESSURE_DIR}/cpu") is not None or \
            self.fs.read_optional(f"{PRESSURE_DIR}/memory") is not None

    def _collect(self, now: float) -> List[Sample]:
        samples: List[Sample] = []
        for key, resource in RESOURCES:
            text: Optional[str] = self.fs.read_optional(f"{PRESSURE_DIR}/{resource}")
            if text is None:
                continue  # resource not supported (e.g. old kernel without io PSI)
            psi = parse_psi(text)
            some = psi.get("some")
            if some is None or "avg10" not in some:
                raise CollectorError(self.name, f"no 'some avg10' in {PRESSURE_DIR}/{resource}")
            details = {f"some_{k}": v for k, v in some.items() if k.startswith("avg")}
            details.update({f"full_{k}": v for k, v in psi.get("full", {}).items()
                            if k.startswith("avg")})
            samples.append(self.sample(key, some["avg10"], now, details))
        return samples
