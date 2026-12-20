"""Core value objects shared by every layer.

All classes here are immutable dataclasses or enumerations without any I/O, which makes them safe
to pass between threads (collector thread, log threads, Qt GUI thread) and trivial to test.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import Mapping, Optional


class Unit(str, enum.Enum):
    """Physical unit of a metric value; drives formatting and graph scaling."""

    PERCENT = "percent"
    BYTES = "bytes"
    BYTES_PER_SECOND = "bytes_per_second"
    MEGAHERTZ = "megahertz"
    CELSIUS = "celsius"
    WATTS = "watts"
    WATT_HOURS = "watt_hours"
    RPM = "rpm"
    COUNT = "count"
    PER_SECOND = "per_second"
    SECONDS = "seconds"
    LOAD = "load"


class Family(str, enum.Enum):
    """Functional group of metrics, used to group them in the UI and in the documentation."""

    CPU = "cpu"
    GPU = "gpu"
    MEMORY = "memory"
    DISK = "disk"
    NETWORK = "network"
    FILESYSTEM = "filesystem"
    PRESSURE = "pressure"
    SENSORS = "sensors"
    POWER = "power"
    SYSTEM = "system"


class Comparator(str, enum.Enum):
    """Direction of a threshold: alert when the value goes above or below the limit."""

    ABOVE = ">"
    BELOW = "<"

    def breached(self, value: float, limit: float) -> bool:
        """Return True when ``value`` violates ``limit`` in this direction."""
        return value > limit if self is Comparator.ABOVE else value < limit

    def recovered(self, value: float, limit: float, hysteresis: float) -> bool:
        """Return True when ``value`` is back on the safe side of ``limit`` by ``hysteresis``.

        Hysteresis avoids alert flapping when a value oscillates around the limit.
        """
        if self is Comparator.ABOVE:
            return value <= limit - hysteresis
        return value >= limit + hysteresis


@dataclass(frozen=True)
class ThresholdDefaults:
    """Factory default of a metric threshold (the user can change everything in the settings)."""

    value: float
    comparator: Comparator = Comparator.ABOVE
    duration_s: float = 0.0
    enabled: bool = False


@dataclass(frozen=True)
class MetricSpec:
    """Static description of one metric: identity, unit, presentation defaults.

    ``key`` is the stable identifier used in the configuration file, the state file read by the
    desktop applets and the event bus (for example ``cpu.usage``). ``label`` and ``description``
    are English source strings, translated at display time.
    """

    key: str
    label: str
    short: str
    family: Family
    unit: Unit
    description: str
    color: str
    minimum: float = 0.0
    maximum: Optional[float] = None
    threshold: Optional[ThresholdDefaults] = None
    enabled_by_default: bool = True

    @property
    def autoscale(self) -> bool:
        """True when graphs must scale to the observed values (no fixed maximum)."""
        return self.maximum is None


@dataclass(frozen=True)
class Sample:
    """One measurement of one metric.

    ``details`` carries an optional breakdown (per core, per device, per interface...) shown in
    tooltips and in the dashboard; it never drives alerts.
    """

    key: str
    value: float
    timestamp: float
    details: Mapping[str, float] = field(default_factory=dict)
