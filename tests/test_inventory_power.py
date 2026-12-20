"""Tests of the Sensors, Power and Kernel providers."""

from __future__ import annotations

import os

import pytest

from systrail.inventory.providers.kernel import KernelProvider, cgroup_version, decode_taint
from systrail.inventory.providers.power import (RAPL_HINT, PowerProvider, battery_health,
                                                format_window)
from systrail.inventory.providers.sensors import (SensorsProvider, format_microwatts,
                                                  format_millicelsius)
from systrail.collectors.base import SysFS
from inventory_helpers import INVENTORY_FIXTURES, build, is_root, values, write_tree


# ------------------------------------------------------------------------------------ sensors
def test_dell_sensors_chips():
    node = build(SensorsProvider(), "dell-precision")
    chips = [n.value for n in node.children if n.title == "Chip"]
    assert chips[0] == "AC (hwmon0)" and "coretemp (hwmon7)" in chips
    coretemp = next(n for n in node.children if n.value.startswith("coretemp"))
    temps = values(coretemp, "Temperature")
    assert temps[0] == "Package id 0: 62.0 °C (max 100.0 °C, crit 100.0 °C)"
    assert temps[-1].startswith("Core 8:")                     # natural channel order
    nvme = next(n for n in node.children if n.value.startswith("nvme"))
    assert nvme.find("Driver").value == "nvme"
    assert values(nvme, "Temperature")[1] == "Sensor 1: 34.9 °C"   # absurd max dropped
    ddv = next(n for n in node.children if n.value.startswith("dell_ddv"))
    assert values(ddv, "Temperature") == ["CPU: 64.0 °C"]          # max 0 dropped
    assert values(ddv, "Fan") == ["CPU Fan: 3165 RPM"]
    smm = next(n for n in node.children if n.value.startswith("dell_smm"))
    assert values(smm, "Fan") == ["fan1: 3165 RPM (min 0, max 3900, target 3900)"]
    ucsi = next(n for n in node.children if n.value.startswith("ucsi"))
    assert values(ucsi, "Voltage") == ["in0: 20.000 V"]


def test_dell_thermal_zones_and_cooling():
    node = build(SensorsProvider(), "dell-precision")
    zones = node.find("Thermal zones")
    assert [z.title for z in zones.children] == ["thermal_zone0", "thermal_zone2", "thermal_zone10"]
    chrg = zones.find("thermal_zone0")
    assert chrg.value == "CHRG: 39.0 °C"
    assert chrg.find("Policy").value == "user_space"
    assert values(chrg, "Trip point") == ["critical 127.0 °C", "passive 60.0 °C"]  # -274 dropped
    cooling = node.find("Cooling devices")
    assert cooling.value == "3"
    assert cooling.find("cooling_device16").value == "dell-smm-fan1: state 1/2"


def test_amd_power_input_and_voltage():
    node = build(SensorsProvider(), "amd-laptop")
    amdgpu = next(n for n in node.children if n.value.startswith("amdgpu"))
    assert values(amdgpu, "Power") == ["PPT: 6.03 W"]
    assert values(amdgpu, "Voltage") == ["vddgfx: 1.450 V"]


def test_no_sensors(tmp_path):
    assert build(SensorsProvider(), tmp_path).find("Sensors").value == "none detected"


def test_sensor_formatters():
    assert format_millicelsius(45500) == "45.5 °C"
    assert format_millicelsius(-274000) == "" and format_millicelsius(None) == ""
    assert format_microwatts(28000000) == "28.00 W" and format_microwatts(None) == ""


# -------------------------------------------------------------------------------------- power
def test_dell_power():
    node = build(PowerProvider(), "dell-precision")
    assert node.find("AC adapter").value == "AC: online"
    battery = node.find("Battery")
    assert battery.value == "BAT0: SMP DELL 9HKT53A"
    assert battery.find("Health").value == "79 % (3.7 Ah / 4.7 Ah)"
    assert battery.find("Cycle count").value == "4"
    assert battery.find("Charge").value == "100 %"
    usb = node.find("USB power source")
    assert usb.value == "ucsi-source-psy-USBC000:001: online"
    assert usb.find("USB type").value == "PD"
    assert usb.find("Maximum power").value == "130.0 W"


