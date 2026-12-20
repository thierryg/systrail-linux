"""Tests of systrail.platform.osrelease (os-release parsing, legacy files, families)."""

from __future__ import annotations

import pytest

from systrail.collectors.base import SysFS
from systrail.platform.osrelease import (DistroRelease, distro_family, parse_os_release,
                                         read_distro_release)
from inventory_helpers import PLATFORM_FIXTURES, write_tree

OS_RELEASE = PLATFORM_FIXTURES / "os-release"
LEGACY = PLATFORM_FIXTURES / "legacy"


def tree_with(tmp_path, path, fixture):
    return SysFS(str(write_tree(tmp_path, {path: fixture.read_text()})))


@pytest.mark.parametrize("fixture, distro_id, version, family, name", [
    ("debian-12", "debian", "12", "debian", "Debian GNU/Linux 12 (bookworm)"),
    ("ubuntu-22.04", "ubuntu", "22.04", "debian", "Ubuntu 22.04.5 LTS"),
    ("ubuntu-24.04", "ubuntu", "24.04", "debian", "Ubuntu 24.04.1 LTS"),
    ("linuxmint-21", "linuxmint", "21.3", "debian", "Linux Mint 21.3"),
    ("pop-22.04", "pop", "22.04", "debian", "Pop!_OS 22.04 LTS"),
    ("fedora-40", "fedora", "40", "redhat", "Fedora Linux 40 (Workstation Edition)"),
    ("rhel-9", "rhel", "9.4", "redhat", "Red Hat Enterprise Linux 9.4 (Plow)"),
    ("rocky-9", "rocky", "9.4", "redhat", "Rocky Linux 9.4 (Blue Onyx)"),
    ("centos-stream-9", "centos", "9", "redhat", "CentOS Stream 9"),
    ("gentoo", "gentoo", "2.15", "gentoo", "Gentoo Linux"),
    ("arch", "arch", "", "arch", "Arch Linux"),
    ("opensuse-leap-15.6", "opensuse-leap", "15.6", "suse", "openSUSE Leap 15.6"),
    ("opensuse-tumbleweed", "opensuse-tumbleweed", "20241020", "suse", "openSUSE Tumbleweed"),
])
def test_os_release_fixtures(tmp_path, fixture, distro_id, version, family, name):
    release = read_distro_release(tree_with(tmp_path, "/etc/os-release", OS_RELEASE / fixture))
    assert (release.distro_id, release.version, release.family, release.name) == \
        (distro_id, version, family, name)
    assert release.source == "/etc/os-release"


def test_parse_edge_cases():
    data = parse_os_release((OS_RELEASE / "edge-cases").read_text())
    assert data["ID"] == "custom"
    assert data["NAME"] == "Single quoted $NOT_EXPANDED"
    assert data["PRETTY_NAME"] == 'Custom "Quoted" Linux \\ edition $HOME'
    assert data["VERSION_ID"] == "1.0"
    assert data["EMPTY"] == ""
    assert data["EXPORTED"] == "yes"
    assert data["UNBALANCED"] == "missing end quote"
    assert "9INVALID" not in data
    assert not any(key.startswith("BROKEN") for key in data)


def test_parse_ignores_comments_and_blank_lines():
    assert parse_os_release("# ID=nope\n\n   \nID=yes\n") == {"ID": "yes"}


def test_parse_empty_text():
    assert parse_os_release("") == {}


def test_id_like_is_lowercased_tuple(tmp_path):
    release = read_distro_release(tree_with(tmp_path, "/etc/os-release", OS_RELEASE / "rocky-9"))
    assert release.id_like == ("rhel", "centos", "fedora")


def test_pretty_name_fallback_to_name_and_version(tmp_path):
    fs = SysFS(str(write_tree(tmp_path, {"/etc/os-release": 'ID=foo\nNAME="Foo OS"\nVERSION="3"\n'})))
    assert read_distro_release(fs).name == "Foo OS 3"


