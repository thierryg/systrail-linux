"""Tests of systrail.alerting.dispatcher (routing, switches, worker thread, failures)."""

from __future__ import annotations

import threading
import time

import pytest

from systrail.alerting.beep import Beeper
from systrail.alerting.dispatcher import (AlertDispatcher, BeepCommand, NotifyCommand,
                                          SpeakCommand)
from systrail.alerting.model import AlertEvent, AlertState
from systrail.alerting.notify import Notifier
from systrail.alerting.tts import SerializedSpeaker, Speaker
from systrail.collectors.base import FakeRunner
from systrail.config.schema import AlertActions, AppConfig, BeepConfig, VoiceConfig
from systrail.errors import AlertError
from systrail.i18n import translator

KEY = "cpu.temperature"


@pytest.fixture(autouse=True)
def english():
    previous = translator().language
    translator().set_language("en")
    yield
    translator().set_language(previous)


class RecNotifier(Notifier):
    def __init__(self, fail=None):
        self.sent = []
        self.fail = fail

    def notify(self, title, body, urgency="normal", timeout_ms=8000, icon=""):
        if self.fail:
            raise self.fail
        self.sent.append((title, body, urgency, timeout_ms, icon))


class RecBeeper(Beeper):
    def __init__(self, fail=None):
        self.count = 0
        self.fail = fail
        self.configured = []
        self.closed = False

    def beep(self):
        if self.fail:
            raise self.fail
        self.count += 1

    def configure(self, cfg):
        self.configured.append(cfg)

    def close(self):
        self.closed = True


class RecSpeaker(Speaker):
    def __init__(self):
        self.spoken = []
        self.configured = []
        self.closed = False

    def say(self, text):
        self.spoken.append(text)

    def configure(self, cfg):
        self.configured.append(cfg)

    def close(self):
        self.closed = True


def config(notify=True, beep=True, voice=True, **switches):
    cfg = AppConfig()
    cfg.metrics[KEY].threshold.actions = AlertActions(notify=notify, beep=beep, voice=voice)
    cfg.notifications.enabled = switches.get("notifications", True)
    cfg.notifications.urgency = switches.get("urgency", "normal")
    cfg.notifications.timeout_ms = 6000
    cfg.beep.enabled = switches.get("beep_enabled", True)
    cfg.voice.enabled = switches.get("voice_enabled", True)
    return cfg


def event(state=AlertState.FIRING, key=KEY):
    return AlertEvent(key, state, 95.0, 90.0, ">", 1.0, "CPU temperature is 95 °C (threshold 90 °C)")


def make(cfg, synchronous=True, **kw):
    parts = dict(notifier=RecNotifier(), beeper=RecBeeper(), speaker=RecSpeaker())
    parts.update(kw)
    dispatcher = AlertDispatcher(cfg, synchronous=synchronous, **parts)
    return dispatcher, parts["notifier"], parts["beeper"], parts["speaker"]


def test_firing_runs_all_enabled_actions():
    d, n, b, s = make(config(urgency="critical"))
    d.handle(event())
    assert n.sent == [("SysTrail alert", event().message, "critical", 6000, "dialog-warning")]
    assert b.count == 1
    assert s.spoken == [event().message]
    assert d.executed == ["notify", "beep", "voice"]


def test_reminder_behaves_like_firing():
    d, n, b, s = make(config())
    d.handle(event(AlertState.REMINDER))
    assert len(n.sent) == 1 and b.count == 1 and len(s.spoken) == 1


def test_resolved_only_notifies_with_low_urgency():
    d, n, b, s = make(config(urgency="critical"))
    d.handle(event(AlertState.RESOLVED))
    assert n.sent == [("SysTrail: back to normal", event().message, "low", 6000,
                       "dialog-information")]
    assert b.count == 0 and s.spoken == []


