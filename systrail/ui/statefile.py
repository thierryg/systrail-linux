"""Live state file read by the desktop applets (GNOME Shell, KDE Plasma, XFCE genmon).

At every poll the tray writes ``$XDG_RUNTIME_DIR/systrail/state.json`` (see the state file
contract in ``docs/dev/CONTRACTS.md``)::

    {"version": 2, "timestamp": ..., "language": "fr", "interval": 2.0, "window": 60,
     "applet": {"width": 56, "blink": true, "show_threshold": true, "mode": "auto"},
     "metrics": {"cpu.usage": {"value": 12.5, "text": "12 %", "short": "CPU",
                                "label": "Utilisation CPU", "color": "#3b82f6", "alert": false,
                                "compact": "12%", "unit": "percent", "max": 100.0,
                                "threshold": 90.0, "threshold_line": 90.0,
                                "history": [10.2, 11, null, 12.5],
                                "min_text": "10 %", "max_text": "13 %"}},
     "indicators": [{"id": "cpu", "label": "CPU", "metrics": ["cpu.usage"], "style": "graph",
                     "enabled": true, "show_value": true}],
     "alerts": [{"key": "cpu.temperature", "message": "..."}]}

``threshold`` is null when the alert of the metric is disabled; ``threshold_line`` always holds the
configured limit: applets draw it when it falls inside the scale, without stretching the scale.

Version 2 only adds keys to version 1, so version 1 readers keep working. ``history`` (at most
:data:`HISTORY_POINTS` values over ``tray.window_s``, oldest first, ``null`` for gaps, three
significant digits) is exported for the metrics of the enabled indicators only, which keeps
the file around 2 KiB: the native applets draw their live curves from it.

The write is atomic (temporary file in the same directory + ``os.replace``) so that an applet
never reads a half-written document; the file is private (0600) inside a 0700 directory because
it reveals activity of the user's session. This module deliberately does not import Qt: it runs
in the engine thread, directly subscribed to the event bus.
"""

from __future__ import annotations

import json
import logging
import math
import os
import tempfile
import threading
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Union

from systrail.core import catalog
from systrail.core.clock import Clock, SystemClock
from systrail.core.model import Sample, Unit
from systrail.core.units import compact_value, format_value
from systrail.errors import SysTrailError

log = logging.getLogger(__name__)

STATE_VERSION = 2
#: Maximum number of points of a metric ``history`` in the state file.
HISTORY_POINTS = 60


class StateFileError(SysTrailError):
    """The state file cannot be written."""


#: Unit suffixes kept in the compact text of the applet mini panels (narrow, a few pixels).
_COMPACT_SUFFIX = {Unit.PERCENT: "%", Unit.CELSIUS: "°", Unit.WATTS: "W"}


def compact_text(value: float, unit: Unit) -> str:
    """Very short value for a mini panel: ``12%``, ``65°``, ``15W``, ``1.2M`` (``–`` unknown)."""
    if not isinstance(value, (int, float)) or not math.isfinite(value):
        return "–"
    return compact_value(value, unit) + _COMPACT_SUFFIX.get(unit, "")


def round_sig(value: float, digits: int = 3) -> Union[int, float, None]:
    """``value`` rounded to ``digits`` significant digits (None when not finite).

    Integral results are returned as ``int`` so that JSON stays compact (``12`` not ``12.0``).
    """
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
        return None
    rounded = float(f"{float(value):.{digits}g}")
    if rounded.is_integer() and abs(rounded) < 1e15:
        return int(rounded)
    return rounded


