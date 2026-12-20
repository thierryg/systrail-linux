"""Tests of systrail.inventory.builder (Builder, registry, error isolation, live smoke test)."""

from __future__ import annotations

import pytest

from systrail.collectors.base import FakeRunner, SysFS
from systrail.inventory import (DEFAULT_SECTIONS, PROVIDERS, InventoryBuilder, InventoryNode,
                                Provider, collect_inventory, export_inventory)
from inventory_helpers import fake_statvfs, fake_uname, machine_fs, make_ctx

MAIN_SECTIONS = ["Operating system", "Machine", "Processor", "Memory", "Graphics", "Storage",
                 "Network", "PCI devices", "USB devices", "Sensors", "Power", "Kernel"]


def collect(machine: str, **kwargs):
    return collect_inventory(machine_fs(machine), FakeRunner({}), {}, uname=fake_uname,
                             statvfs=fake_statvfs, **kwargs)


@pytest.mark.parametrize("machine", ["dell-precision", "amd-laptop", "qemu-vm"])
def test_full_inventory_on_fixtures(machine):
    root = collect(machine)
    assert root.title == "System"
    assert [child.title for child in root.children] == MAIN_SECTIONS
    assert root.find_all("Error") == []


def test_every_default_section_is_registered():
    import systrail.inventory.providers  # noqa: F401
    assert set(DEFAULT_SECTIONS) <= set(PROVIDERS.names())


def test_section_selection():
    root = collect("qemu-vm", sections=["kernel", "machine"])
    assert [c.title for c in root.children] == ["Kernel", "Machine"]


def test_unknown_section_raises_key_error():
    with pytest.raises(KeyError):
        collect("qemu-vm", sections=["nope"])


class Raising(Provider):
    name = "raising"
    title = "Raising"

    def populate(self, node, ctx):
        raise ValueError("parse failure")


class BrokenBuild(Provider):
    name = "broken"
    title = "Broken"

    def build(self, ctx):  # misbehaving subclass overriding the template method
        raise RuntimeError("bypassed isolation")

    def populate(self, node, ctx):
        pass


def test_failing_providers_do_not_abort_inventory():
    ctx = make_ctx("qemu-vm")
    root = (InventoryBuilder(ctx).add_provider(Raising()).add_provider(BrokenBuild())
            .add_sections(["kernel"]).build())
    assert [c.title for c in root.children] == ["Raising", "Broken", "Kernel"]
    assert root.find("Raising", "Error").value == "ValueError: parse failure"
    assert root.find("Broken", "Error").value == "RuntimeError: bypassed isolation"
    assert root.find("Kernel", "Error") is None


def test_missing_sources_produce_error_nodes_not_exceptions(tmp_path):
    root = collect_inventory(SysFS(str(tmp_path)),
                             FakeRunner({}), {}, uname=fake_uname, statvfs=fake_statvfs)
    assert root.find("Processor", "Error") is not None        # no /proc/cpuinfo
    assert root.find("Memory", "Error") is not None           # no /proc/meminfo
    assert root.find("Kernel") is not None


def test_live_machine_smoke():
    """Real machine: must not crash, root is "System" with the main sections."""
    root = collect_inventory()
    assert isinstance(root, InventoryNode)
    assert root.title == "System"
    titles = [child.title for child in root.children]
    assert titles == MAIN_SECTIONS
    assert root.find("Operating system", "Kernel").value
    text = export_inventory(root, "text")
    assert text.startswith("System\n")
