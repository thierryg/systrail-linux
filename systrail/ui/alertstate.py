"""Thread-safe registry of the alerts currently firing, fed by ``Topic.ALERT`` events.

The tray (red border, blinking), the dashboard and the state file writer all need to know which
metrics are in alert. Rather than each one querying the alert engine (which lives in the engine
thread), they read this small tracker that follows the alert event stream. No Qt import.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Any, Dict, List


def _state_name(state: Any) -> str:
    """Name of an alert state whether it is an Enum (``AlertState.FIRING``) or a string."""
    return str(getattr(state, "value", state)).lower()


@dataclass(frozen=True)
class ActiveAlert:
    """A metric currently beyond its threshold."""

    key: str
    message: str
    value: float
    limit: float
    since: float


class AlertTracker:
    """Keeps the set of firing alerts up to date from :class:`AlertEvent`-like objects.

    Accepts any object with ``key``, ``state``, ``message``, ``value``, ``limit`` and
    ``timestamp`` attributes (duck typing keeps the UI independent of the alerting package).
    """

    def __init__(self) -> None:
        self._active: Dict[str, ActiveAlert] = {}
        self._lock = threading.Lock()

    def update(self, event: Any) -> None:
        """Apply one alert event: firing/reminder marks the key, resolved or cleared drops it."""
        key = getattr(event, "key", None)
        if not key:
            return
        state = _state_name(getattr(event, "state", ""))
        with self._lock:
            if state in ("resolved", "cleared"):
                self._active.pop(key, None)
            elif state in ("firing", "reminder"):
                previous = self._active.get(key)
                self._active[key] = ActiveAlert(
                    key=key, message=str(getattr(event, "message", "")),
                    value=float(getattr(event, "value", 0.0) or 0.0),
                    limit=float(getattr(event, "limit", 0.0) or 0.0),
                    since=previous.since if previous else float(getattr(event, "timestamp", 0.0)
                                                                or 0.0))

    def is_active(self, key: str) -> bool:
        with self._lock:
            return key in self._active

    def keys(self) -> List[str]:
        with self._lock:
            return list(self._active)

    def active(self) -> List[ActiveAlert]:
        with self._lock:
            return list(self._active.values())

    def retain(self, keys: Any) -> None:
        """Forget alerts of metrics that are no longer monitored."""
        wanted = set(keys)
        with self._lock:
            for key in [k for k in self._active if k not in wanted]:
                del self._active[key]

    def clear(self) -> None:
        with self._lock:
            self._active.clear()
