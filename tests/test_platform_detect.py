"""Tests of systrail.platform.detect (facade, package manager, init system, kernel)."""

from __future__ import annotations

import dataclasses

import pytest

from systrail.collectors.base import FakeRunner, SysFS
from systrail.errors import CommandError
from systrail.platform import PlatformInfo, detect_platform
from systrail.platform.detect import (detect_init_system, detect_kernel, detect_package_manager)
from inventory_helpers import PLATFORM_FIXTURES, machine_fs, write_tree


@pytest.mark.parametrize("family, tools, expected", [
    ("debian", ["apt-get"], "apt"),
    ("debian", ["dnf"], ""),                      # tools of another family are ignored
    ("redhat", ["dnf", "yum"], "dnf"),
    ("redhat", ["yum"], "yum"),
    ("gentoo", ["emerge"], "emerge"),
    ("arch", ["pacman"], "pacman"),
    ("suse", ["zypper"], "zypper"),
    ("unknown", ["zypper"], "zypper"),
    ("unknown", ["pacman", "emerge"], "pacman"),
    ("unknown", [], ""),
])
def test_package_manager_matrix(family, tools, expected):
    runner = FakeRunner({tool: "" for tool in tools})
    assert detect_package_manager(family, runner) == expected


@pytest.mark.parametrize("files, expected", [
    ({"/proc/1/comm": "systemd\n", "/run/systemd/system": None}, "systemd"),
    ({"/run/systemd/system": None}, "systemd"),
    ({"/proc/1/comm": "init\n", "/run/openrc": None}, "openrc"),
    ({"/proc/1/comm": "openrc-init\n"}, "openrc"),
    ({"/proc/1/comm": "init\n"}, "sysvinit"),
    ({"/proc/1/comm": "bash\n"}, "unknown"),
    ({}, "unknown"),
])
def test_init_system(tmp_path, files, expected):
    assert detect_init_system(SysFS(str(write_tree(tmp_path, files)))) == expected


def test_kernel_from_proc(tmp_path):
    fs = SysFS(str(write_tree(tmp_path, {"/proc/sys/kernel/osrelease": "6.8.0-1\n"})))
    assert detect_kernel(fs) == "6.8.0-1"


def test_kernel_missing_in_fixture_tree(tmp_path):
    assert detect_kernel(SysFS(str(tmp_path))) == ""


def test_detect_platform_on_dell_fixture():
    env = {"XDG_CURRENT_DESKTOP": "ubuntu:GNOME", "XDG_SESSION_TYPE": "x11", "DISPLAY": ":1"}
    info = detect_platform(machine_fs("dell-precision"), env, FakeRunner({"apt-get": ""}))
    assert info == PlatformInfo(
        distro_id="ubuntu", distro_name="Ubuntu 22.04.5 LTS", distro_version="22.04",
        distro_family="debian", package_manager="apt", desktop="gnome",
        desktop_raw="ubuntu:GNOME", session_type="x11", init_system="systemd",
        kernel="6.8.0-149-generic")


def test_detect_platform_on_fedora_kde_wayland():
    env = {"XDG_CURRENT_DESKTOP": "KDE", "WAYLAND_DISPLAY": "wayland-0"}
    info = detect_platform(machine_fs("amd-laptop"), env, FakeRunner({"dnf": "", "yum": ""}))
    assert (info.distro_family, info.package_manager, info.desktop, info.session_type) == \
        ("redhat", "dnf", "kde", "wayland")


def test_detect_platform_empty_tree(tmp_path):
    info = detect_platform(SysFS(str(tmp_path)), {}, FakeRunner({}))
    assert (info.distro_id, info.distro_family, info.desktop, info.session_type,
            info.init_system, info.package_manager) == \
        ("unknown", "unknown", "unknown", "unknown", "unknown", "")


def test_platform_info_is_frozen_and_serializable():
    info = detect_platform(SysFS(str(PLATFORM_FIXTURES)), {}, FakeRunner({}))
    with pytest.raises(dataclasses.FrozenInstanceError):
        info.desktop = "kde"  # type: ignore[misc]
    assert set(info.to_dict()) == {f.name for f in dataclasses.fields(PlatformInfo)}


def test_detect_platform_live_machine_does_not_crash():
    info = detect_platform()
    assert info.distro_family in ("debian", "redhat", "gentoo", "arch", "suse", "unknown")


def test_package_manager_ignores_runner_errors():
    class Broken(FakeRunner):
        def which(self, program):
            raise OSError("broken PATH")
    assert detect_package_manager("debian", Broken()) == ""
    assert isinstance(CommandError("x"), Exception)
