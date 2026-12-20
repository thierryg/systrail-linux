"""Energy collector: RAPL CPU and platform power, best-estimate system power and energy.

Sources:

* **RAPL** (Running Average Power Limit) through the powercap framework:
  ``/sys/class/powercap/intel-rapl:N`` (``name`` = ``package-N`` or ``psys``) and its
  sub-domains ``intel-rapl:N:M`` (``core``, ``uncore``, ``dram``). AMD Zen CPUs expose the
  same ``intel-rapl`` interface. Some Intel CPUs also expose the package through MMIO
  (``intel-rapl-mmio:N``): it duplicates the MSR domain of the same name and is only used
  when the MSR one cannot be read. Power is the rate of the cumulative ``energy_uj`` counter;
  when it wraps around, ``max_energy_range_uj`` is added instead of dropping the interval.
* **Battery** discharge power (:class:`systrail.collectors.power.BatteryReader`).
* **GPU** power (:class:`systrail.collectors.gpu.GpuReader`, shared with the GPU collector
  so that ``nvidia-smi`` runs once per poll).

Since Linux 5.10 (PLATYPUS side channel, CVE-2020-8694), ``energy_uj`` is readable by root
only. The collector then reports :attr:`EnergyCollector.unavailable_reason`, and
``power.total`` / ``power.energy`` keep working from the battery or GPU readings.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple

from systrail.collectors.base import COLLECTORS, Collector, CommandRunner, SysFS
from systrail.collectors.gpu import GpuReader
from systrail.collectors.power import BatteryReader
from systrail.core.clock import Clock
from systrail.core.model import Sample
from systrail.errors import CollectorError
from systrail.i18n import N_

log = logging.getLogger(__name__)

POWERCAP = "/sys/class/powercap"
#: Integration gaps longer than this (suspend, stalled poller) are not integrated: the power
#: measured before and after says nothing about the power during the gap.
MAX_INTEGRATION_GAP_S = 120.0

RAPL_ROOT_ONLY = N_("RAPL energy counters are readable by root only; run the installer "
                    "option --rapl-access to grant read access")

_DOMAIN = re.compile(r"^(intel-rapl(?:-mmio)?):(\d+)(?::(\d+))?$")

#: Reads a cumulative energy counter in µJ; raises ``OSError`` (``PermissionError``...).
EnergyReaderFunc = Callable[[str], int]


@dataclass(frozen=True)
class RaplDomain:
    """One RAPL powercap zone."""

    path: str            # /sys/class/powercap/intel-rapl:0:1
    key: str             # "package-0", "psys", "package-0/core"
    interface: str       # "intel-rapl" (MSR) or "intel-rapl-mmio"
    top_level: bool
    max_range_uj: int    # counter range, 0 when unknown

    @property
    def is_package(self) -> bool:
        return self.top_level and self.key.startswith("package")

    @property
    def is_psys(self) -> bool:
        return self.top_level and self.key == "psys"


class RaplReader:
    """Discovers RAPL domains and turns their energy counters into watts.

    ``read_energy`` is injectable so that the tests can simulate permission errors whatever
    the user running them (root in CI containers ignores file modes).
    """

    def __init__(self, fs: SysFS, read_energy: Optional[EnergyReaderFunc] = None) -> None:
        self.fs = fs
        self._read_energy: EnergyReaderFunc = read_energy or self._default_read
        self._last: Dict[str, Tuple[int, float]] = {}
        #: True when at least one domain exists but its counter could not be read (EACCES).
        self.permission_denied = False

    def _default_read(self, path: str) -> int:
        return int(self.fs.read_text(path).split()[0])

    def discover(self) -> List[RaplDomain]:
        """Every RAPL domain found under :data:`POWERCAP` (MSR and MMIO)."""
        domains: List[RaplDomain] = []
        names: Dict[str, str] = {}
        entries = [(m, entry) for entry in self.fs.listdir(POWERCAP)
                   for m in [_DOMAIN.match(entry)] if m]
        # Top-level zones first so that sub-domains can be prefixed with their parent name.
        entries.sort(key=lambda item: (item[0].group(3) is not None, item[1]))
        for match, entry in entries:
            path = f"{POWERCAP}/{entry}"
            name = self.fs.read_optional(f"{path}/name")
            if not name:
                continue
            interface, top, sub = match.group(1), match.group(2), match.group(3)
            if sub is None:
                names[f"{interface}:{top}"] = name
                key = name
            else:
                key = f"{names.get(f'{interface}:{top}', f'{interface}:{top}')}/{name}"
            domains.append(RaplDomain(path, key, interface, sub is None,
                                      self.fs.read_int(f"{path}/max_energy_range_uj", 0) or 0))
        return domains

    def _readable(self, domain: RaplDomain) -> Optional[int]:
        try:
            return self._read_energy(f"{domain.path}/energy_uj")
        except PermissionError:
            self.permission_denied = True
            return None
        except (OSError, ValueError, IndexError) as exc:
            log.debug("cannot read %s/energy_uj: %s", domain.path, exc)
            return None

    def sample_energy(self) -> Dict[RaplDomain, int]:
        """Current counter of every readable domain, MMIO duplicates removed."""
        self.permission_denied = False
        values: Dict[RaplDomain, int] = {}
        domains = self.discover()
        for domain in domains:
            if domain.interface == "intel-rapl":
                value = self._readable(domain)
                if value is not None:
                    values[domain] = value
        msr_keys = {domain.key for domain in values}
        for domain in domains:
            if domain.interface != "intel-rapl" and domain.key not in msr_keys:
                value = self._readable(domain)
                if value is not None:
                    values[domain] = value
        if values:
            self.permission_denied = False  # at least the useful domains are readable
        return values

    def readable(self) -> bool:
        return bool(self.sample_energy())

    def read(self, now: float) -> Tuple[Dict[RaplDomain, float], bool]:
        """Return ``({domain: watts}, any_readable)``; the first reading yields no watts."""
        watts: Dict[RaplDomain, float] = {}
        values = self.sample_energy()
        seen = set()
        for domain, energy in values.items():
            seen.add(domain.path)
            previous = self._last.get(domain.path)
            self._last[domain.path] = (energy, now)
            if previous is None:
                continue
            last_energy, last_time = previous
            elapsed = now - last_time
            if elapsed <= 0:
                continue
            delta = energy - last_energy
            if delta < 0:
                if domain.max_range_uj <= 0:
                    continue  # reset without a known range: skip this interval
                delta += domain.max_range_uj  # the counter wrapped around
            watts[domain] = delta / 1e6 / elapsed
        for path in list(self._last):
            if path not in seen:
                del self._last[path]
        return watts, bool(values)


@COLLECTORS.register("energy")
class EnergyCollector(Collector):
    """Reports RAPL CPU/platform power, the best estimate of system power, and energy used.

    ``power.total`` uses, in order (Chain of Responsibility), and says which in its details:

    1. ``{"psys": W}`` — the RAPL psys domain (whole platform, recent Intel laptops);
    2. ``{"battery": W}`` — the battery discharge power, while discharging;
    3. ``{"cpu": W, "gpu": W}`` — RAPL package power plus GPU power (either may be absent).

    ``power.energy`` integrates ``power.total`` (trapezoidal rule) since the collector was
    created, in watt-hours; it starts at 0. Gaps without a total, or longer than
    :data:`MAX_INTEGRATION_GAP_S`, are not integrated.

    :attr:`unavailable_reason` is a translatable English message (``tr()`` it for display)
    explaining why RAPL metrics are missing, or an empty string.
    """

    name = "energy"
    keys = ("power.cpu", "power.platform", "power.total", "power.energy")

    def __init__(self, fs: Optional[SysFS] = None, runner: Optional[CommandRunner] = None,
                 clock: Optional[Clock] = None, read_energy: Optional[EnergyReaderFunc] = None,
                 gpu_reader: Optional[GpuReader] = None) -> None:
        super().__init__(fs, runner, clock)
        self.rapl = RaplReader(self.fs, read_energy)
        self.batteries = BatteryReader(self.fs)
        self.gpus = gpu_reader or GpuReader.shared(self.fs, self.runner)
        self.unavailable_reason = ""
        self._energy_wh = 0.0
        self._last_total: Optional[Tuple[float, float]] = None
        self._has_total = False

    def available(self) -> bool:
        rapl = self.rapl.readable()
        self._update_reason()
        return rapl or bool(self.batteries.battery_paths()) or self.gpus.available()

    def _update_reason(self) -> None:
        self.unavailable_reason = RAPL_ROOT_ONLY if self.rapl.permission_denied else ""

    @property
    def energy_wh(self) -> float:
        """Energy integrated so far, in watt-hours."""
        return self._energy_wh

    def _gpu_power(self, now: float) -> Optional[float]:
        try:
            powers = [r.power for r in self.gpus.read(now) if r.power is not None]
        except CollectorError as exc:
            log.debug("no GPU power for power.total: %s", exc)
            return None
        return sum(powers) if powers else None

    def total_power(self, now: float, rapl: Dict[RaplDomain, float], rapl_pending: bool,
                    cpu: Optional[float]) -> Optional[Dict[str, float]]:
        """Components of ``power.total`` (see the class docstring), or None when unknown."""
        if rapl_pending:
            return None  # RAPL readable but no rate yet: wait rather than switch sources
        psys = [w for d, w in rapl.items() if d.is_psys]
        if psys:
            return {"psys": sum(psys)}
        discharging = [b.power_w for b in self.batteries.batteries()
                       if b.discharging and b.power_w]
        if discharging:
            return {"battery": float(sum(w for w in discharging if w))}
        components: Dict[str, float] = {}
        if cpu is not None:
            components["cpu"] = cpu
        gpu = self._gpu_power(now)
        if gpu is not None:
            components["gpu"] = gpu
        return components or None

    def _integrate(self, now: float, watts: Optional[float]) -> None:
        if watts is None:
            self._last_total = None
            return
        if self._last_total is not None:
            last_time, last_watts = self._last_total
            elapsed = now - last_time
            if 0 < elapsed <= MAX_INTEGRATION_GAP_S:
                self._energy_wh += (watts + last_watts) / 2.0 * elapsed / 3600.0
        self._last_total = (now, watts)
        self._has_total = True

    def _collect(self, now: float) -> List[Sample]:
        rapl, rapl_readable = self.rapl.read(now)
        self._update_reason()
        samples: List[Sample] = []

        packages = {d.key: w for d, w in rapl.items() if d.is_package}
        cpu: Optional[float] = None
        if packages:
            cpu = sum(packages.values())
            details = {d.key: w for d, w in rapl.items()
                       if not d.is_psys and not d.key.startswith("psys/")}
            samples.append(self.sample("power.cpu", cpu, now, details))
        psys = {d.key: w for d, w in rapl.items() if d.is_psys}
        if psys:
            samples.append(self.sample("power.platform", sum(psys.values()), now, psys))

        components = self.total_power(now, rapl, rapl_readable and not rapl, cpu)
        total = sum(components.values()) if components else None
        if components:
            samples.append(self.sample("power.total", total or 0.0, now, components))
        self._integrate(now, total)
        if self._has_total:
            samples.append(self.sample("power.energy", self._energy_wh, now))
        return samples
