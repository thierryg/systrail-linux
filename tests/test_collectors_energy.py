"""Tests of the energy collector (RAPL, best-estimate system power, energy integration)."""

from __future__ import annotations

import pytest

from systrail.collectors.base import FakeRunner
from systrail.collectors.energy import (MAX_INTEGRATION_GAP_S, RAPL_ROOT_ONLY, EnergyCollector,
                                        RaplReader)
from systrail.collectors.gpu import GpuReader, GpuReading, GpuSource
from systrail.core.clock import FakeClock

from collectors_helpers import by_key, copy_fixture, fixture_fs, remove, write

PC = "/sys/class/powercap"
PS = "/sys/class/power_supply"


def denied(path: str) -> int:
    raise PermissionError(13, "Permission denied", path)


class _Gpu(GpuSource):
    vendor = "fake"

    def __init__(self, fs, power):
        super().__init__(fs, FakeRunner())
        self.power = power

    def available(self):
        return self.power is not None

    def read(self, now):
        return [GpuReading("g0", "G", power=self.power)]


def _collector(fs, gpu_power=None, read_energy=None):
    gpu = GpuReader(fs, FakeRunner(), [_Gpu(fs, gpu_power)])
    return EnergyCollector(fs=fs, runner=FakeRunner(), read_energy=read_energy, gpu_reader=gpu)


def _set_energy(fs, zone, value):
    write(fs, f"{PC}/{zone}/energy_uj", f"{value}\n")


def test_discover_domains():
    domains = RaplReader(fixture_fs("workstation")).discover()
    keys = [(d.key, d.interface, d.top_level) for d in domains]
    assert ("package-0", "intel-rapl", True) in keys
    assert ("package-0/core", "intel-rapl", False) in keys
    assert ("package-0/uncore", "intel-rapl", False) in keys
    assert ("psys", "intel-rapl", True) in keys
    assert ("package-0", "intel-rapl-mmio", True) in keys
    assert all(d.max_range_uj == 262143328850 for d in domains)


def test_mmio_duplicate_is_skipped_when_msr_readable():
    values = RaplReader(fixture_fs("workstation")).sample_energy()
    assert sorted(d.interface for d in values if d.key == "package-0") == ["intel-rapl"]


def test_mmio_used_when_msr_unreadable():
    def reader(path):
        if "intel-rapl-mmio" in path:
            return 5
        raise PermissionError(path)
    values = RaplReader(fixture_fs("workstation"), reader).sample_energy()
    assert [(d.key, d.interface) for d in values] == [("package-0", "intel-rapl-mmio")]


def test_rapl_power_and_details(tmp_path):
    fs = copy_fixture("workstation", tmp_path)
    collector = _collector(fs)
    first = by_key(collector.collect(100.0))
    assert "power.cpu" not in first and "power.total" not in first and "power.energy" not in first
    _set_energy(fs, "intel-rapl:0", 1000000000 + 30000000)   # +30 J in 2 s
    _set_energy(fs, "intel-rapl:0:0", 400000000 + 20000000)
    _set_energy(fs, "intel-rapl:0:1", 50000000 + 2000000)
    _set_energy(fs, "intel-rapl:1", 3000000000 + 80000000)
    samples = by_key(collector.collect(102.0))
    assert samples["power.cpu"].value == pytest.approx(15.0)
    assert samples["power.cpu"].details == pytest.approx(
        {"package-0": 15.0, "package-0/core": 10.0, "package-0/uncore": 1.0})
    assert samples["power.platform"].value == pytest.approx(40.0)
    assert samples["power.total"].details == pytest.approx({"psys": 40.0})
    assert samples["power.energy"].value == 0.0
    assert collector.unavailable_reason == ""


def test_counter_wrap_uses_max_range(tmp_path):
    fs = copy_fixture("laptop_amd", tmp_path)
    reader = RaplReader(fs)
    reader.read(0.0)
    _set_energy(fs, "intel-rapl:0", 1000000)  # wrapped: 5 J -> 65532.61 J range -> 1 J
    watts, readable = reader.read(1.0)
    assert readable
    (value,) = watts.values()
    assert value == pytest.approx((1000000 + 65532610987 - 5000000) / 1e6)


def test_counter_decrease_without_range_is_skipped(tmp_path):
    fs = copy_fixture("laptop_amd", tmp_path)
    remove(fs, f"{PC}/intel-rapl:0/max_energy_range_uj")
    reader = RaplReader(fs)
    reader.read(0.0)
    _set_energy(fs, "intel-rapl:0", 1)
    assert reader.read(1.0) == ({}, True)


def test_permission_denied_sets_reason_but_keeps_battery_total():
    collector = _collector(fixture_fs("laptop_amd"), read_energy=denied)
    assert collector.available()
    assert collector.unavailable_reason == RAPL_ROOT_ONLY
    samples = by_key(collector.collect(1.0))
    assert "power.cpu" not in samples
    assert samples["power.total"].details == pytest.approx({"battery": 15.0})
    assert samples["power.energy"].value == 0.0


