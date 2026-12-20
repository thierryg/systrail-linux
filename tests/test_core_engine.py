"""Unit tests of the monitoring engine and of the collector framework (base module)."""

from __future__ import annotations

import os
import threading
import time

import pytest

from systrail.collectors.base import (Collector, CommandRunner, FakeRunner, RateCounter, SysFS)
from systrail.core.bus import EventBus, Topic
from systrail.core.clock import FakeClock
from systrail.core.engine import MonitorEngine, StatusEvent
from systrail.errors import CollectorError, CommandError


class Counter(Collector):
    name = "counter"
    keys = ("cpu.usage", "cpu.iowait")

    def __init__(self, **kw):
        super().__init__(**kw)
        self.calls = 0

    def _collect(self, now):
        self.calls += 1
        return [self.sample("cpu.usage", self.calls, now), self.sample("cpu.iowait", 0, now)]


class Broken(Collector):
    name = "broken"
    keys = ("memory.usage",)

    def __init__(self, **kw):
        super().__init__(**kw)
        self.error = OSError("no such file")

    def _collect(self, now):
        if self.error:
            raise self.error
        return [self.sample("memory.usage", 50, now)]


class Buggy(Collector):
    name = "buggy"
    keys = ("disk.read",)

    def _collect(self, now):
        raise RuntimeError("bug")


# --- engine -----------------------------------------------------------------------------------
def make_engine(*collectors, interval=2.0):
    bus = EventBus()
    events = {"samples": [], "status": []}
    bus.subscribe(Topic.SAMPLES, events["samples"].append)
    bus.subscribe(Topic.STATUS, events["status"].append)
    return MonitorEngine(list(collectors), bus, clock=FakeClock(), interval_s=interval), events


def test_poll_once_publishes_and_records():
    engine, events = make_engine(Counter())
    samples = engine.poll_once()
    assert set(samples) == {"cpu.usage", "cpu.iowait"}
    assert events["samples"] == [samples]
    assert engine.history.values("cpu.usage") == [1.0]


def test_failing_collector_is_reported_once_and_recovers():
    broken = Broken()
    engine, events = make_engine(Counter(), broken)
    engine.poll_once()
    engine.poll_once()
    assert events["status"] == [StatusEvent("collector:broken", False,
                                            "broken: OSError: no such file")]
    assert "broken" in engine.failing()
    assert "cpu.usage" in events["samples"][-1]          # others keep working
    broken.error = None
    assert engine.poll_once()["memory.usage"].value == 50
    assert events["status"][-1] == StatusEvent("collector:broken", True)
    assert engine.failing() == {}


def test_buggy_collector_does_not_stop_the_engine(caplog):
    engine, events = make_engine(Buggy(), Counter())
    assert "cpu.usage" in engine.poll_once()
    assert "internal error" in events["status"][0].message


def test_active_keys_filter_collectors_and_samples():
    counter, broken = Counter(), Broken()
    engine, _ = make_engine(counter, broken)
    engine.set_active_keys(["cpu.usage"])
    assert set(engine.poll_once()) == {"cpu.usage"}
    engine.set_active_keys(["disk.read"])
    assert engine.poll_once() == {} and counter.calls == 1
    engine.set_active_keys(None)
    assert "cpu.iowait" in engine.poll_once()


def test_available_keys_and_collectors():
    engine, _ = make_engine(Counter(), Broken())
    assert engine.available_keys() == ["cpu.usage", "cpu.iowait", "memory.usage"]
    assert len(engine.collectors) == 2


@pytest.mark.parametrize("interval", [0, 0.1, 0.2, 0.49, 3600.5, 5000])
def test_interval_validation(interval):
    with pytest.raises(ValueError):
        make_engine(Counter(), interval=interval)


@pytest.mark.parametrize("interval", [0.5, 1, 3600])
def test_interval_bounds_accepted(interval):
    engine, _ = make_engine(Counter(), interval=interval)
    assert engine.interval == float(interval)


def test_interval_bounds_match_config_schema():
    from systrail.config.schema import AppConfig
    from systrail.core.engine import MAX_INTERVAL_S, MIN_INTERVAL_S
    assert (MIN_INTERVAL_S, MAX_INTERVAL_S) == (0.5, 3600.0)
    for value, valid in ((0.5, True), (3600, True), (0.4, False), (3601, False)):
        cfg = AppConfig.from_dict({"interval_s": value})
        assert (not cfg.warnings) is valid, value
        if valid:
            make_engine(Counter(), interval=cfg.interval_s)


