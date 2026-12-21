"""Human-readable formatting of metric values."""

from __future__ import annotations

import math

from systrail.core.model import Unit

_BINARY_PREFIXES = ("B", "KiB", "MiB", "GiB", "TiB", "PiB")


def format_bytes(value: float, precision: int = 1) -> str:
    """Format a byte count with binary prefixes: ``1536`` -> ``"1.5 KiB"``."""
    if not math.isfinite(value):
        return "—"
    sign = "-" if value < 0 else ""
    value = abs(value)
    index = 0
    while value >= 1024 and index < len(_BINARY_PREFIXES) - 1:
        value /= 1024.0
        index += 1
    if index == 0:
        return f"{sign}{value:.0f} B"
    return f"{sign}{value:.{precision}f} {_BINARY_PREFIXES[index]}"


def format_duration(seconds: float) -> str:
    """Format a duration: ``93784`` -> ``"1d 02:03"``, ``125`` -> ``"00:02:05"``."""
    if not math.isfinite(seconds) or seconds < 0:
        return "—"
    total = int(seconds)
    days, rest = divmod(total, 86400)
    hours, rest = divmod(rest, 3600)
    minutes, secs = divmod(rest, 60)
    if days:
        return f"{days}d {hours:02d}:{minutes:02d}"
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def format_value(value: float, unit: Unit, precision: int = 1) -> str:
    """Format ``value`` expressed in ``unit`` for display (tooltips, notifications, applets)."""
    if value is None or not math.isfinite(value):
        return "—"
    if unit is Unit.PERCENT:
        return f"{value:.{precision}f} %" if value < 10 else f"{value:.0f} %"
    if unit is Unit.BYTES:
        return format_bytes(value, precision)
    if unit is Unit.BYTES_PER_SECOND:
        return format_bytes(value, precision) + "/s"
    if unit is Unit.MEGAHERTZ:
        return f"{value / 1000:.2f} GHz" if value >= 1000 else f"{value:.0f} MHz"
    if unit is Unit.CELSIUS:
        return f"{value:.0f} °C"
    if unit is Unit.WATTS:
        return f"{value:.1f} W"
    if unit is Unit.WATT_HOURS:
        return f"{value / 1000:.2f} kWh" if value >= 1000 else f"{value:.2f} Wh"
    if unit is Unit.RPM:
        return f"{value:.0f} RPM"
    if unit is Unit.PER_SECOND:
        if value >= 10000:
            return f"{value / 1000:.1f} k/s"
        # Small rates (throttling events, errors) keep the requested decimals: 0.25/s, not 0/s.
        return f"{value:.0f}/s" if value >= 10 or value == int(value) else f"{value:.{precision}f}/s"
    if unit is Unit.SECONDS:
        return format_duration(value)
    if unit is Unit.LOAD:
        return f"{value:.2f}"
    return f"{value:.0f}"


def compact_value(value: float, unit: Unit) -> str:
    """Very short form (at most ~4 characters) drawn inside a tray icon: ``"42"``, ``"1.2M"``."""
    if value is None or not math.isfinite(value):
        return "–"
    if unit in (Unit.BYTES, Unit.BYTES_PER_SECOND):
        for prefix, factor in (("G", 1024 ** 3), ("M", 1024 ** 2), ("K", 1024)):
            if abs(value) >= factor:
                scaled = value / factor
                return f"{scaled:.1f}{prefix}" if scaled < 10 else f"{scaled:.0f}{prefix}"
        return f"{value:.0f}"
    if unit is Unit.MEGAHERTZ:
        return f"{value / 1000:.1f}G"
    if unit is Unit.LOAD:
        return f"{value:.1f}"
    if unit in (Unit.WATTS, Unit.WATT_HOURS) and abs(value) < 10:
        return f"{value:.1f}"
    if abs(value) >= 10000:
        return f"{value / 1000:.0f}k"
    return f"{value:.0f}"
