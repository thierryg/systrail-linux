"""Tests of systrail.inventory.base (context, helpers, Provider error isolation)."""

from __future__ import annotations

from systrail.collectors.base import FakeRunner, SysFS
from systrail.errors import CommandError
from systrail.inventory.base import (ERROR_TITLE, InventoryContext, Provider, bracketed,
                                     device_driver, format_frequency_khz, natural_sorted,
                                     normalize_pci_slot, parse_lspci_mm, read_uevent)
from inventory_helpers import write_tree

LSPCI = '''00:02.0 "VGA compatible controller [0300]" "Intel Corporation [8086]" "Device [a7a0]" -r04 "Dell [1028]" "Device [0c02]"
00:14.0 "USB controller [0c03]" "Intel Corporation [8086]" "Alder Lake PCH USB 3.2 xHCI Host Controller [51ed]" -r01 -p30 "Dell [1028]" "Device [0c02]"
02:00.0 "3D controller [0302]" "NVIDIA Corporation [10de]" "Device [25bb]" -ra1 "Dell [1028]" "Device [0c02]"
garbage "unterminated
'''


def test_parse_lspci_mm():
    names = parse_lspci_mm(LSPCI)
    assert set(names) == {"0000:00:02.0", "0000:00:14.0", "0000:02:00.0"}
    usb = names["0000:00:14.0"]
    assert usb["class"] == "USB controller" and usb["class_id"] == "0c03"
    assert usb["device"] == "Alder Lake PCH USB 3.2 xHCI Host Controller"
    assert names["0000:02:00.0"]["vendor_id"] == "10de"


def test_normalize_pci_slot():
    assert normalize_pci_slot("02:00.0") == "0000:02:00.0"
    assert normalize_pci_slot("00000000:02:00.0") == "0000:02:00.0"
    assert normalize_pci_slot("0000:00:02.0") == "0000:00:02.0"


def test_bracketed():
    assert bracketed("none [mq-deadline] kyber") == "mq-deadline"
    assert bracketed("plain") == "plain"
    assert bracketed(None) == ""


def test_format_frequency():
    assert format_frequency_khz(400000) == "400 MHz"
    assert format_frequency_khz(5000000) == "5.00 GHz"


def test_natural_sorted():
    assert natural_sorted(["z10", "z2", "z1"]) == ["z1", "z2", "z10"]


def test_read_uevent_and_driver(tmp_path):
    fs = SysFS(str(write_tree(tmp_path, {"/sys/dev/a/uevent": "DRIVER=e1000e\nPCI_SLOT_NAME=x\nnoise\n"})))
    assert read_uevent(fs, "/sys/dev/a") == {"DRIVER": "e1000e", "PCI_SLOT_NAME": "x"}
    assert device_driver(fs, "/sys/dev/a") == "e1000e"
    assert read_uevent(fs, "/sys/missing") == {}


def test_device_driver_from_symlink(tmp_path):
    write_tree(tmp_path, {"/sys/bus/pci/drivers/nvidia": None, "/sys/dev/b": None})
    (tmp_path / "sys/dev/b/driver").symlink_to("../../bus/pci/drivers/nvidia")
    assert device_driver(SysFS(str(tmp_path)), "/sys/dev/b") == "nvidia"


def test_device_driver_none(tmp_path):
    assert device_driver(SysFS(str(tmp_path)), "/sys/dev/none") == ""


def test_run_optional_missing_and_failing_tool():
    ctx = InventoryContext(fs=SysFS("/nonexistent"), runner=FakeRunner({
        "ok": "out", "bad": CommandError("bad: exit status 1")}), env={})
    assert ctx.run_optional(["ok"]) == "out"
    assert ctx.run_optional(["bad"]) is None
    assert ctx.run_optional(["absent"]) is None


def test_pci_names_cached():
    runner = FakeRunner({"lspci": LSPCI})
    ctx = InventoryContext(fs=SysFS("/nonexistent"), runner=runner, env={})
    assert ctx.pci_names is ctx.pci_names
    assert len(runner.calls) == 1


def test_pci_names_without_lspci():
    assert InventoryContext(fs=SysFS("/x"), runner=FakeRunner({}), env={}).pci_names == {}


class Exploding(Provider):
    name = "boom"
    title = "Boom"

    def populate(self, node, ctx):
        node.add("Partial", "kept")
        raise OSError(5, "Input/output error")


def test_provider_failure_becomes_error_node():
    node = Exploding().build(InventoryContext(fs=SysFS("/x"), runner=FakeRunner({}), env={}))
    assert node.title == "Boom"
    assert node.find("Partial").value == "kept"
    error = node.find(ERROR_TITLE)
    assert error is not None and "Input/output error" in error.value and "OSError" in error.value
