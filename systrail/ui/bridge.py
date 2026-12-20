"""Bridge between the thread-agnostic event bus and the Qt GUI thread (Adapter pattern).

Bus handlers run in the publisher's thread (engine thread, log threads, alert dispatcher).
:class:`QtBridge` subscribes to every topic and re-emits each payload as a Qt signal. Because
the bridge object lives in the GUI thread, Qt delivers cross-thread emissions as *queued*
connections: slots connected to these signals always run in the GUI thread, where touching
widgets is allowed.
"""

from __future__ import annotations

from typing import Any, Callable, List

from systrail.core.bus import EventBus, Topic
from systrail.ui.qt import QtCore, Signal


class QtBridge(QtCore.QObject):
    """Re-emits bus events as Qt signals."""

    samples = Signal(object)      # Dict[str, Sample]
    alert = Signal(object)        # AlertEvent
    log_record = Signal(object)   # LogRecord
    status = Signal(object)       # StatusEvent
    config = Signal(object)       # AppConfig

    def __init__(self, bus: EventBus, parent: "QtCore.QObject" = None) -> None:
        super().__init__(parent)
        self._bus = bus
        self._unsubscribers: List[Callable[[], None]] = []
        for topic, signal in ((Topic.SAMPLES, self.samples), (Topic.ALERT, self.alert),
                              (Topic.LOG, self.log_record), (Topic.STATUS, self.status),
                              (Topic.CONFIG, self.config)):
            self._unsubscribers.append(bus.subscribe(topic, self._emitter(signal)))

    @staticmethod
    def _emitter(signal: Any) -> Callable[[Any], None]:
        def emit(payload: Any) -> None:
            signal.emit(payload)
        return emit

    def close(self) -> None:
        """Unsubscribe from the bus (shutdown); safe to call twice."""
        for unsubscribe in self._unsubscribers:
            unsubscribe()
        self._unsubscribers = []
