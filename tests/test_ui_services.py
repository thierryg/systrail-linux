"""Tests of systrail.ui.services (adapters, alert pipeline)."""

from __future__ import annotations

from ui_helpers import FakeAlert

from systrail.config.schema import AppConfig
from systrail.core.bus import EventBus, Topic
from systrail.ui.alertstate import AlertTracker
from systrail.ui.services import (AlertPipeline, NullAlertEngine, NullDispatcher, Services,
                                  is_null_notifier)


class FakeEngine:
    def __init__(self, events, cleared=()):
        self.events = events
        self.cleared = list(cleared)
        self.configs = []

    def evaluate(self, samples):
        return list(self.events)

    def update_config(self, config):
        self.configs.append(config)
        return list(self.cleared)


class FakeDispatcher(NullDispatcher):
    def __init__(self, fail=False):
        self.handled = []
        self.closed = False
        self.fail = fail

    def handle(self, event):
        if self.fail:
            raise RuntimeError("speaker broken")
        self.handled.append(event)

    def close(self):
        self.closed = True


def test_pipeline_fans_out_events():
    bus = EventBus()
    published = []
    bus.subscribe(Topic.ALERT, published.append)
    event = FakeAlert("cpu.usage", "firing")
    dispatcher = FakeDispatcher()
    tracker = AlertTracker()
    pipeline = AlertPipeline(bus, FakeEngine([event]), dispatcher, tracker)
    bus.publish(Topic.SAMPLES, {})
    assert published == [event] and dispatcher.handled == [event]
    assert tracker.is_active("cpu.usage")
    pipeline.close()
    assert dispatcher.closed and bus.subscribers(Topic.SAMPLES) == 0


def test_pipeline_survives_dispatch_failure():
    bus = EventBus()
    tracker = AlertTracker()
    AlertPipeline(bus, FakeEngine([FakeAlert("cpu.usage", "firing")]), FakeDispatcher(True),
                  tracker)
    assert bus.publish(Topic.SAMPLES, {}) == 1
    assert tracker.is_active("cpu.usage")


def test_pipeline_update_config_prunes_tracker():
    bus = EventBus()
    tracker = AlertTracker()
    engine = FakeEngine([])
    pipeline = AlertPipeline(bus, engine, FakeDispatcher(), tracker)
    tracker.update(FakeAlert("cpu.usage", "firing"))
    config = AppConfig()
    config.metric("cpu.usage").threshold.enabled = False
    pipeline.update_config(config)
    assert engine.configs == [config] and not tracker.is_active("cpu.usage")


def test_pipeline_update_config_publishes_cleared_events():
    bus = EventBus()
    published = []
    bus.subscribe(Topic.ALERT, published.append)
    tracker = AlertTracker()
    cleared = FakeAlert("cpu.usage", "cleared")
    dispatcher = FakeDispatcher()
    pipeline = AlertPipeline(bus, FakeEngine([], [cleared]), dispatcher, tracker)
    tracker.update(FakeAlert("cpu.usage", "firing"))
    config = AppConfig()
    config.metric("cpu.usage").enabled = True
    config.metric("cpu.usage").threshold.enabled = True       # still monitored
    pipeline.update_config(config)
    assert published == [cleared] and dispatcher.handled == [cleared]
    assert not tracker.is_active("cpu.usage")


def test_pipeline_with_real_engine_clears_and_stays_silent():
    from systrail.alerting import AlertDispatcher, AlertEngine
    from systrail.core.clock import FakeClock
    from systrail.core.model import Sample

    class Recorder:
        def __init__(self):
            self.calls = []

        def notify(self, *args, **kwargs):
            self.calls.append("notify")

        def beep(self):
            self.calls.append("beep")

        def say(self, text):
            self.calls.append("voice")

        def configure(self, cfg):
            pass

        def close(self):
            pass

    config = AppConfig()
    metric = config.metric("cpu.usage")
    metric.enabled = True
    metric.threshold.enabled = True
    metric.threshold.value = 50.0
    metric.threshold.duration_s = 0.0
    metric.threshold.actions.notify = metric.threshold.actions.beep = True
    metric.threshold.actions.voice = True
    config.beep.enabled = config.voice.enabled = config.notifications.enabled = True
    rec = Recorder()
    dispatcher = AlertDispatcher(config, notifier=rec, beeper=rec, speaker=rec,
                                 synchronous=True)
    bus = EventBus()
    tracker = AlertTracker()
    pipeline = AlertPipeline(bus, AlertEngine(config, FakeClock()), dispatcher, tracker)
    bus.publish(Topic.SAMPLES, {"cpu.usage": Sample("cpu.usage", 90.0, 1.0)})
    assert tracker.is_active("cpu.usage") and rec.calls == ["notify", "beep", "voice"]
    changed = config.copy()
    changed.metric("cpu.usage").threshold.value = 95.0          # still monitored, new limit
    pipeline.update_config(changed)
    assert not tracker.is_active("cpu.usage")
    assert rec.calls == ["notify", "beep", "voice"]             # cleared: no notification


def test_null_objects():
    assert NullAlertEngine().evaluate({}) == [] and NullAlertEngine().active() == {}
    NullDispatcher().handle(None)
    NullDispatcher().test("beep")


def test_is_null_notifier():
    class NullNotifier:
        pass

    class DBusNotifier:
        available = True

    class Broken:
        available = False

    assert is_null_notifier(None) and is_null_notifier(NullNotifier()) and is_null_notifier(Broken())
    assert not is_null_notifier(DBusNotifier())


def test_build_collectors_reports_unavailable(monkeypatch):
    class Good:
        name, keys = "cpu", ["cpu.usage"]

        def available(self):
            return True

    class Rapl:
        name, keys = "energy", ["power.cpu", "power.energy"]
        unavailable_reason = "RAPL counters are readable by root only"

        def available(self):
            return False

    class Crashy:
        name, keys = "gpu", ["gpu.usage"]

        def available(self):
            raise OSError("boom")

    import systrail.collectors.base as base
    monkeypatch.setattr(base, "build_collectors",
                        lambda only_available=True: [Good(), Rapl(), Crashy()])
    collectors, unavailable = Services().build_collectors()
    assert [c.name for c in collectors] == ["cpu"]
    assert unavailable["power.cpu"].startswith("RAPL")
    assert "gpu.usage" in unavailable and "cpu.usage" not in unavailable


def test_log_follower_without_sources_reports(monkeypatch):
    import systrail.logs as logs
    monkeypatch.setattr(logs, "create_log_sources", lambda cfg: [], raising=False)
    errors = []
    follower = Services().create_log_follower(AppConfig(), lambda r: None,
                                              lambda s, m: errors.append((s, m)))
    assert follower is None and errors