def test_dell_rapl_domains():
    node = build(PowerProvider(), "dell-precision")
    rapl = node.find("RAPL domains")
    assert rapl.value == "4"
    assert values(rapl, "Domain") == ["intel-rapl:0: package-0", "intel-rapl:0:0: core",
                                      "intel-rapl:0:1: uncore", "intel-rapl:1: psys"]
    package = rapl.find("Domain")
    assert package.find("Enabled").value == "yes"
    assert values(package, "Power limit") == ["long_term: 28.00 W over 28.0 s",
                                              "short_term: 64.00 W over 2.44 ms",
                                              "peak_power: 126.00 W"]
    assert package.find("Energy counter").value == "readable"


@pytest.mark.skipif(is_root(), reason="root can read any file")
def test_rapl_energy_root_only(tmp_path):
    write_tree(tmp_path, {"/sys/class/powercap/intel-rapl:0/name": "package-0",
                          "/sys/class/powercap/intel-rapl:0/energy_uj": "1"})
    energy = tmp_path / "sys/class/powercap/intel-rapl:0/energy_uj"
    os.chmod(energy, 0)
    try:
        node = build(PowerProvider(), tmp_path)
    finally:
        os.chmod(energy, 0o644)
    assert node.find("RAPL domains", "Domain", "Energy counter").value == RAPL_HINT


def test_rapl_energy_missing(tmp_path):
    write_tree(tmp_path, {"/sys/class/powercap/intel-rapl:0/name": "package-0"})
    node = build(PowerProvider(), tmp_path)
    assert node.find("RAPL domains", "Domain", "Energy counter").value == "not available"


def test_dell_cpu_power_management():
    section = build(PowerProvider(), "dell-precision").find("CPU power management")
    assert section.find("Scaling driver").value == "intel_pstate"
    assert section.find("Energy performance preference").value == "balance_performance"
    assert section.find("intel_pstate").value == "active"
    assert section.find("Turbo boost").value == "enabled"
    assert section.find("PCIe ASPM policy").value == "default"
    assert section.find("Platform profile") is None


def test_amd_power_profile_battery_energy_and_peripheral():
    node = build(PowerProvider(), "amd-laptop")
    assert node.find("AC adapter").value == "ADP1: offline"
    batteries = [n for n in node.children if n.title == "Battery"]
    assert batteries[0].find("Health").value == "88 % (50.0 Wh / 57.0 Wh)"
    assert batteries[0].find("Power draw").value == "7.52 W"
    assert batteries[1].find("Scope").value == "peripheral"
    cpu = node.find("CPU power management")
    assert cpu.find("amd_pstate").value == "active"
    assert cpu.find("Turbo boost").value == "enabled"
    assert cpu.find("Platform profile").value == "balanced"
    assert cpu.find("Platform profile", "Choices").value == "low-power balanced performance"
    assert cpu.find("PCIe ASPM policy").value == "powersave"
    assert node.find("RAPL domains") is None


def test_vm_power_has_no_battery():
    node = build(PowerProvider(), "qemu-vm")
    assert node.find("Battery").value == "none"
    assert node.find("CPU power management") is None


def test_power_helpers():
    assert format_window(27983872) == "28.0 s" and format_window(976) == "0.976 ms"
    assert battery_health(SysFS(str(INVENTORY_FIXTURES / "qemu-vm")), "/nope") is None


# ------------------------------------------------------------------------------------- kernel
def test_dell_kernel():
    node = build(KernelProvider(), "dell-precision")
    assert node.find("Loaded modules").value == "5"
    assert node.find("Command line").value.startswith("BOOT_IMAGE=/vmlinuz-6.8.0-149-generic")
    assert node.find("Tainted").value == "4097: P O (proprietary module, out-of-tree module)"
    assert node.find("Control groups").value == "v2 (unified)"
    sysctl = node.find("Sysctl")
    assert sysctl.find("vm.swappiness").value == "60"
    assert sysctl.find("kernel.dmesg_restrict").value == "1"
    assert sysctl.find("fs.file-max").value == "9223372036854775807"


def test_vm_kernel_hybrid_cgroups_and_no_sysctl():
    node = build(KernelProvider(), "qemu-vm")
    assert node.find("Control groups").value == "hybrid (v1 + v2)"
    assert node.find("Tainted").value == "0 (not tainted)"
    assert node.find("Sysctl") is None


def test_kernel_helpers():
    assert decode_taint(0) == "0 (not tainted)"
    assert decode_taint(1 << 13).startswith("8192: E")
    assert decode_taint(1 << 30) == str(1 << 30)
    assert cgroup_version("cgroup /sys/fs/cgroup/cpu cgroup rw 0 0\n") == "v1"
    assert cgroup_version("") == "unknown"
