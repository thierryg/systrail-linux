"""Thread-safe publish/subscribe event bus (Observer pattern).

Producers (the monitoring engine, log followers, the alert engine) publish on a topic; consumers
(tray, windows, state file writer, alert dispatcher) subscribe. Handlers run synchronously in the
publisher's thread: Qt consumers must re-emit the event through a queued signal to reach the GUI
thread (see :class:`systrail.ui.bridge.QtBridge`). A failing handler is logged and isolated: it
never breaks the publisher nor the other handlers.
"""

from __future__ import annotations

import enum
import logging
import threading
from typing import Any, Callable, Dict, List

log = logging.getLogger(__name__)

Handler = Callable[[Any], None]


class Topic(str, enum.Enum):
    """Event topics and the type of their payload."""

    SAMPLES = "samples"          # Dict[str, Sample]: one complete poll
    ALERT = "alert"              # AlertEvent
    LOG = "log"                  # LogRecord
    CONFIG = "config"            # AppConfig: configuration changed and saved
    STATUS = "status"            # StatusEvent: degraded collector, missing tool...


class EventBus:
    """Minimal in-process event bus."""

    def __init__(self) -> None:
        self._handlers: Dict[Topic, List[Handler]] = {}
        self._lock = threading.Lock()

    def subscribe(self, topic: Topic, handler: Handler) -> Callable[[], None]:
        """Register ``handler`` for ``topic``; return a function that unsubscribes it."""
        with self._lock:
            self._handlers.setdefault(topic, []).append(handler)

        def unsubscribe() -> None:
            with self._lock:
                handlers = self._handlers.get(topic, [])
                if handler in handlers:
                    handlers.remove(handler)

        return unsubscribe

    def publish(self, topic: Topic, payload: Any) -> int:
        """Deliver ``payload`` to every handler of ``topic``; return how many succeeded."""
        with self._lock:
            handlers = list(self._handlers.get(topic, ()))
        delivered = 0
        for handler in handlers:
            try:
                handler(payload)
                delivered += 1
            except Exception:  # noqa: BLE001 - isolation of subscribers is the point
                log.exception("event handler %r failed on topic %s", handler, topic.value)
        return delivered

    def subscribers(self, topic: Topic) -> int:
        with self._lock:
            return len(self._handlers.get(topic, ()))
