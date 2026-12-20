"""Tests of the GPU collector and its vendor strategies."""

from __future__ import annotations

import pytest

from systrail.collectors.base import FakeRunner
from systrail.collectors.gpu import (NVIDIA_QUERY, AmdgpuSource, GpuCollector, GpuReader,
                                     GpuReading, GpuSource, IntelSource, NvidiaSmiSource,
                                     parse_nvidia_smi)
from systrail.errors import CollectorError, CommandError

from collectors_helpers import NVIDIA_OUTPUT, by_key, copy_fixture, fixture_fs, write

NVIDIA_PCI = "/sys/bus/pci/devices/0000:02:00.0"


def test_parse_nvidia_smi():
    (reading,) = parse_nvidia_smi(NVIDIA_OUTPUT)
    assert reading == GpuReading("nvidia0", "NVIDIA RTX A500 Laptop GPU", 12.0, 25.0, 55.0, 3.9)


def test_parse_nvidia_smi_not_available_fields_and_comma_in_name():
    output = "0, Tesla, Rev. B, [N/A], [N/A], 0, [Not Supported], N/A\n\n1, GTX, 50, 1, 2, 40, 9\n"
    first, second = parse_nvidia_smi(output)
    assert first.name == "Tesla, Rev. B"
    assert first.usage is None and first.memory is None and first.temperature is None
    assert first.power is None
    assert second.ident == "nvidia1" and second.memory == 50.0


def test_parse_nvidia_smi_malformed():
    with pytest.raises(ValueError):
        parse_nvidia_smi("0, name, 1\n")


def test_nvidia_through_collector():
    runner = FakeRunner({NVIDIA_QUERY: NVIDIA_OUTPUT})
    collector = GpuCollector(fs=fixture_fs("workstation"), runner=runner)
    assert collector.available()
    samples = by_key(collector.collect(1.0))
    assert samples["gpu.usage"].value == 12.0
    assert samples["gpu.memory"].value == 25.0
    assert samples["gpu.temperature"].value == 55.0
    assert samples["gpu.power"].value == pytest.approx(3.9)
    assert samples["gpu.usage"].details == {"nvidia0": 12.0}


def test_nvidia_smi_runs_once_per_poll_even_with_two_consumers():
    runner = FakeRunner({NVIDIA_QUERY: NVIDIA_OUTPUT})
    fs = fixture_fs("workstation")
    first = GpuCollector(fs=fs, runner=runner)
    second = GpuCollector(fs=fs, runner=runner)
    assert first.reader is second.reader is GpuReader.shared(fs, runner)
    first.collect(5.0)
    second.collect(5.0)
    assert len(runner.calls) == 1
    first.collect(6.0)
    assert len(runner.calls) == 2


def test_not_installed_is_cached():
    runner = FakeRunner()
    calls = []
    original = runner.which
    runner.which = lambda program: calls.append(program) or original(program)  # type: ignore
    source = NvidiaSmiSource(fixture_fs("workstation"), runner)
    assert not source.available() and not source.available()
    assert calls == ["nvidia-smi"]


def test_suspended_nvidia_gpu_is_not_woken_up(tmp_path):
    fs = copy_fixture("workstation", tmp_path)
    write(fs, f"{NVIDIA_PCI}/power/runtime_status", "suspended\n")
    runner = FakeRunner({NVIDIA_QUERY: NVIDIA_OUTPUT})
    samples = by_key(GpuCollector(fs=fs, runner=runner).collect(1.0))
    assert runner.calls == []
    assert samples["gpu.usage"].value == 0.0
    assert set(samples) == {"gpu.usage"}


def test_nvidia_failure_alone_raises():
    runner = FakeRunner({NVIDIA_QUERY: CommandError("nvidia-smi: timed out after 3 s")})
    collector = GpuCollector(fs=fixture_fs("workstation"), runner=runner)
    with pytest.raises(CollectorError, match="timed out"):
        collector.collect(1.0)
    with pytest.raises(CollectorError):  # cached error for the same poll
        collector.reader.read(1.0)


