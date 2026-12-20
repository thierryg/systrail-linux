"""Tests of the Machine, Processor and Memory providers."""

from __future__ import annotations

from systrail.collectors.base import FakeRunner
from systrail.inventory.providers.machine import MachineProvider, chassis_name, clean
from systrail.inventory.providers.memory import (MemoryProvider, parse_dmidecode_memory,
                                                 parse_meminfo, parse_swaps)
from systrail.inventory.providers.processor import (ProcessorProvider, cpu_topology, parse_cpuinfo,
                                                    parse_size)
from systrail.collectors.base import SysFS
from inventory_helpers import build, values, write_tree


# ------------------------------------------------------------------------------------ machine
def test_dell_machine():
    node = build(MachineProvider(), "dell-precision")
    assert node.find("Vendor").value == "Dell Inc."
    assert node.find("Product").value == "Precision 3480"
    assert node.find("Version") is None                      # empty product_version skipped
    assert node.find("Chassis").value == "Notebook"
    assert node.find("Board").value == "Dell Inc. 0NJR40"
    assert node.find("Firmware").value == "Dell Inc. 1.32.0"
    assert node.find("Firmware", "Date").value == "05/27/2026"
    assert node.find("Serial number") is None                # root-only file absent


def test_amd_machine_serial_when_readable():
    node = build(MachineProvider(), "amd-laptop")
    assert node.find("Serial number").value == "PF0ABCDE"
    assert node.find("Version").value == "ThinkPad T14s Gen 4"


def test_vm_machine_without_board():
    node = build(MachineProvider(), "qemu-vm")
    assert node.find("Vendor").value == "QEMU"
    assert node.find("Board") is None
    assert node.find("Chassis").value == "Other"


def test_device_tree_machine(tmp_path):
    write_tree(tmp_path, {"/proc/device-tree/model": "Raspberry Pi 4 Model B Rev 1.4\x00"})
    assert build(MachineProvider(), tmp_path).find("Model").value == "Raspberry Pi 4 Model B Rev 1.4"


def test_no_dmi(tmp_path):
    assert build(MachineProvider(), tmp_path).find("DMI").value == "not available"


def test_chassis_and_placeholders():
    assert chassis_name(3) == "Desktop" and chassis_name(99) == "Type 99" and chassis_name(None) == ""
    assert clean("To Be Filled By O.E.M.") == "" and clean(" Dell ") == "Dell"


# ---------------------------------------------------------------------------------- processor
def test_dell_processor_topology_and_features():
    node = build(ProcessorProvider(), "dell-precision")
    assert node.find("Model").value == "13th Gen Intel(R) Core(TM) i7-1360P"
    assert node.find("Vendor").value == "GenuineIntel"
    assert (node.find("Sockets").value, node.find("Cores").value, node.find("Threads").value) == \
        ("1", "12", "16")
    assert node.find("Frequency").value == "400 MHz - 5.00 GHz"
    assert node.find("Governor").value == "powersave"
    assert node.find("Cache", "L1d").value == "48 KiB"
    assert node.find("Cache", "L3").value == "18 MiB"
    assert node.find("Hardware virtualization").value == "VT-x"
    assert "sha_ni" in node.find("Notable flags").value
    assert node.find("Microcode").value == "0x6134"
    vulns = node.find("Vulnerabilities")
    assert vulns.value == "0 vulnerable / 4"
    assert vulns.find("meltdown").value == "Not affected"


def test_amd_processor():
    node = build(ProcessorProvider(), "amd-laptop")
    assert node.find("Hardware virtualization").value == "AMD-V"
    assert "avx512f" in node.find("Notable flags").value
    assert node.find("Cores").value == "8" and node.find("Threads").value == "16"
    assert node.find("Vulnerabilities").value == "1 vulnerable / 3"


def test_vm_processor_without_cpufreq():
    node = build(ProcessorProvider(), "qemu-vm")
    assert node.find("Frequency") is None
    assert node.find("Sockets").value == "2"
    assert "hypervisor" in node.find("Notable flags").value