def downsample(points: Sequence[Any], end: float, window_s: float, interval_s: float,
               max_points: int = HISTORY_POINTS) -> List[Optional[float]]:
    """Resample ``(timestamp, value)`` points of the window ending at ``end`` into buckets.

    The window is split into at most ``max_points`` equal buckets, each at least one poll
    interval wide, aligned on ``end`` (the newest sample always falls into the last bucket).
    A bucket holds the mean of its finite values, or None when empty (engine paused, metric
    not collected yet). A single empty bucket between two values is filled with their mean:
    it comes from poll jitter, not from a real gap.
    """
    window_s = max(1e-6, float(window_s))
    width = max(window_s / max(1, max_points), float(interval_s) if interval_s > 0 else 0.0)
    count = max(2, min(max_points, int(math.ceil(window_s / width - 1e-9))))
    sums = [0.0] * count
    hits = [0] * count
    for timestamp, value in points:
        if not isinstance(value, (int, float)) or not math.isfinite(value):
            continue
        age = end - timestamp
        if age < -width or age >= count * width:
            continue
        index = count - 1 - max(0, int(age // width))
        sums[index] += float(value)
        hits[index] += 1
    result: List[Optional[float]] = [sums[i] / hits[i] if hits[i] else None
                                     for i in range(count)]
    for i in range(1, count - 1):
        if result[i] is None and result[i - 1] is not None and result[i + 1] is not None \
                and hits[i - 1] and hits[i + 1]:
            result[i] = (result[i - 1] + result[i + 1]) / 2           # type: ignore[operator]
    return [round_sig(v) if v is not None else None for v in result]


def _history_fields(history: Any, key: str, unit: Any, end: float, window_s: float,
                    interval_s: float) -> Dict[str, Any]:
    """``history``, ``min_text`` and ``max_text`` of one metric (empty dict without history)."""
    if history is None:
        return {}
    start = end - window_s
    try:
        points = [(s.timestamp, s.value) for s in history.samples(key) if s.timestamp >= start]
    except Exception:  # noqa: BLE001 - isolation boundary: a bad history never stops the write
        log.exception("cannot read the history of %s", key)
        return {}
    fields: Dict[str, Any] = {"history": downsample(points, end, window_s, interval_s)}
    finite = [v for _, v in points if isinstance(v, (int, float)) and math.isfinite(v)]
    if finite:
        fields["min_text"] = format_value(min(finite), unit)
        fields["max_text"] = format_value(max(finite), unit)
    return fields


def build_state(config: Any, samples: Mapping[str, Sample], alerts: Iterable[Any] = (),
                language: str = "en", timestamp: float = 0.0,
                history: Any = None) -> Dict[str, Any]:
    """Build the state document (pure function, easy to test).

    ``config`` is an :class:`~systrail.config.schema.AppConfig`; ``alerts`` are objects with
    ``key`` and ``message`` attributes (for example :class:`~systrail.ui.alertstate.ActiveAlert`).
    ``history`` is the optional :class:`~systrail.core.history.History` of the engine: with it,
    the metrics of the enabled indicators get their downsampled ``history`` (live curves of
    the native applets); without it the document has no ``history`` keys.
    """
    from systrail.i18n import tr

    tray = config.tray
    interval_s = float(getattr(config, "interval_s", 2.0) or 2.0)
    window_s = float(tray.window_s)
    alert_list = [{"key": str(a.key), "message": str(getattr(a, "message", ""))} for a in alerts]
    alert_keys = {a["key"] for a in alert_list}
    enabled = [ind for ind in tray.indicators if ind.enabled]
    plotted = {key for ind in enabled for key in ind.metrics}
    metrics: Dict[str, Any] = {}
    for key, sample in samples.items():
        if not catalog.has_spec(key):
            continue
        spec = catalog.get_spec(key)
        metric_config = config.metric(key)
        value = sample.value
        finite = isinstance(value, (int, float)) and math.isfinite(value)
        threshold = metric_config.threshold
        entry: Dict[str, Any] = {
            "value": round(float(value), 3) if finite else None,
            "text": format_value(value, spec.unit),
            "compact": compact_text(value, spec.unit),
            "short": spec.short,
            "label": tr(spec.label),
            "color": metric_config.color,
            "alert": key in alert_keys,
            "unit": spec.unit.value,
            "max": float(spec.maximum) if spec.maximum is not None else None,
            "threshold": round_sig(threshold.value, 6) if threshold.enabled else None,
            "threshold_line": round_sig(threshold.value, 6),
        }
        if key in plotted:
            entry.update(_history_fields(history, key, spec.unit, float(timestamp), window_s,
                                         interval_s))
        metrics[key] = entry
    indicators = [{"id": ind.id, "label": ind.label, "metrics": list(ind.metrics),
                   "style": ind.style, "enabled": True, "show_value": bool(ind.show_value)}
                  for ind in enabled]
    applet = {"width": int(getattr(tray, "applet_width", 56)),
              "blink": bool(tray.blink_on_alert),
              "show_threshold": bool(tray.show_threshold),
              "mode": str(getattr(tray, "native_applet", "auto"))}
    return {"version": STATE_VERSION, "timestamp": round(float(timestamp), 3),
            "language": language, "interval": interval_s, "window": int(window_s),
            "applet": applet, "metrics": metrics, "indicators": indicators,
            "alerts": alert_list}


class StateFileWriter:
    """Writes the state document atomically with private permissions."""

    def __init__(self, path: Optional[Union[str, Path]] = None,
                 env: Optional[Mapping[str, str]] = None, clock: Optional[Clock] = None) -> None:
        if path is None:
            from systrail.config import paths
            path = paths.state_file(env)
        self.path = Path(path)
        self._clock = clock or SystemClock()
        self._lock = threading.Lock()
        self._failed = False
        self.enabled = True

    def _ensure_dir(self) -> None:
        directory = self.path.parent
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        st = directory.stat()
        # Tighten a directory created by someone else's umask, but only if it is ours.
        if st.st_uid == os.getuid() and (st.st_mode & 0o777) != 0o700:
            os.chmod(directory, 0o700)

    def write_document(self, document: Mapping[str, Any]) -> None:
        """Serialize ``document`` and replace the state file atomically (raises StateFileError)."""
        data = json.dumps(document, ensure_ascii=False, separators=(",", ":"))
        with self._lock:
            tmp = None
            try:
                self._ensure_dir()
                fd, tmp = tempfile.mkstemp(prefix=".state-", suffix=".json",
                                           dir=str(self.path.parent))
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    os.fchmod(handle.fileno(), 0o600)
                    handle.write(data)
                    handle.write("\n")
                os.replace(tmp, self.path)
                tmp = None
            except OSError as exc:
                raise StateFileError(f"cannot write {self.path}: {exc.strerror or exc}") from exc
            finally:
                if tmp is not None and os.path.exists(tmp):
                    try:
                        os.unlink(tmp)
                    except OSError:
                        pass

    def write(self, config: Any, samples: Mapping[str, Sample], alerts: Iterable[Any] = (),
              language: str = "en", history: Any = None) -> bool:
        """Build and write the state; never raises (logs once per failure streak).

        Returns True when the file was written. Designed to be called from an event bus
        handler where an exception would only be logged anyway. ``history`` adds the live
        curves of the indicators (see :func:`build_state`).
        """
        if not self.enabled:
            return False
        try:
            self.write_document(build_state(config, samples, alerts, language,
                                            self._clock.time(), history=history))
        except StateFileError as exc:
            if not self._failed:
                log.warning("%s", exc)
            self._failed = True
            return False
        if self._failed:
            log.info("state file %s written again", self.path)
        self._failed = False
        return True

    def remove(self) -> None:
        """Delete the state file (clean shutdown): applets then show "not running"."""
        with self._lock:
            try:
                self.path.unlink()
            except FileNotFoundError:
                pass
            except OSError as exc:
                log.warning("cannot remove %s: %s", self.path, exc)
