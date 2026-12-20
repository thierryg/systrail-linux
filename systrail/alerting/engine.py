"""Threshold evaluation: one small state machine per metric (State pattern).

::

             breached (duration_s > 0)            duration elapsed
    NORMAL ───────────────────────────► PENDING ─────────────────────► FIRING ──┐
      ▲  ▲   breached (duration_s == 0)    │ not breached                │  ▲    │ breached and
      │  └─────────────────────────────────┼─────────────────────────────┘  │    │ cooldown_s
      │            (no event)              ▼                                 └────┘ elapsed:
      │◄──────────────────────────────── NORMAL                                    REMINDER
      │ recovered (beyond hysteresis): RESOLVED
      └────────────────────────────────────────────── FIRING

* FIRING is emitted on entering the FIRING state; REMINDER every ``cooldown_s`` seconds while
  the value is still breached (``cooldown_s == 0`` disables reminders); RESOLVED when
  :meth:`Comparator.recovered` is true (value back by more than ``hysteresis``).
* A missing (or non-finite) sample keeps the current state: a collector hiccup neither fires
  nor resolves an alert.
* A disabled metric or threshold resets the machine. When the machine was FIRING (an alert is
  on screen), the reset emits a CLEARED event: the UI (tray border, state file) drops the alert,
  and the dispatcher runs no action for it (a change made by the user is not news).
* :meth:`AlertEngine.update_config` resets the machines whose evaluation parameters
  (enabled, comparator, value, duration, hysteresis) changed, and returns the CLEARED events of
  the FIRING ones; cooldown, message and actions changes apply without reset.

Durations use the injected clock's ``monotonic()`` so that tests drive time with
:class:`~systrail.core.clock.FakeClock`; event timestamps are the sample timestamps.
"""

from __future__ import annotations

import logging
import math
import threading
from dataclasses import dataclass
from typing import Dict, List, Mapping, Optional, Tuple

from systrail.alerting.messages import build_message
from systrail.alerting.model import AlertEvent, AlertState
from systrail.config.schema import AppConfig, MetricConfig, ThresholdConfig
from systrail.core import catalog
from systrail.core.clock import Clock, SystemClock
from systrail.core.model import Comparator, Sample

log = logging.getLogger(__name__)


def _evaluation_key(threshold: ThresholdConfig) -> Tuple[object, ...]:
    """Parameters whose change invalidates the current state of a machine."""
    return (threshold.enabled, threshold.comparator, float(threshold.value),
            float(threshold.duration_s), float(threshold.hysteresis))


@dataclass
class _Context:
    """Mutable data of one metric's state machine."""

    key: str
    threshold: ThresholdConfig
    state: "_State"
    since: float = 0.0                  # monotonic time the breach started (PENDING)
    last_emit: float = 0.0              # monotonic time of the last FIRING/REMINDER
    last_event: Optional[AlertEvent] = None

    @property
    def comparator(self) -> Comparator:
        return self.threshold.direction

    def cleared(self, timestamp: float) -> Optional[AlertEvent]:
        """CLEARED event when this machine is FIRING (an alert is shown), else ``None``."""
        if self.state is not FIRING:
            return None
        last = self.last_event
        value = last.value if last is not None else float("nan")
        limit = float(self.threshold.value)
        message = build_message(self.key, AlertState.CLEARED, value, limit)
        return AlertEvent(self.key, AlertState.CLEARED, value, limit, self.threshold.comparator,
                          timestamp, message)

    def event(self, state: AlertState, sample: Sample) -> AlertEvent:
        limit = float(self.threshold.value)
        message = build_message(self.key, state, sample.value, limit, self.threshold.message)
        return AlertEvent(self.key, state, sample.value, limit, self.threshold.comparator,
                          sample.timestamp, message)


class _State:
    """Base state: decides the transition for one sample (State pattern)."""

    name = "base"

    def on_sample(self, ctx: _Context, sample: Sample, now: float) -> Optional[AlertEvent]:
        raise NotImplementedError

    @staticmethod
    def _fire(ctx: _Context, sample: Sample, now: float) -> AlertEvent:
        ctx.state = FIRING
        ctx.last_emit = now
        ctx.last_event = ctx.event(AlertState.FIRING, sample)
        return ctx.last_event


class _Normal(_State):
    name = "normal"

    def on_sample(self, ctx: _Context, sample: Sample, now: float) -> Optional[AlertEvent]:
        if not ctx.comparator.breached(sample.value, ctx.threshold.value):
            return None
        if ctx.threshold.duration_s <= 0:
            return self._fire(ctx, sample, now)
        ctx.state = PENDING
        ctx.since = now
        return None


