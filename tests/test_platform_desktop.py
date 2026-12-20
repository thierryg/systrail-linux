"""Tests of systrail.platform.desktop (desktop environment and session type matrix)."""

from __future__ import annotations

import json

import pytest

from systrail.platform.desktop import DESKTOPS, detect_desktop, detect_session_type
from inventory_helpers import PLATFORM_FIXTURES

ENVIRONMENTS = json.loads((PLATFORM_FIXTURES / "environments.json").read_text())


@pytest.mark.parametrize("name", sorted(ENVIRONMENTS))
def test_environment_matrix(name):
    case = ENVIRONMENTS[name]
    desktop, _ = detect_desktop(case["env"])
    assert desktop == case["desktop"]
    assert desktop in DESKTOPS
    assert detect_session_type(case["env"]) == case["session"]


def test_raw_value_is_xdg_current_desktop():
    assert detect_desktop({"XDG_CURRENT_DESKTOP": "ubuntu:GNOME"}) == ("gnome", "ubuntu:GNOME")


def test_raw_value_falls_back_to_session_variable():
    assert detect_desktop({"DESKTOP_SESSION": "xfce"}) == ("xfce", "xfce")


def test_xdg_current_desktop_wins_over_session_names():
    env = {"XDG_CURRENT_DESKTOP": "KDE", "DESKTOP_SESSION": "gnome"}
    assert detect_desktop(env)[0] == "kde"


def test_case_and_whitespace_insensitive():
    assert detect_desktop({"XDG_CURRENT_DESKTOP": "  xfce  "})[0] == "xfce"


def test_session_name_given_as_path():
    assert detect_desktop({"DESKTOP_SESSION": "/usr/share/xsessions/plasma"})[0] == "kde"


def test_session_name_with_desktop_suffix():
    assert detect_desktop({"GDMSESSION": "cinnamon.desktop"})[0] == "cinnamon"


def test_default_session_name_is_unknown():
    assert detect_desktop({"DESKTOP_SESSION": "default"}) == ("unknown", "")


def test_wayland_display_beats_display():
    assert detect_session_type({"DISPLAY": ":0", "WAYLAND_DISPLAY": "wayland-0"}) == "wayland"


def test_explicit_session_type_wins():
    assert detect_session_type({"XDG_SESSION_TYPE": "x11", "WAYLAND_DISPLAY": "w"}) == "x11"


def test_unknown_session_type_value_uses_display():
    assert detect_session_type({"XDG_SESSION_TYPE": "mir", "DISPLAY": ":0"}) == "x11"
