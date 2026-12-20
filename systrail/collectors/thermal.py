"""Thermal collector: CPU temperature, highest temperature and fastest fan.

Sources, in order of preference for the CPU temperature:

1. hwmon ``coretemp`` (Intel) ``Package id N`` sensors (the hottest package);
2. hwmon ``k10temp`` / ``zenpower`` (AMD) ``Tdie``, else ``Tctl``;
3. hwmon ``coretemp`` cores (when no package sensor is exposed);
4. the ``x86_pkg_temp`` thermal zone;
5. the hottest CPU-like thermal zone (``cpu``, ``soc``, ``pkg``, ``core`` in its type), or a
   hwmon chip whose name contains ``cpu`` (``cpu_thermal`` on ARM boards).

Drive temperatures come from the hwmon chips ``nvme`` (``temp1`` is the NVMe "Composite"
temperature) and ``drivetemp`` (SATA/SAS drives, ``drivetemp`` kernel module); they are never
used as CPU temperature but count in the highest temperature.

Thermal throttling events come from
``/sys/devices/system/cpu/cpu*/thermal_throttle/{core,package}_throttle_count`` (Intel). The
package counter is exposed by every CPU of a package, so it is counted once per
``topology/physical_package_id``.
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from systrail.collectors.base import COLLECTORS, Collector, CommandRunner, RateCounter, SysFS
from systrail.core.clock import Clock
from systrail.core.model import Sample

log = logging.getLogger(__name__)

HWMON_GLOB = "/sys/class/hwmon/hwmon*"
THERMAL_GLOB = "/sys/class/thermal/thermal_zone*"
THROTTLE_GLOB = "/sys/devices/system/cpu/cpu[0-9]*/thermal_throttle"
#: hwmon chip names of storage drives.
DRIVE_CHIPS = frozenset({"nvme", "drivetemp"})
#: Readings outside this range are sensor errors or "not connected" sentinels (-273, 255...).
MIN_SANE_CELSIUS = -40.0
MAX_SANE_CELSIUS = 150.0

_TEMP_INPUT = re.compile(r"^(temp\d+)_input$")
_FAN_INPUT = re.compile(r"^(fan\d+)_input$")
_CPU_ZONE = re.compile(r"cpu|soc|pkg|core", re.IGNORECASE)


@dataclass(frozen=True)
class Reading:
    """One sensor reading: chip (hwmon name or ``zone``), label and value."""

    chip: str
    label: str
    value: float
    source: str = ""   # hwmon directory (empty for thermal zones)
    sensor: str = ""   # sensor file prefix (``temp1``)

    @property
    def detail_key(self) -> str:
        return f"{self.chip}:{self.label}"


def is_sane(celsius: float) -> bool:
    """Whether a temperature is plausible (see :data:`MIN_SANE_CELSIUS`)."""
    return MIN_SANE_CELSIUS < celsius <= MAX_SANE_CELSIUS


@COLLECTORS.register("thermal")
class ThermalCollector(Collector):
    """Reports ``cpu.temperature``, ``sensors.temperature`` and ``sensors.fan``.

    ``sensors.temperature`` is the hottest sane reading of every hwmon sensor and thermal zone
    (details: one per ``chip:label``); ``sensors.fan`` is the fastest hwmon fan (details: one
    per fan). The CPU temperature selection is a Chain of Responsibility, described in the
    module documentation.
    """

    name = "thermal"
    keys = ("cpu.temperature", "cpu.throttling", "sensors.temperature",
            "sensors.disk_temperature", "sensors.fan")

    def __init__(self, fs: Optional[SysFS] = None, runner: Optional[CommandRunner] = None,
                 clock: Optional[Clock] = None) -> None:
        super().__init__(fs, runner, clock)
        self._rates = RateCounter()

    def available(self) -> bool:
        return bool(self.fs.glob(HWMON_GLOB) or self.fs.glob(THERMAL_GLOB)
                    or self.fs.glob(THROTTLE_GLOB))

    # -- reading -------------------------------------------------------------------------
    def _chip_name(self, hwmon: str) -> str:
        name = self.fs.read_optional(f"{hwmon}/name") or \
            self.fs.read_optional(f"{hwmon}/device/name")  # kernels < 3.15 used device/name
        return name or os.path.basename(hwmon)

    def hwmon_readings(self) -> Tuple[List[Reading], List[Reading]]:
        """All sane hwmon temperatures (°C) and fan speeds (RPM)."""
        temps: List[Reading] = []
        fans: List[Reading] = []
        for hwmon in self.fs.glob(HWMON_GLOB):
            chip = self._chip_name(hwmon)
            for entry in self.fs.listdir(hwmon):
                match = _TEMP_INPUT.match(entry)
                if match:
                    raw = self.fs.read_int(f"{hwmon}/{entry}")
                    if raw is None:
                        continue  # unreadable sensor (EIO / ENODATA on some chips)
                    celsius = raw / 1000.0
                    if is_sane(celsius):
                        label = self.fs.read_optional(f"{hwmon}/{match.group(1)}_label")
                        temps.append(Reading(chip, label or match.group(1), celsius,
                                             hwmon, match.group(1)))
                    continue
                match = _FAN_INPUT.match(entry)
                if match:
                    rpm = self.fs.read_int(f"{hwmon}/{entry}")
                    if rpm is not None and rpm >= 0:
                        label = self.fs.read_optional(f"{hwmon}/{match.group(1)}_label")
                        fans.append(Reading(chip, label or match.group(1), float(rpm)))
        return temps, fans

    def zone_readings(self) -> List[Reading]:
        """All sane thermal zone temperatures (chip ``zone``, label = zone type)."""
        readings: List[Reading] = []
        for zone in self.fs.glob(THERMAL_GLOB):
            raw = self.fs.read_int(f"{zone}/temp")
            if raw is None:
                continue
            celsius = raw / 1000.0
            if is_sane(celsius):
                kind = self.fs.read_optional(f"{zone}/type") or os.path.basename(zone)
                readings.append(Reading("zone", kind, celsius))
        return readings

    # -- selection -----------------------------------------------------------------------
    @staticmethod
    def cpu_temperature(hwmon: List[Reading], zones: List[Reading]) -> Optional[float]:
        """Pick the CPU temperature (Chain of Responsibility, see the module docstring)."""
        def hottest(readings: List[Reading]) -> Optional[float]:
            return max((r.value for r in readings), default=None)

        packages = [r for r in hwmon if r.chip == "coretemp" and r.label.startswith("Package id")]
        if packages:
            return hottest(packages)
        for label in ("Tdie", "Tctl"):
            amd = [r for r in hwmon if r.chip in ("k10temp", "zenpower") and r.label == label]
            if amd:
                return hottest(amd)
        cores = [r for r in hwmon if r.chip == "coretemp"]
        if cores:
            return hottest(cores)
        pkg_zone = [r for r in zones if r.label == "x86_pkg_temp"]
        if pkg_zone:
            return hottest(pkg_zone)
        cpu_like = [r for r in zones if _CPU_ZONE.search(r.label)]
        cpu_like += [r for r in hwmon if "cpu" in r.chip.lower() and r.chip not in DRIVE_CHIPS]
        return hottest(cpu_like)

    def drive_temperatures(self, hwmon: List[Reading]) -> Dict[str, float]:
        """Temperature of each drive, keyed by its device name (``nvme0``, ``0:0:0:0``).

        The ``temp1`` sensor is the drive temperature (NVMe "Composite"); other sensors are
        only used when ``temp1`` is missing.
        """
        per_source: Dict[str, List[Reading]] = {}
        for reading in hwmon:
            if reading.chip in DRIVE_CHIPS:
                per_source.setdefault(reading.source, []).append(reading)
        drives: Dict[str, float] = {}
        for source, readings in per_source.items():
            main = [r.value for r in readings if r.sensor == "temp1"]
            value = main[0] if main else max(r.value for r in readings)
            device = source
            if self.fs.exists(f"{source}/device"):
                device = self.fs.realpath(f"{source}/device")
            drives[os.path.basename(device) or os.path.basename(source)] = value
        return drives

    def throttle_counts(self) -> Optional[Dict[str, int]]:
        """Total ``core`` and ``package`` throttling events, or None when not exposed."""
        core = 0
        packages: Dict[str, int] = {}
        found = False
        for directory in self.fs.glob(THROTTLE_GLOB):
            count = self.fs.read_int(f"{directory}/core_throttle_count")
            if count is not None:
                core += count
                found = True
            count = self.fs.read_int(f"{directory}/package_throttle_count")
            if count is not None:
                found = True
                cpu_dir = os.path.dirname(directory)
                package = self.fs.read_optional(f"{cpu_dir}/topology/physical_package_id")
                packages[package if package is not None else cpu_dir] = count
        if not found:
            return None
        return {"core": core, "package": sum(packages.values())}

    def _collect(self, now: float) -> List[Sample]:
        temps, fans = self.hwmon_readings()
        zones = self.zone_readings()
        samples: List[Sample] = []
        cpu = self.cpu_temperature(temps, zones)
        if cpu is not None:
            cpu_details = {r.detail_key: r.value for r in temps
                           if r.chip in ("coretemp", "k10temp", "zenpower")}
            samples.append(self.sample("cpu.temperature", cpu, now, cpu_details))
        counts = self.throttle_counts()
        if counts is not None:
            rates = {kind: self._rates.update(kind, value, now) for kind, value in counts.items()}
            if all(rate is not None for rate in rates.values()):
                details = {kind: float(rate or 0.0) for kind, rate in rates.items()}
                samples.append(self.sample("cpu.throttling", sum(details.values()), now,
                                           details))
        drives = self.drive_temperatures(temps)
        if drives:
            samples.append(self.sample("sensors.disk_temperature", max(drives.values()), now,
                                       drives))
        everything = temps + zones
        if everything:
            details: Dict[str, float] = {}
            for reading in everything:
                key = reading.detail_key
                details[key] = max(reading.value, details.get(key, reading.value))
            samples.append(self.sample("sensors.temperature",
                                       max(r.value for r in everything), now, details))
        if fans:
            fan_details: Dict[str, float] = {}
            for reading in fans:
                fan_details[reading.detail_key] = reading.value
            samples.append(self.sample("sensors.fan", max(r.value for r in fans), now,
                                       fan_details))
        return samples
