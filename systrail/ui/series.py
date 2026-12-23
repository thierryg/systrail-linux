"""Toolkit-independent data preparation for graphs (tray icons and dashboard panels).

Nothing here imports Qt: the functions turn the sample :class:`~systrail.core.history.History`
into plain :class:`Series` value objects (points, color, unit, statistics) and compute the
scales and axis ticks that the painters need. Keeping this logic separate makes it trivial to
unit test and lets every painter share exactly the same scaling rules.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Dict, List, Optional, Sequence, Tuple

from systrail.core import catalog
from systrail.core.model import Comparator, MetricSpec, Unit

if TYPE_CHECKING:  # pragma: no cover
    from systrail.config.schema import AppConfig
    from systrail.core.history import History

Point = Tuple[float, float]


@dataclass(frozen=True)
class ThresholdMark:
    """A threshold drawn on a graph: limit value and direction.

    ``active`` is False when the alert of the metric is disabled: the line is still drawn when
    it falls inside the scale, but it neither stretches the scale nor counts as a breach.
    """

    value: float
    comparator: str = Comparator.ABOVE.value
    active: bool = True

    def breached(self, value: float) -> bool:
        """Return True when ``value`` is on the wrong side of an active limit."""
        return self.active and Comparator(self.comparator).breached(value, self.value)


@dataclass
class Series:
    """One plotted metric: the points of the visible window and how to draw them."""

    key: str
    label: str
    color: str
    unit: Unit
    points: List[Point] = field(default_factory=list)
    threshold: Optional[ThresholdMark] = None
    maximum: Optional[float] = None               # fixed scale maximum (None = autoscale)
    details: Dict[str, float] = field(default_factory=dict)

    @property
    def values(self) -> List[float]:
        return [v for _, v in self.points if math.isfinite(v)]

    @property
    def last(self) -> Optional[float]:
        """Most recent finite value, or None when the series is empty."""
        for _, value in reversed(self.points):
            if math.isfinite(value):
                return value
        return None

    @property
    def minimum(self) -> Optional[float]:
        vals = self.values
        return min(vals) if vals else None

    @property
    def peak(self) -> Optional[float]:
        vals = self.values
        return max(vals) if vals else None

    @property
    def average(self) -> Optional[float]:
        vals = self.values
        return sum(vals) / len(vals) if vals else None

    @property
    def delta(self) -> Optional[float]:
        """Change between the first and the last value of the window (stat panels)."""
        vals = self.values
        if len(vals) < 2:
            return None
        return vals[-1] - vals[0]

    def value_at(self, timestamp: float) -> Optional[float]:
        """Value of the point nearest to ``timestamp`` (hover crosshair)."""
        if not self.points:
            return None
        best = min(self.points, key=lambda p: abs(p[0] - timestamp))
        return best[1]

    @property
    def in_breach(self) -> bool:
        last = self.last
        return bool(self.threshold is not None and last is not None
                    and self.threshold.breached(last))


def window_points(history: "History", key: str, start: float) -> List[Point]:
    """Points of ``key`` whose timestamp is at or after ``start``, oldest first."""
    return [(s.timestamp, s.value) for s in history.samples(key) if s.timestamp >= start]


def threshold_of(config: "AppConfig", key: str) -> ThresholdMark:
    """The threshold of ``key`` in ``config`` (inactive when its alert is disabled)."""
    threshold = config.metric(key).threshold
    return ThresholdMark(threshold.value, threshold.comparator, threshold.enabled)


def build_series(history: "History", config: "AppConfig", key: str, start: float,
                 label: Optional[str] = None) -> Series:
    """Create the :class:`Series` of ``key`` for the window starting at ``start``."""
    from systrail.i18n import tr

    spec = catalog.get_spec(key)
    latest = history.latest(key)
    details = dict(latest.details) if latest is not None else {}
    return Series(key=key, label=label if label is not None else tr(spec.label),
                  color=config.metric(key).color, unit=spec.unit,
                  points=window_points(history, key, start),
                  threshold=threshold_of(config, key), maximum=spec.maximum, details=details)


def build_all(history: "History", config: "AppConfig", keys: Sequence[str],
              start: float) -> List[Series]:
    """Series of every key, in order."""
    return [build_series(history, config, key, start) for key in keys]


_BINARY_UNITS = (Unit.BYTES, Unit.BYTES_PER_SECOND)


def is_binary(series: Sequence["Series"]) -> bool:
    """True when every series is in bytes: scales then use 1024-based round numbers."""
    return bool(series) and all(s.unit in _BINARY_UNITS for s in series)


def nice_ceiling(value: float, binary: bool = False) -> float:
    """Smallest "round" number >= ``value`` (1, 2, 2.5, 5 times a power of ten).

    Used to autoscale graphs so that the axis top is a readable value and the scale does not
    jump at every small change of the maximum. With ``binary`` the value is first expressed
    in KiB/MiB/GiB so that byte axes read "2 MiB", "4 MiB" rather than "1.9 MiB".
    """
    if not math.isfinite(value) or value <= 0:
        return 1.0
    if binary and value >= 1024:
        factor = 1.0
        while value / factor >= 1024:
            factor *= 1024.0
        return nice_ceiling(value / factor) * factor
    exponent = math.floor(math.log10(value))
    base = 10.0 ** exponent
    for step in (1.0, 2.0, 2.5, 5.0, 10.0):
        candidate = step * base
        if candidate >= value * (1 - 1e-9):
            return candidate
    return 10.0 * base  # pragma: no cover - unreachable, the loop ends with 10


def scale_max(series: Sequence[Series], include_threshold: bool = True) -> float:
    """Top of the vertical scale shared by ``series``.

    Fixed-range metrics (percent, temperatures) use their catalog maximum; autoscaled metrics
    use a nice ceiling of the observed maximum, with headroom for the line of an active threshold
    when it is drawn so that the line stays visible.
    """
    fixed = [s.maximum for s in series if s.maximum is not None]
    if fixed and len(fixed) == len(series):
        return float(max(fixed))
    top = 0.0
    for s in series:
        peak = s.peak
        if peak is not None:
            top = max(top, peak)
        if include_threshold and s.threshold is not None and s.threshold.active:
            top = max(top, s.threshold.value * 1.1)
    for s in series:
        if s.maximum is not None:
            top = max(top, s.maximum)
    return nice_ceiling(top * 1.05, is_binary(series)) if top > 0 else 1.0


def axis_ticks(top: float, count: int = 4, binary: bool = False) -> List[float]:
    """Round tick values from 0 to at most ``top`` (about ``count`` intervals).

    The step is a nice number (1, 2, 2.5, 5 x 10^n) so that a fixed 0-110 °C scale gives
    0, 25, 50, 75, 100 rather than 27.5-degree steps.
    """
    if count < 1 or top <= 0:
        return [0.0]
    step = nice_ceiling(top / count, binary)
    ticks = []
    value = 0.0
    while value <= top * (1 + 1e-9):
        ticks.append(round(value, 10))
        value += step
    return ticks


def time_ticks(start: float, end: float, max_ticks: int = 6) -> List[float]:
    """Round timestamps between ``start`` and ``end`` for the time axis."""
    span = end - start
    if span <= 0 or max_ticks < 1:
        return []
    for step in (1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 21600, 43200,
                 86400):
        if span / step <= max_ticks:
            break
    first = math.ceil(start / step) * step
    ticks = []
    t = first
    while t <= end + 1e-9:
        ticks.append(float(t))
        t += step
    return ticks


def top_details(details: Dict[str, float], count: int = 4) -> List[Tuple[str, float]]:
    """The ``count`` largest entries of a sample breakdown (tooltips, bar gauges)."""
    items = [(k, v) for k, v in details.items() if isinstance(v, (int, float))
             and math.isfinite(v)]
    items.sort(key=lambda kv: kv[1], reverse=True)
    return items[:count]


def spec_for(key: str) -> MetricSpec:
    """Shortcut to the catalog spec (kept here so painters import a single module)."""
    return catalog.get_spec(key)
