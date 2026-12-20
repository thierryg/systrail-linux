"""Tests of systrail.platform.tray (system tray capability per desktop)."""

from __future__ import annotations

import pytest

from systrail.platform import PlatformInfo, TraySupport, tray_support


def info(desktop, session="x11", raw="", distro="debian"):
    return PlatformInfo(distro_id=distro, distro_name="", distro_version="", distro_family="debian",
                        package_manager="apt", desktop=desktop, desktop_raw=raw,
                        session_type=session, init_system="systemd", kernel="6.8")


@pytest.mark.parametrize("platform, available, mechanism", [
    (info("gnome", raw="ubuntu:GNOME", distro="ubuntu"), True, "sni"),
    (info("gnome", raw="GNOME", distro="fedora"), False, "sni"),
    (info("gnome", raw="pop:GNOME", distro="pop"), True, "sni"),
    (info("kde", "wayland"), True, "sni"),
    (info("xfce"), True, "sni"),
    (info("lxqt"), True, "sni"),
    (info("cinnamon"), True, "sni"),
    (info("mate"), True, "sni"),
    (info("lxde"), True, "xembed"),
    (info("lxde", "wayland"), False, "none"),
    (info("other", raw="i3"), True, "xembed"),
    (info("other", "wayland", raw="sway"), True, "sni"),
    (info("other", raw="Unity"), True, "sni"),
    (info("unknown", "tty"), False, "none"),
    (info("unknown", "unknown"), False, "none"),
])
def test_tray_matrix(platform, available, mechanism):
    support = tray_support(platform)
    assert isinstance(support, TraySupport)
    assert (support.available, support.mechanism) == (available, mechanism)
    assert support.advice


def test_gnome_advice_mentions_extension():
    assert "AppIndicator" in tray_support(info("gnome", raw="GNOME", distro="fedora")).advice


def test_lxde_advice_mentions_lxpanel():
    assert "lxpanel" in tray_support(info("lxde")).advice
