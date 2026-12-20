"""Unit tests of the foundation: model, units, catalog, registry, bus, history, clock."""

from __future__ import annotations

import math
import re
import threading

import pytest

from systrail.core import catalog
from systrail.core.bus import EventBus, Topic
from systrail.core.clock import FakeClock, SystemClock
from systrail.core.history import History
from systrail.core.model import Comparator, Family, Sample, Unit
from systrail.core.registry import Registry
from systrail.core.units import compact_value, format_bytes, format_duration, format_value


# --- model ------------------------------------------------------------------------------------
@pytest.mark.parametrize("value,limit,expected", [(91, 90, True), (90, 90, False), (10, 90, False)])
def test_comparator_above(value, limit, expected):
    assert Comparator.ABOVE.breached(value, limit) is expected


@pytest.mark.parametrize("value,limit,expected", [(10, 15, True), (15, 15, False), (20, 15, False)])
def test_comparator_below(value, limit, expected):
    assert Comparator.BELOW.breached(value, limit) is expected


def test_comparator_recovery_uses_hysteresis():
    assert not Comparator.ABOVE.recovered(87, 90, 5)
    assert Comparator.ABOVE.recovered(85, 90, 5)
    assert not Comparator.BELOW.recovered(17, 15, 5)
    assert Comparator.BELOW.recovered(20, 15, 5)


def test_comparator_from_symbol():
    assert Comparator(">") is Comparator.ABOVE and Comparator("<") is Comparator.BELOW


def test_sample_is_immutable():
    s = Sample("cpu.usage", 1.0, 0.0)
    with pytest.raises(Exception):
        s.value = 2.0  # type: ignore[misc]


# --- units ------------------------------------------------------------------------------------
@pytest.mark.parametrize("value,text", [(0, "0 B"), (1023, "1023 B"), (1536, "1.5 KiB"),
                                        (5 * 1024 ** 3, "5.0 GiB"), (-2048, "-2.0 KiB")])
def test_format_bytes(value, text):
    assert format_bytes(value) == text


def test_format_bytes_non_finite():
    assert format_bytes(math.nan) == "—"


@pytest.mark.parametrize("seconds,text", [(0, "00:00:00"), (125, "00:02:05"),
                                          (93784, "1d 02:03"), (-1, "—")])
def test_format_duration(seconds, text):
    assert format_duration(seconds) == text


@pytest.mark.parametrize("value,unit,text", [
    (42.4, Unit.PERCENT, "42 %"), (4.25, Unit.PERCENT, "4.2 %"),
    (2048, Unit.BYTES_PER_SECOND, "2.0 KiB/s"), (2400, Unit.MEGAHERTZ, "2.40 GHz"),
    (800, Unit.MEGAHERTZ, "800 MHz"), (63.4, Unit.CELSIUS, "63 °C"), (12.34, Unit.WATTS, "12.3 W"),
    (1200, Unit.RPM, "1200 RPM"), (15, Unit.PER_SECOND, "15/s"), (25000, Unit.PER_SECOND, "25.0 k/s"),
    (1.5, Unit.LOAD, "1.50"), (12.345, Unit.WATT_HOURS, "12.35 Wh"), (2500, Unit.WATT_HOURS, "2.50 kWh"), (7, Unit.COUNT, "7"), (3600, Unit.SECONDS, "01:00:00"),
])
def test_format_value(value, unit, text):
    assert format_value(value, unit) == text


def test_format_value_handles_none_and_nan():
    assert format_value(None, Unit.PERCENT) == "—"  # type: ignore[arg-type]
    assert format_value(math.inf, Unit.BYTES) == "—"


@pytest.mark.parametrize("value,unit,text", [
    (42.7, Unit.PERCENT, "43"), (1536, Unit.BYTES_PER_SECOND, "1.5K"),
    (20 * 1024 ** 2, Unit.BYTES_PER_SECOND, "20M"), (3 * 1024 ** 3, Unit.BYTES, "3.0G"),
    (512, Unit.BYTES, "512"), (2400, Unit.MEGAHERTZ, "2.4G"), (0.75, Unit.LOAD, "0.8"),
    (25000, Unit.PER_SECOND, "25k"), (4.56, Unit.WATTS, "4.6"), (45.6, Unit.WATTS, "46"), (math.nan, Unit.PERCENT, "–"),
])
def test_compact_value_fits_in_an_icon(value, unit, text):
    assert compact_value(value, unit) == text
    assert len(text) <= 4


# --- catalog ----------------------------------------------------------------------------------
def test_catalog_keys_are_unique_and_well_formed():
    keys = catalog.keys()
    assert len(keys) == len(set(keys)) == 46
    for key in keys:
        assert re.fullmatch(r"[a-z]+\.[a-z0-9_]+", key), key
        assert key.split(".")[0] in {f.value for f in Family}


def test_catalog_specs_are_consistent():
    for spec in catalog.CATALOG:
        assert re.fullmatch(r"#[0-9a-f]{6}", spec.color), spec.key
        assert 1 <= len(spec.short) <= 4, spec.key
        assert spec.label and spec.description and spec.label[0].isupper()
        if spec.unit is Unit.PERCENT:
            assert spec.maximum == 100, spec.key
        if spec.threshold is not None and spec.maximum is not None:
            assert spec.minimum <= spec.threshold.value <= spec.maximum, spec.key


def test_every_catalog_metric_has_a_default_threshold():
    for spec in catalog.CATALOG:
        assert spec.threshold is not None, spec.key
        assert spec.threshold.value > 0, spec.key