def test_set_interval():
    engine, _ = make_engine(Counter())
    engine.set_interval(5)
    assert engine.interval == 5.0
    with pytest.raises(ValueError):
        engine.set_interval(-1)


def test_background_thread_polls_and_stops():
    bus = EventBus()
    done = threading.Event()
    got = []

    def on_samples(samples):
        got.append(samples)
        if len(got) >= 2:
            done.set()

    bus.subscribe(Topic.SAMPLES, on_samples)
    engine = MonitorEngine([Counter()], bus, interval_s=0.5)
    engine.start()
    engine.start()                                         # idempotent
    assert engine.running
    assert done.wait(3)
    engine.stop()
    assert not engine.running


# --- framework --------------------------------------------------------------------------------
def test_collect_wraps_low_level_errors():
    with pytest.raises(CollectorError, match="broken: OSError"):
        Broken().collect(0)


def test_sample_rejects_undeclared_keys():
    with pytest.raises(CollectorError, match="undeclared"):
        Counter().sample("gpu.usage", 1, 0)


def test_specs_come_from_the_catalog():
    assert [s.key for s in Counter().specs()] == ["cpu.usage", "cpu.iowait"]


def test_rate_counter():
    rc = RateCounter()
    assert rc.update("a", 100, 10) is None
    assert rc.update("a", 300, 12) == 100
    assert rc.update("a", 50, 13) is None                  # reset / wrap
    assert rc.update("a", 150, 14) == 100
    assert rc.update("a", 200, 14) is None                 # no elapsed time
    assert rc.names() == ["a"]
    rc.forget("a")
    assert rc.update("a", 1, 20) is None


def test_sysfs_rerooting(tmp_path):
    (tmp_path / "proc").mkdir()
    (tmp_path / "proc" / "uptime").write_text("123.4 5\n")
    (tmp_path / "proc" / "bad").write_text("abc\n")
    (tmp_path / "proc" / "sub").mkdir()
    fs = SysFS(str(tmp_path))
    assert fs.read_text("/proc/uptime").startswith("123.4")
    assert fs.read_optional("/proc/missing", "x") == "x"
    assert fs.read_int("/proc/uptime") is None             # "123.4" is not an int
    assert fs.read_int("/proc/bad", 7) == 7
    assert fs.read_int("/proc/missing") is None
    assert fs.read_lines("/proc/uptime") == ["123.4 5"]
    assert fs.listdir("/proc") == ["bad", "sub", "uptime"] and fs.listdir("/nope") == []
    assert fs.glob("/proc/u*") == ["/proc/uptime"]
    assert fs.exists("/proc/uptime") and fs.isdir("/proc/sub") and not fs.isdir("/proc/uptime")
    assert fs.statvfs("/proc").f_bsize > 0
    os.symlink(tmp_path / "proc" / "uptime", tmp_path / "proc" / "link")
    assert fs.realpath("/proc/link") == "/proc/uptime"
    with pytest.raises(OSError):
        fs.read_text("/proc/missing")


def test_sysfs_root_is_identity():
    fs = SysFS("/")
    assert fs.path("/proc/stat") == "/proc/stat"
    assert fs.read_optional("/proc/version", "") != ""


def test_command_runner_success_and_failures():
    runner = CommandRunner()
    assert runner.run(["echo", "hi"]).strip() == "hi"
    with pytest.raises(CommandError, match="not found"):
        runner.run(["definitely-not-a-command-xyz"])
    with pytest.raises(CommandError, match="exit status 1"):
        runner.run(["false"])
    with pytest.raises(CommandError, match="timed out"):
        runner.run(["sleep", "5"], timeout=0.2)
    with pytest.raises(CommandError, match="empty"):
        runner.run([])


def test_fake_runner():
    runner = FakeRunner({("tool", "-a"): "A", "other": "O", "fail": CommandError("boom")})
    assert runner.run(["tool", "-a"]) == "A" and runner.run(["other", "x"]) == "O"
    assert runner.which("tool") and runner.which("missing") is None
    with pytest.raises(CommandError, match="boom"):
        runner.run(["fail"])
    with pytest.raises(CommandError, match="not found"):
        runner.run(["missing"])
    assert runner.calls[0] == ("tool", "-a")