def test_nvidia_failure_tolerated_when_amd_works():
    runner = FakeRunner({NVIDIA_QUERY: CommandError("nvidia-smi: exit status 9")})
    collector = GpuCollector(fs=fixture_fs("laptop_amd"), runner=runner)
    samples = by_key(collector.collect(1.0))
    assert samples["gpu.usage"].details == {"amd:card0": 37.0}


def test_amdgpu():
    collector = GpuCollector(fs=fixture_fs("laptop_amd"), runner=FakeRunner())
    samples = by_key(collector.collect(1.0))
    assert samples["gpu.usage"].value == 37.0
    assert samples["gpu.memory"].value == pytest.approx(25.0)
    assert samples["gpu.temperature"].value == 52.0
    assert samples["gpu.power"].value == pytest.approx(15.25)


def test_amdgpu_power_input_fallback_and_no_hwmon(tmp_path):
    fs = copy_fixture("laptop_amd", tmp_path)
    device = "/sys/class/drm/card0/device"
    import os
    os.remove(fs.path(f"{device}/hwmon/hwmon1/power1_average"))
    write(fs, f"{device}/hwmon/hwmon1/power1_input", "20000000\n")
    (reading,) = AmdgpuSource(fs, FakeRunner()).read(1.0)
    assert reading.power == pytest.approx(20.0)
    import shutil
    shutil.rmtree(fs.path(f"{device}/hwmon"))
    write(fs, f"{device}/mem_info_vram_total", "0\n")
    (reading,) = AmdgpuSource(fs, FakeRunner()).read(1.0)
    assert reading.temperature is None and reading.power is None and reading.memory is None


def test_amd_card_without_busy_file(tmp_path):
    fs = copy_fixture("laptop_amd", tmp_path)
    import os
    os.remove(fs.path("/sys/class/drm/card0/device/gpu_busy_percent"))
    source = AmdgpuSource(fs, FakeRunner())
    assert not source.available()
    assert source.read(1.0) == []


def test_connectors_are_not_cards():
    source = AmdgpuSource(fixture_fs("laptop_amd"), FakeRunner())
    assert source.drm_cards("0x1002") == ["/sys/class/drm/card0"]


def test_intel_integrated_gpu_reports_nothing():
    assert not IntelSource(fixture_fs("workstation"), FakeRunner()).available()


def test_intel_discrete_power_and_temperature(tmp_path):
    fs = copy_fixture("workstation", tmp_path)
    hwmon = "/sys/class/drm/card1/device/hwmon/hwmon12"
    write(fs, f"{hwmon}/energy1_input", "1000000\n")
    write(fs, f"{hwmon}/temp1_input", "48000\n")
    source = IntelSource(fs, FakeRunner())
    assert source.available()
    (first,) = source.read(10.0)
    assert first.power is None and first.temperature == 48.0
    write(fs, f"{hwmon}/energy1_input", "21000000\n")
    (second,) = source.read(12.0)
    assert second.power == pytest.approx(10.0)
    assert second.usage is None


class _StaticSource(GpuSource):
    """Test strategy returning canned readings."""

    vendor = "static"

    def __init__(self, readings):
        super().__init__(fixture_fs("vm_old"), FakeRunner())
        self.readings = readings

    def available(self):
        return bool(self.readings)

    def read(self, now):
        return list(self.readings)


def test_combination_rules():
    source = _StaticSource([GpuReading("a", "A", 10.0, 80.0, 50.0, 5.0),
                            GpuReading("b", "B", 70.0, 20.0, 65.0, 30.0),
                            GpuReading("c", "C")])
    samples = by_key(GpuCollector(fs=fixture_fs("vm_old"), sources=[source]).collect(1.0))
    assert samples["gpu.usage"].value == 70.0  # busiest
    assert samples["gpu.memory"].value == 80.0  # fullest
    assert samples["gpu.temperature"].value == 65.0  # hottest
    assert samples["gpu.power"].value == 35.0  # sum
    assert set(samples["gpu.power"].details) == {"a", "b"}


def test_no_gpu_source():
    collector = GpuCollector(fs=fixture_fs("vm_old"), runner=FakeRunner())
    assert not collector.available()
    assert collector.collect(1.0) == []
    assert [s.vendor for s in collector.sources] == ["nvidia", "amd", "intel"]
