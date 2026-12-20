"""Tests of systrail.ui.statefile (applet state file; no Qt)."""

from __future__ import annotations

import json
import os
import stat

from ui_helpers import NOW

from systrail.config.schema import AppConfig
from systrail.core.clock import FakeClock
from systrail.core.model import Sample
from systrail.ui.alertstate import ActiveAlert
from systrail.ui.statefile import STATE_VERSION, StateFileError, StateFileWriter, build_state


def samples():
    return {"cpu.usage": Sample("cpu.usage", 12.5, NOW),
            "cpu.temperature": Sample("cpu.temperature", 93.0, NOW),
            "unknown.metric": Sample("unknown.metric", 1.0, NOW)}


def test_build_state_document():
    config = AppConfig()
    config.metric("cpu.usage").color = "#abcdef"
    alerts = [ActiveAlert("cpu.temperature", "hot", 93, 90, NOW)]
    doc = build_state(config, samples(), alerts, "fr", NOW)
    assert doc["version"] == STATE_VERSION and doc["language"] == "fr"
    cpu = doc["metrics"]["cpu.usage"]
    assert cpu == {"value": 12.5, "text": "12 %", "short": "CPU", "label": "CPU usage",
                   "color": "#abcdef", "alert": False}
    assert doc["metrics"]["cpu.temperature"]["alert"] is True
    assert "unknown.metric" not in doc["metrics"]
    assert doc["alerts"] == [{"key": "cpu.temperature", "message": "hot"}]


def test_indicators_only_enabled():
    config = AppConfig()
    config.tray.indicators[0].enabled = False
    doc = build_state(config, {}, [], "en", NOW)
    assert [i["id"] for i in doc["indicators"]] == [i.id for i in config.tray.indicators[1:]]
    assert doc["indicators"][0]["metrics"] == list(config.tray.indicators[1].metrics)


def test_non_finite_value_is_null():
    doc = build_state(AppConfig(), {"cpu.usage": Sample("cpu.usage", float("nan"), NOW)})
    assert doc["metrics"]["cpu.usage"]["value"] is None


def test_write_permissions_and_content(tmp_path):
    path = tmp_path / "run" / "systrail" / "state.json"
    writer = StateFileWriter(path, clock=FakeClock(NOW))
    assert writer.write(AppConfig(), samples(), [], "en")
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    doc = json.loads(path.read_text())
    assert doc["timestamp"] == NOW and "cpu.usage" in doc["metrics"]


def test_write_is_atomic_and_leaves_no_temp(tmp_path):
    path = tmp_path / "state.json"
    writer = StateFileWriter(path)
    path.write_text("old")
    inode_before = path.stat().st_ino
    writer.write_document({"version": 1})
    assert json.loads(path.read_text()) == {"version": 1}
    assert path.stat().st_ino != inode_before          # replaced, not rewritten in place
    assert sorted(os.listdir(tmp_path)) == ["state.json"]


def test_existing_directory_permissions_tightened(tmp_path):
    directory = tmp_path / "systrail"
    directory.mkdir(mode=0o755)
    os.chmod(directory, 0o755)
    StateFileWriter(directory / "state.json").write_document({})
    assert stat.S_IMODE(directory.stat().st_mode) == 0o700


def test_write_failure_is_reported_not_raised(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    writer = StateFileWriter(blocker / "sub" / "state.json")
    assert writer.write(AppConfig(), samples()) is False
    try:
        writer.write_document({})
    except StateFileError as exc:
        assert "cannot write" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("StateFileError expected")


def test_disabled_writer_and_remove(tmp_path):
    path = tmp_path / "state.json"
    writer = StateFileWriter(path)
    writer.enabled = False
    assert writer.write(AppConfig(), samples()) is False and not path.exists()
    writer.enabled = True
    writer.write(AppConfig(), samples())
    writer.remove()
    assert not path.exists()
    writer.remove()                                      # idempotent


def test_default_path_follows_runtime_dir(tmp_path):
    writer = StateFileWriter(env={"XDG_RUNTIME_DIR": str(tmp_path)})
    assert writer.path == tmp_path / "systrail" / "state.json"