def test_permission_denied_without_other_source(tmp_path):
    fs = copy_fixture("workstation", tmp_path)
    collector = _collector(fs, read_energy=denied)
    for name in ("BAT0", "AC", "ucsi-source-psy-USBC000:001"):
        remove(fs, f"{PS}/{name}")
    assert not collector.available()
    assert "root" in collector.unavailable_reason
    assert collector.collect(1.0) == []


def test_total_falls_back_to_cpu_plus_gpu(tmp_path):
    fs = copy_fixture("workstation", tmp_path)
    remove(fs, f"{PC}/intel-rapl:1")  # no psys; battery not discharging
    collector = _collector(fs, gpu_power=4.0)
    collector.collect(0.0)
    _set_energy(fs, "intel-rapl:0", 1000000000 + 10000000)
    samples = by_key(collector.collect(1.0))
    assert samples["power.total"].value == pytest.approx(14.0)
    assert samples["power.total"].details == pytest.approx({"cpu": 10.0, "gpu": 4.0})
    assert "power.platform" not in samples


def test_total_gpu_only_without_rapl(tmp_path):
    fs = copy_fixture("workstation", tmp_path)
    remove(fs, PC)
    samples = by_key(_collector(fs, gpu_power=3.9).collect(0.0))
    assert samples["power.total"].details == {"gpu": 3.9}


def test_total_waits_for_first_rapl_rate():
    collector = _collector(fixture_fs("workstation"), gpu_power=3.0)
    assert "power.total" not in by_key(collector.collect(0.0))


def test_battery_preferred_over_cpu_gpu_and_failing_gpu_ignored(tmp_path):
    class Broken(_Gpu):
        def read(self, now):
            raise OSError("driver error")
    fs = copy_fixture("workstation", tmp_path)
    remove(fs, PC)
    gpu = GpuReader(fs, FakeRunner(), [Broken(fs, 1.0)])
    collector = EnergyCollector(fs=fs, runner=FakeRunner(), gpu_reader=gpu)
    assert collector.collect(0.0) == []
    write(fs, f"{PS}/BAT0/status", "Discharging\n")
    write(fs, f"{PS}/BAT0/current_now", "1000000\n")
    samples = by_key(collector.collect(1.0))
    assert samples["power.total"].details == pytest.approx({"battery": 12.048})


def test_energy_trapezoidal_integration(tmp_path):
    fs = copy_fixture("workstation", tmp_path)
    remove(fs, PC)
    source = _Gpu(fs, 10.0)
    collector = EnergyCollector(fs=fs, runner=FakeRunner(), clock=FakeClock(),
                                gpu_reader=GpuReader(fs, FakeRunner(), [source]))
    assert by_key(collector.collect(0.0))["power.energy"].value == 0.0
    source.power = 30.0
    # (10 + 30) / 2 W during 60 s = 1200 J = 1/3 Wh
    assert by_key(collector.collect(60.0))["power.energy"].value == pytest.approx(1 / 3)
    collector2 = EnergyCollector(fs=fs, runner=FakeRunner(),
                                 gpu_reader=GpuReader(fs, FakeRunner(), [_Gpu(fs, 36.0)]))
    collector2.collect(0.0)
    collector2.collect(50.0)
    assert by_key(collector2.collect(100.0))["power.energy"].value == pytest.approx(1.0)
    assert collector2.energy_wh == pytest.approx(1.0)


def test_energy_skips_long_gaps_and_missing_totals(tmp_path):
    fs = copy_fixture("workstation", tmp_path)
    remove(fs, PC)
    source = _Gpu(fs, 36.0)
    collector = EnergyCollector(fs=fs, runner=FakeRunner(),
                                gpu_reader=GpuReader(fs, FakeRunner(), [source]))
    collector.collect(0.0)
    collector.collect(MAX_INTEGRATION_GAP_S + 100.0)  # suspend: not integrated
    assert collector.energy_wh == 0.0
    source.power = None  # GPU vanished: no total this poll
    samples = by_key(collector.collect(MAX_INTEGRATION_GAP_S + 110.0))
    assert "power.total" not in samples
    assert samples["power.energy"].value == 0.0  # still reported once a total was seen
    source.power = 36.0
    collector.collect(MAX_INTEGRATION_GAP_S + 120.0)  # restarts after the gap
    collector.collect(MAX_INTEGRATION_GAP_S + 220.0)
    assert collector.energy_wh == pytest.approx(1.0)


def test_unreadable_counter_content_is_ignored(tmp_path):
    fs = copy_fixture("laptop_amd", tmp_path)
    _set_energy(fs, "intel-rapl:0", "garbage")
    reader = RaplReader(fs)
    assert not reader.readable()
    assert not reader.permission_denied


def test_domains_without_name_are_ignored(tmp_path):
    fs = copy_fixture("laptop_amd", tmp_path)
    write(fs, f"{PC}/intel-rapl:7/energy_uj", "1\n")
    assert [d.key for d in RaplReader(fs).discover()] == ["package-0"]
