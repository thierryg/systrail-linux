"""Tests of the thermal collector (temperatures, fans, drives, throttling)."""

from __future__ import annotations

import pytest

from systrail.collectors.thermal import Reading, ThermalCollector, is_sane

from collectors_helpers import by_key, copy_fixture, fixture_fs, remove, write

HW = "/sys/class/hwmon"
CPU = "/sys/devices/system/cpu"


def test_is_sane():
    assert is_sane(25.0) and is_sane(150.0)
    assert not is_sane(-40.0) and not is_sane(-273.0) and not is_sane(255.0)


def test_workstation_temperatures():
    samples = by_key(ThermalCollector(fs=fixture_fs("workstation")).collect(1.0))
    assert samples["cpu.temperature"].value == 65.0  # coretemp Package id 0
    assert samples["cpu.temperature"].details["coretemp:Core 8"] == 71.0
    hottest = samples["sensors.temperature"]
    assert hottest.value == 72.0  # x86_pkg_temp thermal zone
    assert hottest.details["nvme:Composite"] == 34.85
    assert hottest.details["zone:x86_pkg_temp"] == 72.0
    assert "iwlwifi_1:temp1" not in hottest.details  # -273 °C sentinel
    assert "acpi_sentinel:temp1" not in hottest.details  # 255 °C sentinel


def test_fans():
    fan = by_key(ThermalCollector(fs=fixture_fs("workstation")).collect(1.0))["sensors.fan"]
    assert fan.value == 3069.0
    assert fan.details == {"dell_ddv:CPU Fan": 3069.0, "dell_smm:fan1": 2950.0,
                           "dell_smm:fan2": 0.0}


def test_disk_temperature_nvme_composite():
    disk = by_key(ThermalCollector(fs=fixture_fs("workstation")).collect(1.0))
    assert disk["sensors.disk_temperature"].value == 34.85  # temp1, not Sensor 1 (36.85)
    assert disk["sensors.disk_temperature"].details == {"nvme0": 34.85}


def test_disk_temperature_drivetemp_and_nvme_without_temp1():
    samples = by_key(ThermalCollector(fs=fixture_fs("laptop_amd")).collect(1.0))
    disk = samples["sensors.disk_temperature"]
    assert disk.details == {"0:0:0:0": 41.0, "hwmon4": 52.0}
    assert disk.value == 52.0


def test_amd_prefers_tdie():
    samples = by_key(ThermalCollector(fs=fixture_fs("laptop_amd")).collect(1.0))
    assert samples["cpu.temperature"].value == 65.0
    assert samples["sensors.temperature"].value == 75.0


def test_cpu_temperature_chain():
    pick = ThermalCollector.cpu_temperature
    zones = [Reading("zone", "x86_pkg_temp", 70.0), Reading("zone", "acpitz", 40.0)]
    assert pick([Reading("k10temp", "Tctl", 80.0)], zones) == 80.0
    assert pick([Reading("zenpower", "Tdie", 60.0), Reading("zenpower", "Tctl", 80.0)], []) == 60.0
    assert pick([Reading("coretemp", "Core 0", 55.0), Reading("coretemp", "Core 1", 57.0)],
                zones) == 57.0
    assert pick([Reading("nvme", "Composite", 90.0)], zones) == 70.0
    assert pick([], [Reading("zone", "cpu-thermal", 48.0), Reading("zone", "gpu", 90.0)]) == 48.0
    assert pick([Reading("cpu_thermal", "temp1", 51.0)], []) == 51.0
    assert pick([Reading("nvme", "Composite", 40.0)], [Reading("zone", "acpitz", 30.0)]) is None


def test_multi_socket_takes_hottest_package():
    readings = [Reading("coretemp", "Package id 0", 60.0), Reading("coretemp", "Package id 1", 66.0),
                Reading("coretemp", "Core 0", 90.0)]
    assert ThermalCollector.cpu_temperature(readings, []) == 66.0


def test_fallback_to_pkg_zone_without_hwmon(tmp_path):
    fs = copy_fixture("workstation", tmp_path)
    remove(fs, HW)
    samples = by_key(ThermalCollector(fs=fs).collect(1.0))
    assert samples["cpu.temperature"].value == 72.0
    assert "sensors.fan" not in samples and "sensors.disk_temperature" not in samples


def test_old_kernel_device_name(tmp_path):
    fs = copy_fixture("vm_old", tmp_path)
    write(fs, f"{HW}/hwmon0/device/name", "coretemp")
    write(fs, f"{HW}/hwmon0/temp1_input", "50000")
    samples = by_key(ThermalCollector(fs=fs).collect(1.0))
    assert samples["cpu.temperature"].value == 50.0
    assert "coretemp:temp1" in samples["sensors.temperature"].details


def test_unreadable_sensor_is_skipped(tmp_path):
    fs = copy_fixture("vm_old", tmp_path)
    write(fs, f"{HW}/hwmon0/name", "foo")
    write(fs, f"{HW}/hwmon0/temp1_input", "")
    write(fs, f"{HW}/hwmon0/fan1_input", "garbage")
    collector = ThermalCollector(fs=fs)
    assert collector.available()
    assert collector.collect(1.0) == []


def test_unavailable_without_sensors():
    collector = ThermalCollector(fs=fixture_fs("vm_old"))
    assert not collector.available()
    assert collector.collect(1.0) == []


def test_throttle_counts_dedupe_packages():
    counts = ThermalCollector(fs=fixture_fs("workstation")).throttle_counts()
    assert counts == {"core": 100, "package": 100}


def test_throttle_counts_two_packages(tmp_path):
    fs = copy_fixture("workstation", tmp_path)
    write(fs, f"{CPU}/cpu2/topology/physical_package_id", "1\n")
    write(fs, f"{CPU}/cpu2/thermal_throttle/package_throttle_count", "7\n")
    write(fs, f"{CPU}/cpu3/topology/physical_package_id", "1\n")
    write(fs, f"{CPU}/cpu3/thermal_throttle/package_throttle_count", "7\n")
    assert ThermalCollector(fs=fs).throttle_counts()["package"] == 107


def test_throttling_rate(tmp_path):
    fs = copy_fixture("workstation", tmp_path)
    collector = ThermalCollector(fs=fs)
    assert "cpu.throttling" not in by_key(collector.collect(10.0))
    write(fs, f"{CPU}/cpu0/thermal_throttle/core_throttle_count", "30\n")  # +20
    for cpu in range(4):
        write(fs, f"{CPU}/cpu{cpu}/thermal_throttle/package_throttle_count", "110\n")  # +10
    sample = by_key(collector.collect(12.0))["cpu.throttling"]
    assert sample.value == pytest.approx(15.0)
    assert sample.details == pytest.approx({"core": 10.0, "package": 5.0})


def test_no_throttle_interface():
    assert ThermalCollector(fs=fixture_fs("laptop_amd")).throttle_counts() is None
