"""Monitoring engine: polls the collectors and publishes complete samples (Mediator).

The engine does not know about Qt. It can be driven either by its own background thread
(:meth:`MonitorEngine.start`, used by the tray and the CLI ``watch`` mode) or by explicit calls to
:meth:`MonitorEngine.poll_once` (tests, one-shot CLI). Every poll publishes one
``Topic.SAMPLES`` event carrying ``Dict[str, Sample]`` for the active metrics; a collector that
fails is reported once on ``Topic.STATUS`` and skipped, so one broken sensor never stops the
others.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from typing import TYPE_CHECKING, Dict, Iterable, List, Optional, Sequence, Set

from systrail.core.bus import EventBus, Topic
from systrail.core.clock import Clock, SystemClock
from systrail.core.history import History
from systrail.core.model import Sample
from systrail.errors import CollectorError

#: Accepted polling interval, in seconds (identical to the ``interval_s`` schema bounds).
MIN_INTERVAL_S = 0.5
MAX_INTERVAL_S = 3600.0

if TYPE_CHECKING:  # pragma: no cover
    from systrail.collectors.base import Collector

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class StatusEvent:
    """Health change of a component (payload of ``Topic.STATUS``)."""

    component: str
    ok: bool
    message: str = ""


class MonitorEngine:
    """Owns the collectors, the polling loop and the sample history."""

    def __init__(self, collectors: Sequence["Collector"], bus: EventBus,
                 history: Optional[History] = None, clock: Optional[Clock] = None,
                 interval_s: float = 2.0) -> None:
        self._collectors = list(collectors)
        self._bus = bus
        self.history = history or History()
        self._clock = clock or SystemClock()
        self._interval = self._check_interval(interval_s)
        self._active: Optional[Set[str]] = None          # None = every key
        self._failing: Dict[str, str] = {}
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: Optional[threading.Thread] = None

    # -- configuration -------------------------------------------------------------------------
    @staticmethod
    def _check_interval(interval_s: float) -> float:
        if not MIN_INTERVAL_S <= float(interval_s) <= MAX_INTERVAL_S:
            raise ValueError(f"polling interval must be between {MIN_INTERVAL_S:g} and "
                             f"{MAX_INTERVAL_S:g} seconds")
        return float(interval_s)

    @property
    def interval(self) -> float:
        return self._interval

    def set_interval(self, interval_s: float) -> None:
        self._interval = self._check_interval(interval_s)
        self._wake.set()                                  # apply immediately

    def set_active_keys(self, keys: Optional[Iterable[str]]) -> None:
        """Restrict polling to collectors producing at least one of ``keys`` (None = all)."""
        with self._lock:
            self._active = None if keys is None else set(keys)

    @property
    def collectors(self) -> List["Collector"]:
        return list(self._collectors)

    def available_keys(self) -> List[str]:
        """Keys that the available collectors can produce on this machine."""
        result: List[str] = []
        for collector in self._collectors:
            result.extend(collector.keys)
        return result

    # -- polling -------------------------------------------------------------------------------
    def poll_once(self) -> Dict[str, Sample]:
        """Run every needed collector once, record and publish the samples, return them."""
        with self._lock:
            active = None if self._active is None else set(self._active)
        now = self._clock.time()
        samples: Dict[str, Sample] = {}
        for collector in self._collectors:
            if active is not None and not active.intersection(collector.keys):
                continue
            try:
                produced = collector.collect(now)
            except CollectorError as exc:
                self._report_failure(collector.name, str(exc))
                continue
            except Exception as exc:  # noqa: BLE001 - a buggy collector must not stop the loop
                log.exception("collector %s crashed", collector.name)
                self._report_failure(collector.name, f"internal error: {exc}")
                continue
            self._report_recovery(collector.name)
            for sample in produced:
                if active is None or sample.key in active:
                    samples[sample.key] = sample
        self.history.add_poll(samples)
        self._bus.publish(Topic.SAMPLES, samples)
        return samples

    def _report_failure(self, name: str, message: str) -> None:
        if self._failing.get(name) != message:
            self._failing[name] = message
            log.warning("collector %s failed: %s", name, message)
            self._bus.publish(Topic.STATUS, StatusEvent(f"collector:{name}", False, message))

    def _report_recovery(self, name: str) -> None:
        if self._failing.pop(name, None) is not None:
            self._bus.publish(Topic.STATUS, StatusEvent(f"collector:{name}", True))

    def failing(self) -> Dict[str, str]:
        return dict(self._failing)

    # -- background thread ---------------------------------------------------------------------
    def start(self) -> None:
        """Start polling every ``interval`` seconds in a daemon thread (idempotent)."""
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="systrail-engine", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout)
            self._thread = None

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def _run(self) -> None:
        while not self._stop.is_set():
            started = self._clock.monotonic()
            try:
                self.poll_once()
            except Exception:  # noqa: BLE001 - keep the monitor alive whatever happens
                log.exception("poll failed")
            elapsed = self._clock.monotonic() - started
            self._wake.wait(max(0.05, self._interval - elapsed))
            self._wake.clear()

