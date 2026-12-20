"""Tests of systrail.ui.bridge.QtBridge."""

from __future__ import annotations

import threading
import time

from ui_helpers import process_events, require_qt

require_qt()

import pytest  # noqa: E402

from systrail.core.bus import EventBus, Topic  # noqa: E402
from systrail.ui.bridge import QtBridge  # noqa: E402
from ui_helpers import qapp  # noqa: E402,F401

pytestmark = pytest.mark.usefixtures("qapp")


def test_every_topic_is_reemitted():
    bus = EventBus()
    bridge = QtBridge(bus)
    got = []
    for name in ("samples", "alert", "log_record", "status", "config"):
        getattr(bridge, name).connect(lambda payload, n=name: got.append((n, payload)))
    for topic in (Topic.SAMPLES, Topic.ALERT, Topic.LOG, Topic.STATUS, Topic.CONFIG):
        bus.publish(topic, topic.value)
    assert got == [("samples", "samples"), ("alert", "alert"), ("log_record", "log"),
                   ("status", "status"), ("config", "config")]


def test_cross_thread_events_arrive_in_gui_thread():
    bus = EventBus()
    bridge = QtBridge(bus)
    seen = []
    bridge.samples.connect(lambda payload: seen.append((payload, threading.current_thread())))
    worker = threading.Thread(target=lambda: bus.publish(Topic.SAMPLES, {"k": 1}))
    worker.start()
    worker.join()
    deadline = time.time() + 2
    while not seen and time.time() < deadline:
        process_events()
    assert seen and seen[0][0] == {"k": 1}
    assert seen[0][1] is threading.main_thread()


def test_close_unsubscribes():
    bus = EventBus()
    bridge = QtBridge(bus)
    assert bus.subscribers(Topic.SAMPLES) == 1
    bridge.close()
    bridge.close()
    assert bus.subscribers(Topic.SAMPLES) == 0
