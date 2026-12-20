"""Tests of the battery collector."""

from __future__ import annotations

import pytest

from systrail.collectors.power import BatteryReader, PowerCollector, discharge_power

from collectors_helpers import by_key, copy_fixture, fixture_fs, remove, write

PS = "/sys/class/power_supply"


def test_hid_batteries_are_ignored():
    paths = BatteryReader(fixture_fs("laptop_amd")).battery_paths()
    assert [p.rsplit("/", 1)[1] for p in paths] == ["BAT0", "BAT1"]


def test_two_batteries_discharging():
    samples = by_key(PowerCollector(fs=fixture_fs("laptop_amd")).collect(1.0))
    assert samples["power.battery"].value == pytest.approx(57.5)  # energy weighted
    assert samples["power.battery"].details == {"BAT0": 50.0, "BAT1": 80.0}
    assert samples["power.draw"].value == pytest.approx(15.0)
    assert samples["power.draw"].details == pytest.approx({"BAT0": 12.5, "BAT1": 2.5})


def test_not_charging_draws_nothing():
    samples = by_key(PowerCollector(fs=fixture_fs("workstation")).collect(1.0))
    assert samples["power.battery"].value == 100.0
    assert samples["power.draw"].value == 0.0


def test_current_times_voltage(tmp_path):
    fs = copy_fixture("workstation", tmp_path)
    write(fs, f"{PS}/BAT0/status", "Discharging\n")
    write(fs, f"{PS}/BAT0/current_now", "-1500000\n")  # some drivers report negative values
    samples = by_key(PowerCollector(fs=fs).collect(1.0))
    assert samples["power.draw"].value == pytest.approx(1.5 * 12.048)


def test_capacity_from_energy_and_charge(tmp_path):
    fs = copy_fixture("workstation", tmp_path)
    remove(fs, f"{PS}/BAT0/capacity")
    write(fs, f"{PS}/BAT0/charge_now", "1500000\n")
    write(fs, f"{PS}/BAT0/charge_full", "2000000\n")
    battery = BatteryReader(fs).read_battery(f"{PS}/BAT0")
    assert battery.capacity == pytest.approx(75.0)
    assert battery.energy_now == 1500000


def test_capacity_is_clamped(tmp_path):
    fs = copy_fixture("workstation", tmp_path)
    write(fs, f"{PS}/BAT0/capacity", "104\n")
    assert by_key(PowerCollector(fs=fs).collect(1.0))["power.battery"].value == 100.0


def test_mean_capacity_when_energy_unknown(tmp_path):
    fs = copy_fixture("laptop_amd", tmp_path)
    remove(fs, f"{PS}/BAT1/energy_now")
    assert by_key(PowerCollector(fs=fs).collect(1.0))["power.battery"].value == \
        pytest.approx(65.0)


def test_battery_without_level(tmp_path):
    fs = copy_fixture("vm_old", tmp_path)
    write(fs, f"{PS}/BAT0/type", "Battery\n")
    samples = by_key(PowerCollector(fs=fs).collect(1.0))
    assert set(samples) == {"power.draw"}
    assert BatteryReader(fs).read_battery(f"{PS}/BAT0").status == "Unknown"


def test_discharge_power_helper():
    batteries = BatteryReader(fixture_fs("laptop_amd")).batteries()
    assert discharge_power(batteries) == pytest.approx({"BAT0": 12.5, "BAT1": 2.5})


def test_power_available():
    assert PowerCollector(fs=fixture_fs("laptop_amd")).available()
    assert not PowerCollector(fs=fixture_fs("vm_old")).available()
    assert PowerCollector(fs=fixture_fs("vm_old")).collect(1.0) == []
