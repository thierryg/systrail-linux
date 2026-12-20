"""Registry-level tests: catalog coverage, uniqueness, factory and real-machine smoke test."""

from __future__ import annotations

import os
import time

import pytest

import systrail.collectors  # noqa: F401  - registers the collectors
from systrail.collectors.base import COLLECTORS, Collector, FakeRunner, SysFS, build_collectors
from systrail.core import catalog
from systrail.errors import CollectorError

from collectors_helpers import NVIDIA_OUTPUT, SCENARIOS, fixture_fs

EXPECTED_NAMES = {"cpu", "load", "thermal", "gpu", "memory", "disk", "network", "filesystem",
                  "pressure", "power", "energy", "system"}


def test_every_catalog_key_is_produced_by_exactly_one_collector():
    owners = {}
    for name, cls in COLLECTORS.items():
        for key in cls.keys:
            assert key not in owners, f"{key} produced by {owners[key]} and {name}"
            owners[key] = name
    assert set(owners) == set(catalog.keys())
    assert len(owners) == len(catalog.CATALOG) == 46


def test_registered_collectors():
    assert set(COLLECTORS.names()) == EXPECTED_NAMES


@pytest.mark.parametrize("name", sorted(EXPECTED_NAMES))
def test_collector_class_contract(name):
    cls = COLLECTORS.get(name)
    assert issubclass(cls, Collector)
    assert cls.name == name
    assert cls.keys and len(set(cls.keys)) == len(cls.keys)
    assert cls.__doc__ and cls.__module__.startswith("systrail.collectors.")
    for key in cls.keys:
        assert catalog.has_spec(key)


@pytest.mark.parametrize("name", sorted(EXPECTED_NAMES))
def test_collector_on_empty_root_is_unavailable_or_fails_cleanly(name, tmp_path):
    collector = COLLECTORS.create(name, fs=SysFS(str(tmp_path)), runner=FakeRunner())
    assert collector.available() is False
    try:
        samples = collector.collect(1000.0)
    except CollectorError as exc:
        assert exc.collector == name
    else:
        assert samples == []


def test_specs_match_keys():
    collector = COLLECTORS.create("memory", fs=SysFS("/nonexistent"))
    assert [spec.key for spec in collector.specs()] == list(collector.keys)


def test_sample_helper_rejects_undeclared_key():
    collector = COLLECTORS.create("load", fs=SysFS("/nonexistent"))
    with pytest.raises(CollectorError):
        collector.sample("cpu.usage", 1.0, 0.0)


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_build_collectors_on_fixtures_produces_valid_samples(scenario):
    runner = FakeRunner({"nvidia-smi": NVIDIA_OUTPUT})
    collectors = build_collectors(fs=fixture_fs(scenario), runner=runner)
    assert collectors
    seen = set()
    for now in (1000.0, 1002.0):
        for collector in collectors:
            if collector.name == "filesystem":
                continue  # statvfs would query the test machine's own mountpoints
            for sample in collector.collect(now):
                assert sample.key in collector.keys
                assert sample.timestamp == now
                assert sample.value == sample.value  # not NaN
                assert all(isinstance(v, float) for v in sample.details.values())
                seen.add(sample.key)
    assert "memory.usage" in seen and "cpu.load1" in seen


def test_build_collectors_keeps_unavailable_when_asked(tmp_path):
    every = build_collectors(fs=SysFS(str(tmp_path)), runner=FakeRunner(), only_available=False)
    assert {c.name for c in every} == EXPECTED_NAMES
    assert build_collectors(fs=SysFS(str(tmp_path)), runner=FakeRunner()) == []


def test_vm_scenario_availability():
    names = {c.name for c in build_collectors(fs=fixture_fs("vm_old"), runner=FakeRunner())}
    assert {"cpu", "load", "memory", "disk", "network", "filesystem", "system"} <= names
    assert not names & {"thermal", "gpu", "power", "pressure", "energy"}


@pytest.mark.skipif(not os.path.exists("/proc/stat"), reason="needs a Linux /proc")
def test_smoke_real_machine():
    """Build the collectors on the running machine and poll twice: nothing may crash."""
    collectors = build_collectors()
    assert collectors
    keys = set(catalog.keys())
    for _ in range(2):
        now = time.time()
        for collector in collectors:
            try:
                samples = collector.collect(now)
            except CollectorError:
                continue  # e.g. nvidia-smi present but failing: reported, not a crash
            for sample in samples:
                assert sample.key in keys
        time.sleep(0.2)
