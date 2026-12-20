"""Translatable display names shared by the windows (no Qt)."""

from __future__ import annotations

from typing import Dict

from systrail.core.model import Family, Unit
from systrail.i18n import N_, tr

FAMILY_NAMES: Dict[Family, str] = {
    Family.CPU: N_("Processor"),
    Family.GPU: N_("Graphics"),
    Family.MEMORY: N_("Memory"),
    Family.DISK: N_("Disk I/O"),
    Family.NETWORK: N_("Network"),
    Family.FILESYSTEM: N_("Filesystems"),
    Family.PRESSURE: N_("Pressure stall (PSI)"),
    Family.SENSORS: N_("Temperatures and fans"),
    Family.POWER: N_("Power and energy"),
    Family.SYSTEM: N_("System"),
}

STYLE_NAMES: Dict[str, str] = {
    "graph": N_("Graph"), "bar": N_("Bar"), "gauge": N_("Gauge"), "text": N_("Text"),
}


def family_name(family: Family) -> str:
    """Translated name of a metric family (falls back to the raw value)."""
    return tr(FAMILY_NAMES.get(family, family.value))


#: Unit display used by the threshold spin boxes: (suffix, factor from the metric unit).
#: Byte values are edited in MiB so that thresholds stay readable.
UNIT_INPUT: Dict[Unit, tuple] = {
    Unit.PERCENT: (" %", 1.0),
    Unit.BYTES: (" MiB", 1024.0 ** 2),
    Unit.BYTES_PER_SECOND: (" MiB/s", 1024.0 ** 2),
    Unit.MEGAHERTZ: (" MHz", 1.0),
    Unit.CELSIUS: (" °C", 1.0),
    Unit.WATTS: (" W", 1.0),
    Unit.RPM: (" RPM", 1.0),
    Unit.COUNT: ("", 1.0),
    Unit.PER_SECOND: (" /s", 1.0),
    Unit.SECONDS: (" s", 1.0),
    Unit.LOAD: ("", 1.0),
}
_WH = getattr(Unit, "WATT_HOURS", None)
if _WH is not None:
    UNIT_INPUT[_WH] = (" Wh", 1.0)


def unit_input(unit: Unit) -> tuple:
    """``(suffix, factor)`` for editing a value of ``unit`` (unknown units: no suffix)."""
    return UNIT_INPUT.get(unit, ("", 1.0))