def test_cleared_runs_no_action():
    d, n, b, s = make(config(urgency="critical"))
    assert d.commands_for(event(AlertState.CLEARED)) == []
    d.handle(event(AlertState.CLEARED))
    assert n.sent == [] and b.count == 0 and s.spoken == [] and d.executed == []


@pytest.mark.parametrize("actions, expected", [
    (dict(notify=False, beep=False, voice=False), []),
    (dict(notify=True, beep=False, voice=False), ["notify"]),
    (dict(notify=False, beep=True, voice=False), ["beep"]),
    (dict(notify=False, beep=False, voice=True), ["voice"]),
])
def test_per_metric_actions(actions, expected):
    d, *_ = make(config(**actions))
    assert [c.name for c in d.commands_for(event())] == expected


@pytest.mark.parametrize("switch, missing", [("notifications", "notify"),
                                             ("beep_enabled", "beep"),
                                             ("voice_enabled", "voice")])
def test_global_switches(switch, missing):
    d, *_ = make(config(**{switch: False}))
    names = [c.name for c in d.commands_for(event())]
    assert missing not in names and len(names) == 2


def test_command_types():
    d, *_ = make(config())
    commands = d.commands_for(event())
    assert [type(c) for c in commands] == [NotifyCommand, BeepCommand, SpeakCommand]


def test_unknown_metric_uses_default_actions():
    d, n, b, s = make(config())
    d.handle(event(key="not.a.metric"))
    assert len(n.sent) == 1 and b.count == 0 and s.spoken == []


def test_metric_missing_from_config_uses_catalog_default():
    cfg = config()
    del cfg.metrics["cpu.usage"]
    d, n, b, s = make(cfg)
    d.handle(event(key="cpu.usage"))
    assert len(n.sent) == 1                                # default actions: notify only


def test_failures_are_logged_not_raised():
    d, n, b, s = make(config(), notifier=RecNotifier(fail=AlertError("no bus")),
                      beeper=RecBeeper(fail=RuntimeError("bug")))
    d.handle(event())
    assert s.spoken == [event().message]                   # later actions still run
    assert d.failures == ["notify: no bus", "beep: RuntimeError: bug"]


def test_test_actions_ignore_switches():
    d, n, b, s = make(config(notify=False, beep=False, voice=False, notifications=False,
                             beep_enabled=False, voice_enabled=False))
    d.test("notify")
    d.test("beep")
    d.test("voice")
    assert n.sent[0][1] == "This is a SysTrail test alert"
    assert b.count == 1 and s.spoken == ["This is a SysTrail test alert"]
    with pytest.raises(ValueError):
        d.test("smoke")


def test_asynchronous_worker_does_not_block_caller():
    release = threading.Event()

    class SlowNotifier(RecNotifier):
        def notify(self, *args, **kwargs):
            release.wait(5)
            super().notify(*args, **kwargs)

    d, n, b, s = make(config(beep=False, voice=False), synchronous=False, notifier=SlowNotifier())
    started = time.monotonic()
    d.handle(event())
    d.handle(event())
    assert time.monotonic() - started < 0.2
    assert n.sent == []
    release.set()
    assert d.join(3)
    assert len(n.sent) == 2
    worker = d._thread
    d.close()
    assert not worker.is_alive()


def test_async_speaker_is_serialized_and_closed():
    d, n, b, s = make(config(), synchronous=False)
    assert isinstance(d.speaker, SerializedSpeaker)
    d.handle(event())
    assert d.join(3)
    assert s.spoken == [event().message] and b.count == 1
    d.close()
    assert s.closed
    assert not b.closed                                    # injected beeper is not owned


def test_queue_full_drops_actions():
    release = threading.Event()

    class SlowBeeper(RecBeeper):
        def beep(self):
            release.wait(5)
            super().beep()

    d, n, b, s = make(config(notify=False, voice=False), synchronous=False, beeper=SlowBeeper())
    d._queue.maxsize = 2
    for _ in range(6):
        d.handle(event())
    assert any("queue full" in f for f in d.failures)
    release.set()
    d.join(3)
    d.close()
    assert 1 <= b.count <= 3


