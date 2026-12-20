"""Tests of systrail.alerting.engine (per-metric threshold state machines)."""

from __future__ import annotations

import math

import pytest

from systrail.alerting.engine import AlertEngine
from systrail.alerting.model import AlertEvent, AlertState
from systrail.config.schema import AlertActions, AppConfig, ThresholdConfig
from systrail.core.clock import FakeClock
from systrail.core.model import Sample
from systrail.i18n import translator

KEY = "cpu.usage"


@pytest.fixture(autouse=True)
def english():
    previous = translator().language
    translator().set_language("en")
    yield
    translator().set_language(previous)


def config(key=KEY, **threshold):
    cfg = AppConfig()
    params = dict(enabled=True, comparator=">", value=90.0, duration_s=0.0, cooldown_s=0.0,
                  hysteresis=0.0)
    params.update(threshold)
    cfg.metrics[key].enabled = True
    cfg.metrics[key].threshold = ThresholdConfig(**params)
    return cfg


class Harness:
    def __init__(self, cfg, key=KEY):
        self.clock = FakeClock(1000.0)
        self.engine = AlertEngine(cfg, self.clock)
        self.key = key

    def feed(self, value, advance=0.0, key=None):
        self.clock.advance(advance)
        key = key or self.key
        return self.engine.evaluate({key: Sample(key, value, self.clock.time())})

    def states(self, value, advance=0.0):
        return [e.state for e in self.feed(value, advance)]


def test_fires_immediately_without_duration():
    h = Harness(config())
    events = h.feed(95)
    assert len(events) == 1
    event = events[0]
    assert isinstance(event, AlertEvent)
    assert (event.key, event.state, event.value, event.limit, event.comparator) == \
        (KEY, AlertState.FIRING, 95, 90.0, ">")
    assert event.timestamp == 1000.0
    assert event.message == "CPU usage is 95 % (threshold 90 %)"
    assert h.engine.state_of(KEY) == "firing"


def test_value_equal_to_limit_does_not_breach():
    h = Harness(config())
    assert h.feed(90) == []
    assert h.engine.state_of(KEY) == "normal"


def test_duration_goes_through_pending():
    h = Harness(config(duration_s=30))
    assert h.feed(95) == []
    assert h.engine.state_of(KEY) == "pending"
    assert h.feed(96, advance=29) == []
    assert h.states(97, advance=1) == [AlertState.FIRING]


def test_pending_cancelled_when_value_drops():
    h = Harness(config(duration_s=30))
    h.feed(95)
    assert h.feed(80, advance=10) == []
    assert h.engine.state_of(KEY) == "normal"
    assert h.feed(95, advance=25) == []                  # duration restarts from scratch
    assert h.feed(95, advance=29) == []
    assert h.states(95, advance=1) == [AlertState.FIRING]


def test_no_reminder_when_cooldown_is_zero():
    h = Harness(config(cooldown_s=0))
    h.feed(95)
    for _ in range(5):
        assert h.feed(99, advance=1000) == []


def test_reminders_every_cooldown_while_breached():
    h = Harness(config(cooldown_s=60))
    assert h.states(95) == [AlertState.FIRING]
    assert h.feed(95, advance=59) == []
    assert h.states(95, advance=1) == [AlertState.REMINDER]
    assert h.feed(95, advance=30) == []
    assert h.states(96, advance=30) == [AlertState.REMINDER]
    assert h.engine.active()[KEY].state is AlertState.REMINDER


def test_resolves_with_hysteresis():
    h = Harness(config(hysteresis=5, cooldown_s=10))
    h.feed(95)
    assert h.feed(88) == []                              # below limit but within hysteresis
    assert h.feed(88, advance=100) == []                 # no reminder in the hysteresis band
    events = h.feed(85)
    assert [e.state for e in events] == [AlertState.RESOLVED]
    assert events[0].message == "CPU usage is back to normal (85 %)"
    assert h.engine.active() == {}
    assert h.engine.state_of(KEY) == "normal"


def test_refires_after_resolution():
    h = Harness(config())
    h.feed(95)
    h.feed(50)
    assert h.states(95) == [AlertState.FIRING]


def test_below_comparator():
    key = "memory.available"
    h = Harness(config(key, comparator="<", value=10.0, hysteresis=2.0), key=key)
    assert h.feed(20) == []
    assert h.states(5) == [AlertState.FIRING]
    assert h.feed(11) == []
    assert h.states(12) == [AlertState.RESOLVED]


def test_missing_sample_keeps_state():
    h = Harness(config(duration_s=10))
    h.feed(95)
    assert h.engine.evaluate({}) == []
    assert h.engine.state_of(KEY) == "pending"
    h.clock.advance(10)
    assert h.engine.evaluate({"other.key": Sample("other.key", 1, 0)}) == []
    assert h.states(95) == [AlertState.FIRING]
    assert h.engine.evaluate({}) == []
    assert KEY in h.engine.active()


def test_nan_sample_is_treated_as_missing():
    h = Harness(config())
    h.feed(95)
    assert h.feed(math.nan) == []
    assert h.engine.state_of(KEY) == "firing"


def test_disabled_threshold_is_ignored():
    h = Harness(config(enabled=False))
    assert h.feed(100) == []
    assert h.engine.active() == {}