def test_arm_cpuinfo_with_sysfs_topology(tmp_path):
    files = {"/proc/cpuinfo": "processor\t: 0\nBogoMIPS\t: 108.00\nFeatures\t: fp asimd\n\n"
                              "processor\t: 1\nBogoMIPS\t: 108.00\n\nHardware\t: BCM2835\n"
                              "Model\t\t: Raspberry Pi 4 Model B\n"}
    for cpu in (0, 1):
        files[f"/sys/devices/system/cpu/cpu{cpu}/topology/physical_package_id"] = "0"
        files[f"/sys/devices/system/cpu/cpu{cpu}/topology/core_id"] = str(cpu)
    node = build(ProcessorProvider(), write_tree(tmp_path, files))
    assert node.find("Model").value == "Raspberry Pi 4 Model B"
    assert (node.find("Sockets").value, node.find("Cores").value, node.find("Threads").value) == \
        ("1", "2", "2")


def test_missing_cpuinfo_reports_error(tmp_path):
    node = build(ProcessorProvider(), tmp_path)
    assert node.find("Error") is not None


def test_parse_helpers():
    assert parse_size("48K") == 49152 and parse_size("2M") == 2 * 1024 ** 2
    assert parse_size("junk") is None
    blocks = parse_cpuinfo("processor : 0\na : 1\n\nprocessor : 1\n")
    assert len(blocks) == 2 and blocks[0]["a"] == "1"
    assert cpu_topology(SysFS("/nonexistent"), []) == (0, 0, 0)


# ------------------------------------------------------------------------------------- memory
def test_dell_memory():
    node = build(MemoryProvider(), "dell-precision")
    assert node.find("Total RAM").value == "38.8 GiB"
    assert node.find("Swap").value == "1.9 GiB"
    assert node.find("Swap devices", "/dev/dm-2").value.startswith("partition, 1.9 GiB")
    assert node.find("Transparent huge pages").value == "madvise"
    assert node.find("Memory modules") is None


def test_amd_memory_zram_and_hugepages():
    node = build(MemoryProvider(), "amd-laptop")
    zram = node.find("zram")
    assert zram.value == "zram0: 8.0 GiB"
    assert zram.find("Compression").value == "zstd"
    assert zram.find("Stored").value == "1.0 MiB -> 256.0 KiB"
    assert node.find("Huge pages").value == "4 x 2.0 MiB"


def test_vm_memory_without_swap():
    node = build(MemoryProvider(), "qemu-vm")
    assert node.find("Swap").value == "none"
    assert node.find("Swap devices") is None


DMIDECODE = """# dmidecode 3.3
Handle 0x0040, DMI type 17, 92 bytes
Memory Device
\tSize: 16 GB
\tLocator: DIMM A
\tType: DDR5
\tSpeed: 5600 MT/s
\tManufacturer: Samsung
\tPart Number: M425R2GA3BB0-CWMOD

Handle 0x0041, DMI type 17, 92 bytes
Memory Device
\tSize: No Module Installed
\tLocator: DIMM B
"""


def test_dimms_when_dmidecode_works():
    node = build(MemoryProvider(), "dell-precision", runner=FakeRunner({"dmidecode": DMIDECODE}))
    modules = node.find("Memory modules")
    assert modules.value == "1"
    assert modules.find("DIMM A").value == "16 GB DDR5 5600 MT/s Samsung M425R2GA3BB0-CWMOD"


def test_parse_memory_helpers():
    assert parse_meminfo("MemTotal: 2 kB\nHugePages_Total: 3\nbad line\n") == \
        {"MemTotal": 2048, "HugePages_Total": 3}
    assert parse_swaps("Filename Type Size Used Priority\n/swap\\040file file 10 0 -2\n")[0]["name"] \
        == "/swap file"
    assert len(parse_dmidecode_memory(DMIDECODE)) == 1
    assert values(build(MemoryProvider(), "qemu-vm"), "Huge pages") == ["0"]
