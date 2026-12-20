"""Power collector: battery level and discharge power (``/sys/class/power_supply``)."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Dict, List, Optional

from systrail.collectors.base import COLLECTORS, Collector, CommandRunner, SysFS
from systrail.core.clock import Clock
from systrail.core.model import Sample

log = logging.getLogger(__name__)

POWER_SUPPLY_GLOB = "/sys/class/power_supply/*"


@dataclass(frozen=True)
class Battery:
    """State of one system battery."""

    name: str
    status: str
    capacity: Optional[float]       # percent
    energy_now: Optional[float]     # µWh (or µAh when only charge_* files exist)
    energy_full: Optional[float]
    power_w: Optional[float]        # instantaneous power, watts (absolute value)

    @property
    def discharging(self) -> bool:
        return self.status.lower() == "discharging"


class BatteryReader:
    """Reads the system batteries of ``/sys/class/power_supply`` (shared helper).

    Used by :class:`PowerCollector` and by the energy collector (battery discharge power is one
    of the sources of ``power.total``), so both interpret the files identically.
    Only supplies of ``type`` Battery with a ``System`` scope (or no scope) are considered:
    batteries of HID peripherals (wireless mice, keyboards) have ``scope`` = ``Device``.
    """

    def __init__(self, fs: SysFS) -> None:
        self.fs = fs

    def battery_paths(self) -> List[str]:
        """``/sys/class/power_supply`` entries that are system batteries."""
        paths = []
        for path in self.fs.glob(POWER_SUPPLY_GLOB):
            if (self.fs.read_optional(f"{path}/type") or "").lower() != "battery":
                continue
            if (self.fs.read_optional(f"{path}/scope") or "system").lower() == "device":
                continue
            paths.append(path)
        return paths

    def _number(self, path: str) -> Optional[float]:
        value = self.fs.read_int(path)
        return None if value is None else float(value)

    def read_battery(self, path: str) -> Battery:
        """Read the state of the battery at ``path``."""
        energy_now = self._number(f"{path}/energy_now")
        energy_full = self._number(f"{path}/energy_full")
        if energy_now is None or energy_full is None:
            energy_now = self._number(f"{path}/charge_now")
            energy_full = self._number(f"{path}/charge_full")
        capacity = self._number(f"{path}/capacity")
        if capacity is None and energy_now is not None and energy_full:
            capacity = 100.0 * energy_now / energy_full
        power_uw = self._number(f"{path}/power_now")
        if power_uw is None:
            current = self._number(f"{path}/current_now")
            voltage = self._number(f"{path}/voltage_now")
            if current is not None and voltage is not None:
                power_uw = current * voltage / 1e6  # µA * µV = 1e-12 W -> µW
        return Battery(
            name=os.path.basename(path),
            status=self.fs.read_optional(f"{path}/status", "Unknown") or "Unknown",
            capacity=None if capacity is None else max(0.0, min(100.0, capacity)),
            energy_now=energy_now, energy_full=energy_full,
            power_w=None if power_uw is None else abs(power_uw) / 1e6)

    def batteries(self) -> List[Battery]:
        """State of every system battery."""
        return [self.read_battery(path) for path in self.battery_paths()]


def discharge_power(batteries: List[Battery]) -> Dict[str, float]:
    """Power drawn from each battery in watts: 0 unless the battery is discharging."""
    return {b.name: (b.power_w or 0.0) if b.discharging else 0.0 for b in batteries}


@COLLECTORS.register("power")
class PowerCollector(Collector):
    """Reports the battery level and the power drawn from the batteries while discharging.

    Batteries are read through :class:`BatteryReader`. With several batteries, the level is
    the energy-weighted level when every battery reports energy (or charge) counters, else the
    mean of their ``capacity``. ``power.draw`` is 0 W while charging, full or on AC.
    """

    name = "power"
    keys = ("power.battery", "power.draw")

    def __init__(self, fs: Optional[SysFS] = None, runner: Optional[CommandRunner] = None,
                 clock: Optional[Clock] = None) -> None:
        super().__init__(fs, runner, clock)
        self.reader = BatteryReader(self.fs)

    def available(self) -> bool:
        return bool(self.reader.battery_paths())

    def _collect(self, now: float) -> List[Sample]:
        batteries = self.reader.batteries()
        samples: List[Sample] = []
        levels = {b.name: b.capacity for b in batteries if b.capacity is not None}
        if levels:
            if len(batteries) > 1 and all(b.energy_now is not None and b.energy_full
                                          for b in batteries):
                total_full = sum(b.energy_full or 0.0 for b in batteries)
                level = 100.0 * sum(b.energy_now or 0.0 for b in batteries) / total_full
            else:
                level = sum(v for v in levels.values() if v is not None) / len(levels)
            samples.append(self.sample("power.battery", min(100.0, level), now,
                                       {k: v for k, v in levels.items() if v is not None}))
        if batteries:
            draws = discharge_power(batteries)
            samples.append(self.sample("power.draw", sum(draws.values()), now, draws))
        return samples
