"""Tests of systrail.platform.gnome_extension (read-only status, injected runner and clock)."""

from __future__ import annotations

import json

import pytest

from systrail.errors import SysTrailError
from systrail.platform import gnome_extension as ge


def runner_for(enabled="", info=None):
    calls = []

    def runner(command):
        calls.append(list(command))
        if command[1] == "list":
            return 0, enabled
        return (0, info) if info is not None else (2, "")
    runner.calls = calls
    return runner


@pytest.fixture
def env(tmp_path):
    return {"HOME": str(tmp_path), "XDG_RUNTIME_DIR": str(tmp_path / "run"),
            "XDG_DATA_DIRS": str(tmp_path / "sys")}


def install(env):
    path = ge.extension_dirs(env)[0]
    import os
    os.makedirs(path)
    return path


def beat(env, stamp):
    import os
    folder = os.path.join(env["XDG_RUNTIME_DIR"], "systrail")
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "applet.json"), "w") as handle:
        json.dump({"applet": "gnome", "timestamp": stamp}, handle)


@pytest.mark.parametrize("text, state", [
    ("Name: SysTrail\n  State: ACTIVE\n", "ACTIVE"), ("  State: ENABLED", "ENABLED"),
    ("State: out of date", "OUT OF DATE"), ("nothing", ""),
])
def test_parse_state(text, state):
    assert ge.parse_state(text) == state


def test_dirs_follow_xdg(env):
    dirs = ge.extension_dirs(env)
    assert dirs[0].startswith(env["HOME"] + "/.local/share/gnome-shell/extensions/")
    assert dirs[1].startswith(env["XDG_DATA_DIRS"])
    assert ge.extension_dirs({"HOME": "/h", "XDG_DATA_HOME": "/d"})[0].startswith("/d/")


def test_status_active_with_heartbeat(env):
    path = install(env)
    beat(env, 1000.0)
    runner = runner_for("other@x\nsystrail@systrail.local\n", "State: ACTIVE")
    status = ge.extension_status(env, runner, now=lambda: 1005.0)
    assert status == ge.ExtensionStatus(path, True, "ACTIVE", True)
    assert ["gnome-extensions", "info", ge.UUID] in runner.calls
    assert "heartbeat fresh" in ge.describe(status)


def test_status_stale_heartbeat_and_unknown_to_shell(env):
    install(env)
    beat(env, 1000.0)
    status = ge.extension_status(env, runner_for(), now=lambda: 2000.0)
    assert status.enabled is False and status.state == "" and status.heartbeat is False
    assert "not loaded yet" in ge.describe(status)


def test_status_not_installed(env):
    status = ge.extension_status(env, runner_for(), now=lambda: 0.0)
    assert not status.installed and "not installed" in ge.describe(status)


def test_describe_failures():
    with pytest.raises(SysTrailError, match="journalctl"):
        ge.describe(ge.ExtensionStatus("/e", True, "OUT OF DATE", False))
    with pytest.raises(SysTrailError, match="no heartbeat"):
        ge.describe(ge.ExtensionStatus("/e", True, "ENABLED", False))


def test_missing_tool_is_not_an_error(env, monkeypatch):
    monkeypatch.setattr(ge.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(OSError()))
    assert ge._run(["gnome-extensions", "list"]) == (127, "")


@pytest.mark.parametrize("value, expected", [("ubuntu:GNOME", True), ("KDE", False), ("", False)])
def test_is_gnome(value, expected):
    assert ge.is_gnome({"XDG_CURRENT_DESKTOP": value}) is expected