def test_disabled_metric_emits_cleared_when_firing():
    cfg = config()
    h = Harness(cfg)
    h.feed(95)
    cfg2 = cfg.copy()
    cfg2.metrics[KEY].enabled = False
    h.engine._config = cfg2                                # simulate an in-place change
    events = h.engine.evaluate({})
    assert [e.state for e in events] == [AlertState.CLEARED]
    assert events[0].key == KEY and events[0].value == 95 and not events[0].active
    assert events[0].message == "CPU usage: alert cleared"
    assert h.engine.active() == {}
    assert h.engine.evaluate({}) == []                     # only once


def test_disabled_metric_resets_pending_silently():
    cfg = config(duration_s=10)
    h = Harness(cfg)
    h.feed(95)
    assert h.engine.state_of(KEY) == "pending"
    cfg2 = cfg.copy()
    cfg2.metrics[KEY].threshold.enabled = False
    h.engine._config = cfg2
    assert h.engine.evaluate({}) == []                     # nothing was shown: no event
    assert h.engine.state_of(KEY) == "normal"


def test_update_config_returns_cleared_for_firing_rules_only():
    cfg = config(duration_s=0)
    cfg.metrics["cpu.temperature"].threshold = ThresholdConfig(enabled=True, value=80.0,
                                                               duration_s=60)
    engine = AlertEngine(cfg, FakeClock(5.0))
    engine.evaluate({KEY: Sample(KEY, 95, 1.0),
                     "cpu.temperature": Sample("cpu.temperature", 85, 1.0)})
    assert engine.state_of("cpu.temperature") == "pending"
    cfg2 = config(value=99.0)
    cfg2.metrics["cpu.temperature"].threshold = ThresholdConfig(enabled=False, value=80.0)
    events = engine.update_config(cfg2)
    assert [(e.key, e.state) for e in events] == [(KEY, AlertState.CLEARED)]
    assert events[0].limit == 90.0 and events[0].timestamp == FakeClock(5.0).time()


def test_update_config_without_change_returns_nothing():
    h = Harness(config())
    h.feed(95)
    assert h.engine.update_config(config()) == []
    assert KEY in h.engine.active()


def test_reset_returns_cleared_events():
    h = Harness(config())
    h.feed(95)
    assert [e.state for e in h.engine.reset()] == [AlertState.CLEARED]
    assert h.engine.reset() == []


def test_update_config_resets_changed_threshold():
    cfg = config()
    h = Harness(cfg)
    h.feed(95)
    cfg2 = config(value=80.0)
    assert [e.state for e in h.engine.update_config(cfg2)] == [AlertState.CLEARED]
    assert h.engine.active() == {}
    assert h.states(95) == [AlertState.FIRING]          # fires again with the new limit
    assert h.engine.active()[KEY].limit == 80.0


def test_update_config_keeps_state_when_only_cooldown_or_actions_change():
    h = Harness(config(cooldown_s=0))
    h.feed(95)
    cfg2 = config(cooldown_s=10, actions=AlertActions(notify=False, beep=True))
    h.engine.update_config(cfg2)
    assert KEY in h.engine.active()
    assert h.states(95, advance=10) == [AlertState.REMINDER]


def test_update_config_disabling_threshold_resets():
    h = Harness(config())
    h.feed(95)
    events = h.engine.update_config(config(enabled=False))
    assert [e.state for e in events] == [AlertState.CLEARED]
    assert h.engine.active() == {}
    assert h.feed(95) == []


def test_user_message_template():
    h = Harness(config(message="Hot! {label} = {value}, max {limit} {unknown}"))
    event = h.feed(95)[0]
    assert event.message == "Hot! CPU usage = 95 %, max 90 % {unknown}"


def test_invalid_user_template_falls_back_to_default():
    h = Harness(config(message="broken {"))
    assert h.feed(95)[0].message == "CPU usage is 95 % (threshold 90 %)"


def test_message_follows_current_language(tmp_path, monkeypatch):
    import json
    from systrail.alerting import messages
    from systrail.i18n import Translator

    (tmp_path / "fr.json").write_text(json.dumps({"messages": {
        "{label} is {value} (threshold {limit})": "{label} : {value} (seuil {limit})",
        "CPU usage": "Utilisation CPU"}}), encoding="utf-8")
    monkeypatch.setattr(messages, "tr", Translator(tmp_path, "fr").tr)
    h = Harness(config())
    assert h.feed(95)[0].message == "Utilisation CPU : 95 % (seuil 90 %)"


def test_several_metrics_independent_and_sorted():
    cfg = config()
    cfg.metrics["cpu.temperature"].threshold = ThresholdConfig(enabled=True, value=80.0)
    engine = AlertEngine(cfg, FakeClock())
    events = engine.evaluate({"cpu.temperature": Sample("cpu.temperature", 85, 1.0),
                              KEY: Sample(KEY, 95, 1.0)})
    assert [e.key for e in events] == sorted([KEY, "cpu.temperature"])
    assert set(engine.active()) == {KEY, "cpu.temperature"}
    assert "85 °C" in engine.active()["cpu.temperature"].message


def test_unknown_metric_without_config_is_ignored():
    engine = AlertEngine(config(), FakeClock())
    assert engine.evaluate({"custom.metric": Sample("custom.metric", 1e9, 0)}) == []


def test_reset_forgets_everything():
    h = Harness(config())
    h.feed(95)
    h.engine.reset()
    assert h.engine.active() == {}
    assert h.states(95) == [AlertState.FIRING]


def test_event_active_property():
    h = Harness(config())
    firing = h.feed(95)[0]
    resolved = h.feed(10)[0]
    assert firing.active and not resolved.active
    h.feed(95)
    cleared = h.engine.reset()[0]
    assert not cleared.active