class _Pending(_State):
    name = "pending"

    def on_sample(self, ctx: _Context, sample: Sample, now: float) -> Optional[AlertEvent]:
        if not ctx.comparator.breached(sample.value, ctx.threshold.value):
            ctx.state = NORMAL
            return None
        if now - ctx.since >= ctx.threshold.duration_s:
            return self._fire(ctx, sample, now)
        return None


class _Firing(_State):
    name = "firing"

    def on_sample(self, ctx: _Context, sample: Sample, now: float) -> Optional[AlertEvent]:
        t = ctx.threshold
        if ctx.comparator.recovered(sample.value, t.value, t.hysteresis):
            ctx.state = NORMAL
            ctx.last_event = None
            return ctx.event(AlertState.RESOLVED, sample)
        if t.cooldown_s > 0 and ctx.comparator.breached(sample.value, t.value) \
                and now - ctx.last_emit >= t.cooldown_s:
            ctx.last_emit = now
            ctx.last_event = ctx.event(AlertState.REMINDER, sample)
            return ctx.last_event
        return None


NORMAL = _Normal()
PENDING = _Pending()
FIRING = _Firing()


class AlertEngine:
    """Evaluates samples against the configured thresholds and emits alert events.

    Thread-safe: :meth:`evaluate` (monitor thread) and :meth:`update_config` (GUI thread) may be
    called concurrently.
    """

    def __init__(self, config: AppConfig, clock: Optional[Clock] = None) -> None:
        self._config = config
        self._clock = clock or SystemClock()
        self._contexts: Dict[str, _Context] = {}
        self._lock = threading.Lock()

    def _metric(self, key: str) -> Optional[MetricConfig]:
        cfg = self._config.metrics.get(key)
        if cfg is None and catalog.has_spec(key):
            cfg = MetricConfig.default_for(key)
        return cfg

    def _drop(self, key: str, events: List[AlertEvent]) -> None:
        """Forget the machine of ``key``; append its CLEARED event if it was FIRING."""
        ctx = self._contexts.pop(key, None)
        if ctx is not None:
            event = ctx.cleared(self._clock.time())
            if event is not None:
                events.append(event)

    def update_config(self, config: AppConfig) -> List[AlertEvent]:
        """Use a new configuration; reset machines whose threshold parameters changed.

        Returns:
            The CLEARED events of the alerts that were firing and have been reset, in key
            order. They must reach the UI (tracker, state file) but never notify the user.
        """
        events: List[AlertEvent] = []
        with self._lock:
            self._config = config
            for key in sorted(self._contexts):
                ctx = self._contexts[key]
                metric = self._metric(key)
                if metric is None or not metric.enabled or not metric.threshold.enabled \
                        or _evaluation_key(metric.threshold) != _evaluation_key(ctx.threshold):
                    self._drop(key, events)
                else:
                    ctx.threshold = metric.threshold       # cooldown/message/actions changes
        return events

    def evaluate(self, samples: Mapping[str, Sample]) -> List[AlertEvent]:
        """Feed the latest samples (by key); return the events produced, in key order."""
        now = self._clock.monotonic()
        events: List[AlertEvent] = []
        with self._lock:
            for key in sorted(set(samples) | set(self._contexts)):
                metric = self._metric(key)
                if metric is None or not metric.enabled or not metric.threshold.enabled:
                    self._drop(key, events)
                    continue
                sample = samples.get(key)
                if sample is None or sample.value is None or not math.isfinite(sample.value):
                    continue                                 # missing sample: keep the state
                ctx = self._contexts.get(key)
                if ctx is None:
                    ctx = self._contexts[key] = _Context(key, metric.threshold, NORMAL)
                try:
                    event = ctx.state.on_sample(ctx, sample, now)
                except ValueError as exc:                    # e.g. invalid comparator string
                    log.warning("cannot evaluate threshold of %s: %s", key, exc)
                    self._drop(key, events)
                    continue
                if event is not None:
                    events.append(event)
                if ctx.state is NORMAL:
                    del self._contexts[key]                   # keep only non-trivial machines
        return events

    def active(self) -> Dict[str, AlertEvent]:
        """Alerts currently firing, by key (their last FIRING or REMINDER event)."""
        with self._lock:
            return {key: ctx.last_event for key, ctx in self._contexts.items()
                    if ctx.state is FIRING and ctx.last_event is not None}

    def state_of(self, key: str) -> str:
        """Name of the state of ``key``: ``"normal"``, ``"pending"`` or ``"firing"``."""
        with self._lock:
            ctx = self._contexts.get(key)
            return ctx.state.name if ctx is not None else NORMAL.name

    def reset(self) -> List[AlertEvent]:
        """Forget every state; return the CLEARED events of the alerts that were firing."""
        events: List[AlertEvent] = []
        with self._lock:
            for key in sorted(self._contexts):
                self._drop(key, events)
        return events