def test_close_is_idempotent_and_drops_later_events():
    d, n, b, s = make(config(), synchronous=False)
    d.close()
    d.close()
    d.handle(event())
    assert n.sent == []


def test_update_config_reconfigures_backends():
    cfg = config()
    d, n, b, s = make(cfg)
    new = cfg.copy()
    new.beep = BeepConfig(frequency_hz=440)
    new.voice = VoiceConfig(enabled=True, speed=1.5)
    d.update_config(new)
    assert b.configured == [new.beep]
    assert s.configured == [new.voice]
    d.update_config(new)                                   # unchanged: no reconfiguration
    assert len(b.configured) == 1
    new.metrics[KEY].threshold.actions = AlertActions(notify=False, beep=False, voice=False)
    d.update_config(new)
    assert d.commands_for(event()) == []
    assert d.config is new


def test_in_place_config_change_is_detected():
    cfg = config()
    d, n, b, s = make(cfg)
    cfg.beep.volume = 0.1
    d.update_config(cfg)
    assert len(b.configured) == 1


def test_owned_speaker_is_rebuilt_on_engine_change(monkeypatch):
    from systrail.alerting import dispatcher as module

    built = []

    def fake_create_speaker(cfg, runner=None):
        speaker = RecSpeaker()
        built.append((cfg.engine, speaker))
        return speaker

    monkeypatch.setattr(module, "create_speaker", fake_create_speaker)
    cfg = config()
    d = AlertDispatcher(cfg, notifier=RecNotifier(), beeper=RecBeeper(), synchronous=True)
    new = cfg.copy()
    new.voice.engine = "espeak"
    d.update_config(new)
    assert [e for e, _ in built] == ["auto", "espeak"]
    assert built[0][1].closed and d.speaker is built[1][1]


def test_factories_used_when_backends_not_given():
    runner = FakeRunner({})                                 # nothing installed
    d = AlertDispatcher(AppConfig(), runner=runner, synchronous=True)
    assert type(d.beeper).__name__ == "NullBeeper"
    assert type(d.speaker).__name__ == "NullSpeaker"
    d.close()


# --- voice language --------------------------------------------------------------------------------
def test_voice_in_interface_language_speaks_the_event_message():
    cfg = config()
    cfg.voice.language = "en"                              # same as the interface: no rebuild
    d, n, b, s = make(cfg)
    assert d.voice_language() is None
    d.handle(event())
    assert s.spoken == [event().message]


def test_voice_in_another_language_speaks_a_rebuilt_message():
    cfg = config()
    cfg.voice.language = "fr"
    d, n, b, s = make(cfg)
    assert d.voice_language() == "fr"
    d.handle(event())
    assert n.sent[0][1] == event().message                 # notification: interface language
    assert s.spoken[0] != event().message
    assert "95" in s.spoken[0] and "Température" in s.spoken[0]


def test_voice_language_uses_the_user_template():
    cfg = config()
    cfg.voice.language = "de"
    cfg.metrics[KEY].threshold.message = "{label}: {value}!"
    d, n, b, s = make(cfg)
    d.handle(event())
    assert s.spoken[0].endswith("!") and s.spoken[0] != event().message


def test_test_voice_is_spoken_in_the_voice_language():
    cfg = config()
    cfg.voice.language = "fr"
    d, n, b, s = make(cfg)
    d.test("voice")
    d.test("notify")
    assert s.spoken == ["Ceci est une alerte de test SysTrail"]
    assert n.sent[0][1] == "This is a SysTrail test alert"


def test_voice_language_change_reconfigures_the_speaker():
    cfg = config()
    d, n, b, s = make(cfg)
    new = cfg.copy()
    new.voice.language = "ja"
    d.update_config(new)
    assert s.configured and s.configured[-1].language == "ja"