@pytest.mark.parametrize("key, value, enabled", [
    ("cpu.frequency", 6000, False), ("cpu.load5", 16, False), ("cpu.load15", 16, False),
    ("cpu.context_switches", 200_000, False), ("cpu.interrupts", 100_000, False),
    ("gpu.power", 150, False), ("memory.dirty", 1024 ** 3, False),
    ("disk.read", 500 * 1024 ** 2, False), ("disk.write", 500 * 1024 ** 2, False),
    ("disk.iops", 20_000, False), ("network.rx", 100 * 1024 ** 2, False),
    ("network.tx", 100 * 1024 ** 2, False), ("network.connections", 5000, False),
    ("sensors.fan", 5000, False), ("power.draw", 60, False), ("power.cpu", 100, False),
    ("power.platform", 120, False), ("power.energy", 1000, False),
    ("system.processes", 5000, False), ("system.threads", 50_000, False),
    ("system.uptime", catalog.UPTIME_LIMIT_S, False),
])
def test_new_default_thresholds(key, value, enabled):
    threshold = catalog.get_spec(key).threshold
    assert threshold.value == value and threshold.enabled is enabled
    assert threshold.comparator is Comparator.ABOVE


def test_catalog_lookup():
    assert catalog.get_spec("cpu.usage").unit is Unit.PERCENT
    assert catalog.has_spec("network.rx") and not catalog.has_spec("nope")
    with pytest.raises(KeyError):
        catalog.get_spec("nope")


def test_default_indicators_reference_known_metrics():
    ids = [i for i, _, _ in catalog.DEFAULT_INDICATORS]
    assert ids == ["cpu", "gpu", "memory", "disk", "network", "temperature", "power"]
    for _, label, keys in catalog.DEFAULT_INDICATORS:
        assert 1 <= len(keys) <= 2 and len(label) <= 8
        assert all(catalog.has_spec(k) for k in keys)


def test_by_family_groups_everything():
    groups = catalog.by_family()
    assert sum(len(v) for v in groups.values()) == len(catalog.CATALOG)
    assert {s.key for s in groups[Family.NETWORK]} >= {"network.rx", "network.tx"}


def test_autoscale_property():
    assert not catalog.get_spec("cpu.usage").autoscale
    assert catalog.get_spec("disk.read").autoscale


# --- registry ---------------------------------------------------------------------------------
def test_registry_register_create_and_errors():
    reg: Registry[object] = Registry("thing")

    @reg.register("a")
    class A:
        def __init__(self, x=0):
            self.x = x

    assert reg.create("a", x=3).x == 3
    assert "a" in reg and len(reg) == 1 and list(reg) == ["a"] and reg.names() == ["a"]
    assert reg.items() == [("a", A)]
    reg.register("a")(A)                      # re-registering the same class is harmless
    with pytest.raises(ValueError):
        reg.register("a")(type("B", (), {}))
    with pytest.raises(KeyError, match="unknown thing"):
        reg.get("zzz")


# --- bus --------------------------------------------------------------------------------------
def test_bus_delivers_and_unsubscribes():
    bus = EventBus()
    got = []
    unsubscribe = bus.subscribe(Topic.LOG, got.append)
    assert bus.publish(Topic.LOG, 1) == 1
    unsubscribe()
    unsubscribe()                              # idempotent
    assert bus.publish(Topic.LOG, 2) == 0
    assert got == [1] and bus.subscribers(Topic.LOG) == 0


def test_bus_isolates_failing_handlers(caplog):
    bus = EventBus()
    got = []

    def boom(_):
        raise RuntimeError("boom")

    bus.subscribe(Topic.ALERT, boom)
    bus.subscribe(Topic.ALERT, got.append)
    assert bus.publish(Topic.ALERT, "x") == 1
    assert got == ["x"] and "boom" in caplog.text


def test_bus_topics_are_independent():
    bus = EventBus()
    got = []
    bus.subscribe(Topic.SAMPLES, got.append)
    bus.publish(Topic.CONFIG, "cfg")
    assert got == []


def test_bus_is_thread_safe():
    bus = EventBus()
    counter = []
    lock = threading.Lock()

    def handler(_):
        with lock:
            counter.append(1)

    bus.subscribe(Topic.LOG, handler)
    threads = [threading.Thread(target=lambda: [bus.publish(Topic.LOG, i) for i in range(200)])
               for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(counter) == 800


# --- history ----------------------------------------------------------------------------------
def test_history_ring_buffer():
    h = History(size=3)
    for i in range(5):
        h.add_poll({"cpu.usage": Sample("cpu.usage", float(i), float(i))})
    assert h.values("cpu.usage") == [2.0, 3.0, 4.0]
    assert h.latest("cpu.usage").value == 4.0
    assert h.latest("nope") is None and h.values("nope") == []
    assert h.keys() == ["cpu.usage"] and len(h.samples("cpu.usage")) == 3


def test_history_resize_and_clear():
    h = History(size=5)
    h.extend(Sample("k.x", float(i), 0) for i in range(5))
    h.resize(2)
    assert h.values("k.x") == [3.0, 4.0] and h.size == 2
    h.clear()
    assert h.keys() == []


@pytest.mark.parametrize("size", [0, 1, -5])
def test_history_rejects_tiny_sizes(size):
    with pytest.raises(ValueError):
        History(size=size)
    with pytest.raises(ValueError):
        History().resize(size)


# --- clock ------------------------------------------------------------------------------------
def test_fake_clock():
    c = FakeClock(10)
    c.advance(2.5)
    assert c.time() == c.monotonic() == 12.5
    with pytest.raises(ValueError):
        c.advance(-1)


def test_system_clock_moves_forward():
    c = SystemClock()
    a = c.monotonic()
    assert c.monotonic() >= a and c.time() > 1e9
