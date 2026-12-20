"""Adapters between the UI and the non-UI packages (collectors, alerting, logs, inventory).

The UI never imports those packages at module level: :class:`Services` (Abstract Factory) does
it lazily, so that the windows can be tested with fakes and a missing or broken optional
package degrades to a Null Object instead of preventing the tray from starting. No Qt import.
"""

from __future__ import annotations

import logging
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

from systrail.core.bus import EventBus, Topic
from systrail.ui.alertstate import AlertTracker

log = logging.getLogger(__name__)


class NullAlertEngine:
    """Used when the alerting package is unavailable: never fires (Null Object)."""

    def update_config(self, config: Any) -> None:
        pass

    def evaluate(self, samples: Mapping[str, Any]) -> List[Any]:
        return []

    def active(self) -> Dict[str, Any]:
        return {}


class NullDispatcher:
    """Used when the alerting package is unavailable: drops every action (Null Object)."""

    def update_config(self, config: Any) -> None:
        pass

    def handle(self, event: Any) -> None:
        pass

    def test(self, action: str) -> None:
        pass

    def close(self) -> None:
        pass


def is_null_notifier(notifier: Any) -> bool:
    """True when ``notifier`` is the alerting package's Null Object (no D-Bus, no notify-send).

    The alerting package returns a Null Object rather than None; recognizing it lets the tray
    substitute its own balloon messages (``QSystemTrayIcon.showMessage``).
    """
    if notifier is None:
        return True
    if getattr(notifier, "available", True) is False:
        return True
    return type(notifier).__name__.lower().startswith("null")


class Services:
    """Lazy factory of the back-end objects used by the tray application."""

    # -- collectors ----------------------------------------------------------------------------
    def build_collectors(self) -> Tuple[List[Any], Dict[str, str]]:
        """Available collectors, and ``{metric key: reason}`` for unavailable metrics.

        A collector may expose an ``unavailable_reason`` string (for example RAPL energy
        counters readable by root only); it is shown in the settings and in the About box.
        """
        try:
            from systrail.collectors.base import build_collectors
            collectors = build_collectors(only_available=False)
        except Exception:  # noqa: BLE001 - the tray must start even without collectors
            log.exception("cannot build the collectors")
            return [], {}
        available: List[Any] = []
        unavailable: Dict[str, str] = {}
        for collector in collectors:
            try:
                ok = collector.available()
            except Exception:  # noqa: BLE001 - a broken probe means "not available"
                log.exception("availability check of %s failed", getattr(collector, "name", "?"))
                ok = False
            reason = str(getattr(collector, "unavailable_reason", "") or "")
            if ok:
                available.append(collector)
            elif not reason:
                reason = "not supported by this hardware or kernel"
            if reason:
                for key in getattr(collector, "keys", ()):
                    unavailable[key] = reason
        return available, unavailable

    # -- alerting ------------------------------------------------------------------------------
    def create_alerting(self, config: Any,
                        fallback_notifier: Optional[Any] = None) -> Tuple[Any, Any]:
        """``(AlertEngine, AlertDispatcher)`` or Null Objects when alerting is missing."""
        try:
            from systrail.alerting import (AlertDispatcher, AlertEngine, create_beeper,
                                           create_notifier, create_speaker)
        except ImportError as exc:
            log.warning("alerting unavailable: %s", exc)
            return NullAlertEngine(), NullDispatcher()
        try:
            notifier = create_notifier(config.notifications)
            if is_null_notifier(notifier) and fallback_notifier is not None:
                notifier = fallback_notifier
            dispatcher = AlertDispatcher(config, notifier=notifier,
                                         beeper=create_beeper(config.beep),
                                         speaker=create_speaker(config.voice))
            return AlertEngine(config), dispatcher
        except Exception:  # noqa: BLE001 - alert outputs are optional
            log.exception("cannot initialize alerting")
            return NullAlertEngine(), NullDispatcher()

    def create_test_dispatcher(self, config: Any,
                               fallback_notifier: Optional[Any] = None) -> Any:
        """Short-lived synchronous dispatcher for the settings "Test" buttons.

        It owns back-ends built from ``config`` (the dialog's unsaved values) and runs actions
        inline, so the caller runs it in a worker thread and closes it afterwards. Falls back
        to a :class:`NullDispatcher` when alerting is unavailable.
        """
        try:
            from systrail.alerting import AlertDispatcher, create_notifier
        except ImportError as exc:
            log.warning("alerting unavailable: %s", exc)
            return NullDispatcher()
        try:
            notifier = create_notifier(config.notifications)
            if is_null_notifier(notifier) and fallback_notifier is not None:
                notifier = fallback_notifier
            return AlertDispatcher(config, notifier=notifier, synchronous=True)
        except Exception:  # noqa: BLE001 - alert outputs are optional
            log.exception("cannot build the test dispatcher")
            return NullDispatcher()

    def tts_engines(self) -> List[str]:
        try:
            from systrail.alerting import available_tts_engines
        except ImportError:
            return []
        return list(available_tts_engines())

    # -- logs ----------------------------------------------------------------------------------
    def create_log_follower(self, config: Any, on_record: Callable[[Any], None],
                            on_error: Callable[[str, str], None]) -> Optional[Any]:
        try:
            from systrail.logs import LogFollower, create_log_sources
        except ImportError as exc:
            on_error("logs", f"log viewer unavailable: {exc}")
            return None
        try:
            sources = create_log_sources(config.logs)
        except Exception as exc:  # noqa: BLE001 - reported in the log window banner
            log.exception("cannot create log sources")
            on_error("logs", str(exc))
            return None
        if not sources:
            on_error("logs", "no readable log source (journal or files)")
            return None
        return LogFollower(sources, on_record=on_record, on_error=on_error,
                           backlog=config.logs.backlog)


class AlertPipeline:
    """Evaluates thresholds at each poll and fans out the alert events (Mediator).

    Subscribed to ``Topic.SAMPLES`` in the engine thread: evaluation is cheap, and the
    dispatcher queues the slow actions (notification, beep, speech) to its own worker.
    """

    def __init__(self, bus: EventBus, engine: Any, dispatcher: Any,
                 tracker: AlertTracker) -> None:
        self.bus = bus
        self.engine = engine
        self.dispatcher = dispatcher
        self.tracker = tracker
        self._unsubscribe = bus.subscribe(Topic.SAMPLES, self.on_samples)

    def _publish(self, events: Any) -> None:
        for event in events or ():
            self.tracker.update(event)
            self.bus.publish(Topic.ALERT, event)
            try:
                self.dispatcher.handle(event)      # CLEARED events run no action
            except Exception:  # noqa: BLE001 - a failing output must not stop evaluation
                log.exception("alert dispatch failed")

    def on_samples(self, samples: Mapping[str, Any]) -> None:
        self._publish(self.engine.evaluate(samples))

    def update_config(self, config: Any) -> None:
        """Reconfigure the engine and the outputs; publish the CLEARED events of reset alerts.

        The dispatcher is reconfigured first so that the CLEARED events are routed with the new
        settings (they run no action anyway). ``retain`` is a safety net for alerts whose metric
        is no longer polled at all.
        """
        self.dispatcher.update_config(config)
        self._publish(self.engine.update_config(config))
        monitored = [k for k in config.needed_keys() if config.metric(k).threshold.enabled]
        self.tracker.retain(monitored)

    def close(self) -> None:
        self._unsubscribe()
        self.dispatcher.close()
