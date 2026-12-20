"""Sensors section: hwmon chips (temperatures, fans, voltages, power), thermal zones and
cooling devices."""

from __future__ import annotations

import re
from typing import List, Optional, Tuple

from systrail.collectors.base import SysFS
from systrail.i18n import N_
from systrail.inventory.base import (PROVIDERS, InventoryContext, Provider, device_driver,
                                     natural_sorted)
from systrail.inventory.node import InventoryNode

#: Temperatures below absolute zero are "not implemented" markers (e.g. -274000).
_ABSOLUTE_ZERO_MILLI = -273150
#: Plausible range of a temperature *threshold*; firmware often reports 0 or garbage (65261.8).
_LIMIT_RANGE_MILLI = (1000, 200000)


def format_millicelsius(value: Optional[int]) -> str:
    """``62000`` -> ``"62.0 °C"``; ``""`` for missing or impossible values."""
    if value is None or value <= _ABSOLUTE_ZERO_MILLI:
        return ""
    return f"{value / 1000.0:.1f} °C"


def format_microwatts(value: Optional[int]) -> str:
    """``28000000`` -> ``"28.00 W"``."""
    if value is None:
        return ""
    return f"{value / 1e6:.2f} W"


def _indexes(fs: SysFS, chip: str, prefix: str, suffix: str = "_input") -> List[int]:
    """Sorted channel numbers of ``<prefix><N><suffix>`` files of a hwmon chip."""
    pattern = re.compile(rf"/{prefix}(\d+){suffix}$")
    found = []
    for path in fs.glob(f"{chip}/{prefix}*{suffix}"):
        match = pattern.search(path)
        if match:
            found.append(int(match.group(1)))
    return sorted(set(found))


def _label(fs: SysFS, chip: str, channel: str) -> str:
    return (fs.read_optional(f"{chip}/{channel}_label", "") or "").strip() or channel


def hwmon_temperatures(fs: SysFS, chip: str) -> List[Tuple[str, str]]:
    """``[(label, "62.0 °C (max 100.0 °C, crit 100.0 °C)"), ...]`` for one chip."""
    rows = []
    for index in _indexes(fs, chip, "temp"):
        channel = f"temp{index}"
        current = format_millicelsius(fs.read_int(f"{chip}/{channel}_input"))
        if not current:
            continue
        limits = []
        for limit in ("max", "crit"):
            raw = fs.read_int(f"{chip}/{channel}_{limit}")
            if raw is None or not _LIMIT_RANGE_MILLI[0] <= raw <= _LIMIT_RANGE_MILLI[1]:
                continue
            text = format_millicelsius(raw)
            if text:
                limits.append(f"{limit} {text}")
        rows.append((_label(fs, chip, channel),
                     current + (f" ({', '.join(limits)})" if limits else "")))
    return rows


@PROVIDERS.register("sensors")
class SensorsProvider(Provider):
    """Hardware monitoring chips (``/sys/class/hwmon``) and ACPI thermal zones."""

    name = "sensors"
    title = N_("Sensors")

    def populate(self, node: InventoryNode, ctx: InventoryContext) -> None:
        fs = ctx.fs
        for chip in natural_sorted(fs.glob("/sys/class/hwmon/hwmon*")):
            self._chip(node, fs, chip)
        zones = natural_sorted(fs.glob("/sys/class/thermal/thermal_zone*"))
        if zones:
            section = node.add(N_("Thermal zones"), len(zones))
            for zone in zones:
                self._zone(section, fs, zone)
        cooling = natural_sorted(fs.glob("/sys/class/thermal/cooling_device*"))
        if cooling:
            section = node.add(N_("Cooling devices"), len(cooling))
            for device in cooling:
                kind = fs.read_optional(f"{device}/type", "?")
                state = "{}/{}".format(fs.read_optional(f"{device}/cur_state", "?"),
                                       fs.read_optional(f"{device}/max_state", "?"))
                section.add(device.rsplit("/", 1)[-1], f"{kind}: state {state}")
        if not node.children:
            node.add(N_("Sensors"), "none detected")

    def _chip(self, node: InventoryNode, fs: SysFS, chip: str) -> None:
        name = fs.read_optional(f"{chip}/name", chip.rsplit("/", 1)[-1])
        entry = node.add(N_("Chip"), f"{name} ({chip.rsplit('/', 1)[-1]})")
        if fs.exists(f"{chip}/device"):
            entry.add_if(N_("Device"), fs.realpath(f"{chip}/device"))
            entry.add_if(N_("Driver"), device_driver(fs, f"{chip}/device"))
        for label, value in hwmon_temperatures(fs, chip):
            entry.add(N_("Temperature"), f"{label}: {value}")
        for index in _indexes(fs, chip, "fan"):
            channel = f"fan{index}"
            rpm = fs.read_int(f"{chip}/{channel}_input")
            if rpm is None:
                continue
            extras = [f"{limit} {value}" for limit in ("min", "max", "target")
                      for value in [fs.read_int(f"{chip}/{channel}_{limit}")] if value is not None]
            entry.add(N_("Fan"), f"{_label(fs, chip, channel)}: {rpm} RPM"
                      + (f" ({', '.join(extras)})" if extras else ""))
        for index in _indexes(fs, chip, "in"):
            channel = f"in{index}"
            millivolts = fs.read_int(f"{chip}/{channel}_input")
            if millivolts is not None:
                entry.add(N_("Voltage"), f"{_label(fs, chip, channel)}: {millivolts / 1000.0:.3f} V")
        for index in sorted(set(_indexes(fs, chip, "power")
                                + _indexes(fs, chip, "power", "_average"))):
            channel = f"power{index}"
            microwatts = fs.read_int(f"{chip}/{channel}_input")
            if microwatts is None:
                microwatts = fs.read_int(f"{chip}/{channel}_average")
            if microwatts is not None:
                entry.add(N_("Power"), f"{_label(fs, chip, channel)}: "
                                       f"{format_microwatts(microwatts)}")

    def _zone(self, section: InventoryNode, fs: SysFS, zone: str) -> None:
        kind = fs.read_optional(f"{zone}/type", "?")
        temp = format_millicelsius(fs.read_int(f"{zone}/temp")) or "n/a"
        entry = section.add(zone.rsplit("/", 1)[-1], f"{kind}: {temp}")
        entry.add_if(N_("Policy"), fs.read_optional(f"{zone}/policy"))
        trips = []
        for path in fs.glob(f"{zone}/trip_point_*_type"):
            prefix = path[: -len("_type")]
            value = format_millicelsius(fs.read_int(f"{prefix}_temp"))
            if value:
                trips.append((int(re.findall(r"\d+", prefix.rsplit("/", 1)[-1])[0]),
                              f"{fs.read_optional(path, '?')} {value}"))
        for _, text in sorted(trips):
            entry.add(N_("Trip point"), text)
