"""Tests of systrail.ui.heartbeat (native panel applet heartbeat; no Qt)."""

from __future__ import annotations

import json
import os
import stat

import pytest

from systrail.core.clock import FakeClock
from systrail.ui.heartbeat import (HEARTBEAT_MAX_AGE_S, HeartbeatError, fresh_applet,
                                   heartbeat_path, read_heartbeat, remove_heartbeat,
                                   tray_icons_visible, valid_applet_name, write_heartbeat)

NOW = 1_800_000_000.0


def test_path_next_to_state_file(tmp_path):
    assert heartbeat_path({"XDG_RUNTIME_DIR": str(tmp_path)}) == \
        tmp_path / "systrail" / "applet.json"


def test_write_read_and_permissions(tmp_path):
    path = tmp_path / "systrail" / "applet.json"
    assert write_heartbeat("gnome", path, FakeClock(NOW), pid=42) == path
    assert json.loads(path.read_text()) == {"applet": "gnome", "timestamp": NOW, "pid": 42}
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert read_heartbeat(path)["applet"] == "gnome"
    assert os.listdir(path.parent) == ["applet.json"]          # no temporary file left


def test_write_default_location_from_env(tmp_path):
    env = {"XDG_RUNTIME_DIR": str(tmp_path)}
    path = write_heartbeat("kde", clock=FakeClock(NOW), env=env)
    assert path == tmp_path / "systrail" / "applet.json" and "pid" not in read_heartbeat(path)


@pytest.mark.parametrize("name", ["", "a b", "../x", "é", "x" * 33, None])
def test_invalid_names_rejected(tmp_path, name):
    assert not valid_applet_name(name)
    with pytest.raises(ValueError):
        write_heartbeat(name, tmp_path / "applet.json")


def test_write_failure_raises_heartbeat_error(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    with pytest.raises(HeartbeatError):
        write_heartbeat("gnome", blocker / "sub" / "applet.json")


def test_remove(tmp_path):
    path = tmp_path / "applet.json"
    write_heartbeat("xfce", path, FakeClock(NOW))
    assert remove_heartbeat(path) is True and not path.exists()
    assert remove_heartbeat(path) is False


@pytest.mark.parametrize("content", ["", "{", "[]", '{"applet": "gnome"}',
                                     '{"timestamp": "now"}', '{"timestamp": true}'])
def test_malformed_heartbeat_is_ignored(tmp_path, content):
    path = tmp_path / "applet.json"
    path.write_text(content)
    assert read_heartbeat(path) is None and fresh_applet(NOW, path) is None


def test_freshness(tmp_path):
    path = tmp_path / "applet.json"
    assert fresh_applet(NOW, path) is None                        # missing
    write_heartbeat("gnome", path, FakeClock(NOW))
    assert fresh_applet(NOW + 5, path) == "gnome"
    assert fresh_applet(NOW + HEARTBEAT_MAX_AGE_S, path) == "gnome"
    assert fresh_applet(NOW + HEARTBEAT_MAX_AGE_S + 0.1, path) is None   # stale
    assert fresh_applet(NOW - 2, path) == "gnome"                 # small clock skew
    assert fresh_applet(NOW - 60, path) is None                   # bogus future stamp


@pytest.mark.parametrize("mode, active, state_file, visible", [
    ("auto", False, True, True),
    ("auto", True, True, False),
    ("auto", True, False, True),           # an applet without state file shows nothing
    ("always", False, True, False),
    ("always", True, False, False),
    ("never", True, True, True),
    ("never", False, True, True),
    ("bogus", True, True, False),          # unknown = auto
])
def test_tray_icons_visible_policy(mode, active, state_file, visible):
    assert tray_icons_visible(mode, active, state_file) is visible


# --- configuration keys (tray.native_applet, tray.applet_width) -------------------------------
def test_schema_defaults_and_round_trip():
    from systrail.config.schema import NATIVE_APPLET_MODES, AppConfig
    config = AppConfig()
    assert config.tray.native_applet == "auto" and config.tray.applet_width == 56
    assert NATIVE_APPLET_MODES == ("auto", "always", "never")
    config.tray.native_applet = "never"
    config.tray.applet_width = 120
    again = AppConfig.from_dict(config.to_dict())
    assert again.tray.native_applet == "never" and again.tray.applet_width == 120
    assert not again.warnings


@pytest.mark.parametrize("raw, mode, width, warnings", [
    ({"native_applet": "always", "applet_width": 24}, "always", 24, 0),
    ({"native_applet": "sometimes"}, "auto", 56, 1),
    ({"native_applet": 1}, "auto", 56, 1),
    ({"applet_width": 23}, "auto", 56, 1),
    ({"applet_width": 201}, "auto", 56, 1),
    ({"applet_width": "wide"}, "auto", 56, 1),
    ({"applet_width": 200.0}, "auto", 200, 0),
])
def test_schema_validation(raw, mode, width, warnings):
    from systrail.config.schema import AppConfig
    config = AppConfig.from_dict({"tray": raw})
    assert config.tray.native_applet == mode and config.tray.applet_width == width
    assert len([w for w in config.warnings if "native_applet" in w or "applet_width" in w]) \
        == warnings
