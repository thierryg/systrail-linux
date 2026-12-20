"""Tests of systrail.ui.alertstate.AlertTracker."""

from __future__ import annotations

import enum

from ui_helpers import FakeAlert

from systrail.ui.alertstate import AlertTracker


class State(str, enum.Enum):
    FIRING = "firing"
    RESOLVED = "resolved"
    REMINDER = "reminder"


def test_firing_then_resolved():
    tracker = AlertTracker()
    tracker.update(FakeAlert("cpu.usage", State.FIRING))
    assert tracker.is_active("cpu.usage")
    assert tracker.active()[0].message.startswith("CPU usage")
    tracker.update(FakeAlert("cpu.usage", State.RESOLVED))
    assert not tracker.is_active("cpu.usage")


def test_reminder_keeps_original_start_time():
    tracker = AlertTracker()
    tracker.update(FakeAlert("cpu.usage", "firing", timestamp=10))
    tracker.update(FakeAlert("cpu.usage", "reminder", timestamp=99, message="again"))
    alert = tracker.active()[0]
    assert alert.since == 10 and alert.message == "again"


def test_unknown_events_are_ignored():
    tracker = AlertTracker()
    tracker.update(object())
    tracker.update(FakeAlert("", "firing"))
    tracker.update(FakeAlert("x", "weird"))
    assert tracker.keys() == []


def test_retain_and_clear():
    tracker = AlertTracker()
    tracker.update(FakeAlert("a", "firing"))
    tracker.update(FakeAlert("b", "firing"))
    tracker.retain(["b"])
    assert tracker.keys() == ["b"]
    tracker.clear()
    assert tracker.keys() == []


def test_cleared_event_drops_the_alert():
    tracker = AlertTracker()
    tracker.update(FakeAlert("cpu.usage", "firing"))
    tracker.update(FakeAlert("cpu.usage", "cleared"))
    assert not tracker.is_active("cpu.usage")
