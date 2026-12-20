"""Alert value objects shared by the engine, the dispatcher and the UI."""

from __future__ import annotations

import enum
from dataclasses import dataclass


class AlertState(str, enum.Enum):
    """Kind of alert event emitted by :class:`~systrail.alerting.engine.AlertEngine`."""

    FIRING = "firing"          # the threshold has been breached for ``duration_s`` seconds
    RESOLVED = "resolved"      # the value is back on the safe side (beyond the hysteresis)
    REMINDER = "reminder"      # still breached ``cooldown_s`` seconds after the last event
    #: The alert was dropped without recovering: its metric or threshold was disabled or its
    #: evaluation parameters changed. Clears the UI state but never notifies the user.
    CLEARED = "cleared"


@dataclass(frozen=True)
class AlertEvent:
    """One alert event.

    Attributes:
        key: Metric key (``cpu.temperature``).
        state: What happened.
        value: Metric value that triggered the event.
        limit: Threshold value.
        comparator: ``">"`` or ``"<"``.
        timestamp: Epoch time of the sample that triggered the event.
        message: Translated text, ready to be shown in a notification or spoken.
    """

    key: str
    state: AlertState
    value: float
    limit: float
    comparator: str
    timestamp: float
    message: str

    @property
    def active(self) -> bool:
        """True for FIRING and REMINDER events (the alert is ongoing)."""
        return self.state in (AlertState.FIRING, AlertState.REMINDER)