def test_usr_lib_os_release_fallback(tmp_path):
    fs = tree_with(tmp_path, "/usr/lib/os-release", OS_RELEASE / "arch")
    release = read_distro_release(fs)
    assert release.distro_id == "arch" and release.source == "/usr/lib/os-release"


def test_os_release_without_id_falls_through(tmp_path):
    fs = SysFS(str(write_tree(tmp_path, {"/etc/os-release": "NAME=Nothing\n",
                                         "/etc/debian_version": "11.9\n"})))
    release = read_distro_release(fs)
    assert release.distro_id == "debian" and release.version == "11.9"


@pytest.mark.parametrize("fixture, distro_id, version", [
    ("redhat-release-rhel8", "rhel", "8.10"),
    ("redhat-release-centos7", "centos", "7.9.2009"),
    ("redhat-release-rocky", "rocky", "9.3"),
    ("redhat-release-fedora", "fedora", "40"),
])
def test_redhat_release_fallback(tmp_path, fixture, distro_id, version):
    release = read_distro_release(tree_with(tmp_path, "/etc/redhat-release", LEGACY / fixture))
    assert (release.distro_id, release.version, release.family) == (distro_id, version, "redhat")


def test_gentoo_release_fallback(tmp_path):
    release = read_distro_release(tree_with(tmp_path, "/etc/gentoo-release", LEGACY / "gentoo-release"))
    assert (release.distro_id, release.version, release.family) == ("gentoo", "2.14", "gentoo")


@pytest.mark.parametrize("fixture, distro_id, version, name", [
    ("lsb-release-ubuntu", "ubuntu", "18.04", "Ubuntu 18.04.6 LTS"),
    ("lsb-release-mint", "linuxmint", "19", "Linux Mint 19 Tara"),
])
def test_lsb_release_fallback(tmp_path, fixture, distro_id, version, name):
    release = read_distro_release(tree_with(tmp_path, "/etc/lsb-release", LEGACY / fixture))
    assert (release.distro_id, release.version, release.name) == (distro_id, version, name)
    assert release.family == "debian"


def test_debian_version_fallback(tmp_path):
    release = read_distro_release(tree_with(tmp_path, "/etc/debian_version", LEGACY / "debian_version"))
    assert (release.distro_id, release.version, release.family) == ("debian", "9.13", "debian")


def test_os_release_has_priority_over_legacy_files(tmp_path):
    fs = SysFS(str(write_tree(tmp_path, {
        "/etc/os-release": (OS_RELEASE / "fedora-40").read_text(),
        "/etc/redhat-release": "Red Hat Enterprise Linux release 8.10 (Ootpa)\n"})))
    assert read_distro_release(fs).distro_id == "fedora"


def test_unidentifiable_system(tmp_path):
    release = read_distro_release(SysFS(str(tmp_path)))
    assert release == DistroRelease()
    assert release.family == "unknown"


@pytest.mark.parametrize("distro_id, id_like, family", [
    ("debian", (), "debian"), ("ubuntu", ("debian",), "debian"), ("linuxmint", (), "debian"),
    ("elementary", (), "debian"), ("raspbian", (), "debian"), ("kali", (), "debian"),
    ("fedora", (), "redhat"), ("rhel", (), "redhat"), ("almalinux", (), "redhat"),
    ("ol", (), "redhat"), ("gentoo", (), "gentoo"), ("arch", (), "arch"),
    ("manjaro", (), "arch"), ("sles", (), "suse"), ("opensuse-microos", (), "suse"),
    ("myderivative", ("ubuntu", "debian"), "debian"), ("weird", ("rhel", "fedora"), "redhat"),
    ("unknownos", (), "unknown"), ("", (), "unknown"), ("UBUNTU", (), "debian"),
])
def test_distro_family_matrix(distro_id, id_like, family):
    assert distro_family(distro_id, id_like) == family
