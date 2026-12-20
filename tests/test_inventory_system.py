"""Tests of the Operating system provider."""

from __future__ import annotations

import pytest

from systrail.collectors.base import FakeRunner
from systrail.errors import CommandError
from systrail.inventory.providers.system import (OperatingSystemProvider, detect_virtualization,
                                                 package_count)
from inventory_helpers import build, make_ctx, write_tree

GNOME_X11 = {"XDG_CURRENT_DESKTOP": "ubuntu:GNOME", "XDG_SESSION_TYPE": "x11", "DISPLAY": ":1"}


def test_dell_operating_system():
    runner = FakeRunner({"apt-get": "", "gnome-shell": "GNOME Shell 42.9\n",
                         "dpkg-query": ".\n" * 1234, "systemd-detect-virt": CommandError("exit 1")})
    node = build(OperatingSystemProvider(), "dell-precision", runner=runner, env=GNOME_X11)
    assert node.title == "Operating system"
    distro = node.find("Distribution")
    assert distro.value == "Ubuntu 22.04.5 LTS"
    assert distro.find("Family").value == "debian"
    assert distro.find("Package manager").value == "apt"
    assert node.find("Kernel").value == "6.8.0-149-generic"
    assert node.find("Kernel", "Architecture").value == "x86_64"
    assert node.find("Hostname").value == "precision"
    assert node.find("Desktop").value == "gnome (ubuntu:GNOME)"
    assert node.find("Desktop", "Version").value == "GNOME Shell 42.9"
    assert node.find("Session type").value == "x11"
    assert node.find("Init system").value == "systemd"
    assert node.find("Uptime").value == "4d 18:10"
    assert node.find("Boot mode").value == "UEFI"
    assert node.find("Secure Boot").value == "enabled"
    assert node.find("Virtualization").value == "none"
    assert node.find("Container").value == "none"
    assert node.find("SELinux").value == "disabled"
    assert node.find("AppArmor").value == "enabled"
    assert node.find("Packages").value == "1234 (dpkg)"


def test_amd_fedora_selinux_secure_boot_disabled():
    node = build(OperatingSystemProvider(), "amd-laptop", runner=FakeRunner({"rpm": "a\nb\nc\n"}))
    assert node.find("SELinux").value == "enforcing"
    assert node.find("Secure Boot").value == "disabled"
    assert node.find("AppArmor").value == "not available"
    assert node.find("Packages").value == "3 (rpm)"
    assert node.find("Distribution", "Family").value == "redhat"


def test_vm_bios_qemu_docker():
    node = build(OperatingSystemProvider(), "qemu-vm")
    assert node.find("Boot mode").value == "BIOS (legacy)"
    assert node.find("Secure Boot") is None
    assert node.find("Virtualization").value == "qemu"
    assert node.find("Container").value == "docker"
    assert node.find("Packages") is None
    assert node.find("Desktop").value == "unknown"


def test_systemd_detect_virt_output_wins():
    ctx = make_ctx("qemu-vm", runner=FakeRunner({"systemd-detect-virt": "kvm\n"}))
    assert detect_virtualization(ctx) == "kvm"


def test_hypervisor_flag_heuristic(tmp_path):
    write_tree(tmp_path, {"/proc/cpuinfo": "processor : 0\nflags : fpu hypervisor sse\n"})
    assert detect_virtualization(make_ctx(tmp_path)) == "vm (unknown hypervisor)"


@pytest.mark.parametrize("vendor, product, expected", [
    ("innotek GmbH", "VirtualBox", "oracle"),
    ("VMware, Inc.", "VMware Virtual Platform", "vmware"),
    ("Microsoft Corporation", "Virtual Machine", "microsoft"),
    ("Xen", "HVM domU", "xen"),
])
def test_dmi_hypervisors(tmp_path, vendor, product, expected):
    write_tree(tmp_path, {"/sys/class/dmi/id/sys_vendor": vendor,
                          "/sys/class/dmi/id/product_name": product})
    assert detect_virtualization(make_ctx(tmp_path)) == expected


def test_podman_container(tmp_path):
    write_tree(tmp_path, {"/run/.containerenv": ""})
    node = build(OperatingSystemProvider(), tmp_path)
    assert node.find("Container").value == "podman"


def test_gentoo_package_count_from_portage_db(tmp_path):
    write_tree(tmp_path, {"/etc/os-release": "ID=gentoo\n", "/var/db/pkg/sys-apps/coreutils-9.4": None,
                          "/var/db/pkg/dev-lang/python-3.12.3": None})
    assert package_count(make_ctx(tmp_path)) == "2 (portage)"


def test_snap_and_flatpak_counts():
    runner = FakeRunner({"snap": "Name Version\ncore 1\nfirefox 2\n", "flatpak": "org.gimp.GIMP\n"})
    node = build(OperatingSystemProvider(), "dell-precision", runner=runner)
    assert node.find("Snap packages").value == "2"
    assert node.find("Flatpak applications").value == "1"


def test_empty_tree_does_not_fail(tmp_path):
    node = build(OperatingSystemProvider(), tmp_path)
    assert node.find("Error") is None
    assert node.find("Distribution").value == "unknown"
