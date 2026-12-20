"""Tests of systrail.logs.follower (thread lifecycle, backlog, crash restart with backoff)."""

from __future__ import annotations

import threading
import time
from typing import List

from systrail.errors import LogSourceError
from systrail.logs.follower import LogFollower
from systrail.logs.model import LogRecord
from systrail.logs.sources import LogSource


def rec(message, source="syslog"):
    return LogRecord(0.0, source, 6, "test", message)


def wait_for(predicate, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.005)
    return predicate()


class ScriptedSource(LogSource):
    """Backlog then a scripted list of follow() behaviors."""

    def __init__(self, name="fake", backlog_records=(), runs=None, backlog_error=None):
        self.name = name
        self.kind = "syslog"
        self.backlog_records = list(backlog_records)
        self.runs = list(runs or [])
        self.backlog_error = backlog_error
        self.follow_times: List[float] = []
        self.requested_backlog = None

    def available(self):
        return True

    def backlog(self, lines):
        self.requested_backlog = lines
        if self.backlog_error:
            raise self.backlog_error
        return self.backlog_records[-lines:]

    def follow(self, stop):
        self.follow_times.append(time.monotonic())
        behavior = self.runs.pop(0) if self.runs else "idle"
        if isinstance(behavior, BaseException):
            raise behavior
        if behavior == "end":
            return
        if isinstance(behavior, list):
            for record in behavior:
                yield record
            if self.runs:
                return
        while not stop.wait(0.01):
            pass


def test_backlog_then_follow_records_in_order():
    source = ScriptedSource(backlog_records=[rec("b1"), rec("b2"), rec("b3")],
                            runs=[[rec("live1"), rec("live2")]])
    got = []
    follower = LogFollower([source], got.append, backlog=2)
    follower.start()
    assert wait_for(lambda: len(got) == 4)
    follower.stop(timeout=2)
    assert [r.message for r in got] == ["b2", "b3", "live1", "live2"]
    assert source.requested_backlog == 2


def test_zero_backlog_skips_backlog_call():
    source = ScriptedSource(backlog_records=[rec("b1")])
    follower = LogFollower([source], lambda r: None, backlog=0)
    follower.start()
    assert wait_for(lambda: source.follow_times)
    follower.stop()
    assert source.requested_backlog is None


def test_start_stop_lifecycle_and_thread_per_source():
    sources = [ScriptedSource("a"), ScriptedSource("b"), ScriptedSource("c")]
    follower = LogFollower(sources, lambda r: None)
    assert not follower.running
    follower.start()
    assert follower.running
    names = {t.name for t in threading.enumerate()}
    assert {"systrail-log-a", "systrail-log-b", "systrail-log-c"} <= names
    follower.start()                                     # idempotent
    assert len(follower._threads) == 3
    started = time.monotonic()
    follower.stop(timeout=2)
    assert time.monotonic() - started < 1.0
    assert not follower.running


def test_crashed_source_is_restarted_with_backoff_and_reported():
    source = ScriptedSource(runs=[LogSourceError("boom 1"), LogSourceError("boom 2"),
                                  [rec("finally")]])
    errors, got = [], []
    follower = LogFollower([source], got.append, on_error=lambda n, m: errors.append((n, m)),
                           backlog=0, initial_backoff=0.05, max_backoff=1.0)
    follower.start()
    assert wait_for(lambda: got)
    follower.stop()
    assert errors == [("fake", "boom 1"), ("fake", "boom 2")]
    gaps = [b - a for a, b in zip(source.follow_times, source.follow_times[1:])]
    assert gaps[0] >= 0.045 and gaps[1] >= 0.09          # 0.05 then 0.1: exponential
    assert follower.restarts["fake"] == 3


def test_backoff_is_capped():
    source = ScriptedSource(runs=[LogSourceError("x")] * 6)
    follower = LogFollower([source], lambda r: None, backlog=0, initial_backoff=0.01,
                           max_backoff=0.03)
    follower.start()
    assert wait_for(lambda: len(source.follow_times) >= 6)
    follower.stop()
    gaps = [b - a for a, b in zip(source.follow_times, source.follow_times[1:])]
    assert max(gaps[2:5]) < 0.2


def test_unexpected_exception_and_normal_end_are_reported():
    source = ScriptedSource(runs=[RuntimeError("bug"), "end"])
    errors = []
    follower = LogFollower([source], lambda r: None, on_error=lambda n, m: errors.append(m),
                           backlog=0, initial_backoff=0.01)
    follower.start()
    assert wait_for(lambda: len(errors) >= 2)
    follower.stop()
    assert errors[0] == "RuntimeError: bug"
    assert "ended unexpectedly" in errors[1]


def test_backlog_error_is_reported_and_follow_still_runs():
    source = ScriptedSource(backlog_error=LogSourceError("cannot read backlog"),
                            runs=[[rec("live")]])
    errors, got = [], []
    follower = LogFollower([source], got.append, on_error=lambda n, m: errors.append(m))
    follower.start()
    assert wait_for(lambda: got)
    follower.stop()
    assert errors == ["cannot read backlog"]


def test_failing_callbacks_do_not_kill_the_source():
    source = ScriptedSource(runs=[[rec("1"), rec("2")]])
    seen = []

    def on_record(record):
        seen.append(record)
        raise ValueError("callback bug")

    def on_error(name, message):
        raise RuntimeError("error callback bug")

    follower = LogFollower([source], on_record, on_error=on_error, backlog=0)
    follower.start()
    assert wait_for(lambda: len(seen) == 2)
    assert follower.running
    follower.stop()


def test_stop_interrupts_backoff_wait():
    source = ScriptedSource(runs=[LogSourceError("x")])
    follower = LogFollower([source], lambda r: None, backlog=0, initial_backoff=30.0)
    follower.start()
    assert wait_for(lambda: source.follow_times)
    started = time.monotonic()
    follower.stop(timeout=2)
    assert time.monotonic() - started < 0.5
    assert not follower.running


def test_restart_after_stop():
    source = ScriptedSource()
    follower = LogFollower([source], lambda r: None, backlog=0)
    follower.start()
    follower.stop()
    follower.start()
    assert follower.running
    follower.stop()
    assert len(source.follow_times) == 2
