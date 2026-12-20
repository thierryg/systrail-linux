"""Tests of the desktop applets shipped in systrail/applets (no Qt, no desktop needed)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from systrail.config.schema import AppConfig
from systrail.core.model import Sample
from systrail.ui.alertstate import ActiveAlert
from systrail.ui.statefile import StateFileWriter

APPLETS = Path(__file__).resolve().parent.parent / "systrail" / "applets"
GENMON = APPLETS / "xfce" / "systrail-genmon"


def run_genmon(runtime: Path) -> str:
    env = dict(os.environ, XDG_RUNTIME_DIR=str(runtime))
    result = subprocess.run([sys.executable, str(GENMON)], env=env, capture_output=True,
                            text=True, timeout=30, check=True)
    return result.stdout


def test_genmon_renders_state_written_by_the_tray(tmp_path):
    now = time.time()
    writer = StateFileWriter(env={"XDG_RUNTIME_DIR": str(tmp_path)})
    config = AppConfig()
    samples = {"cpu.usage": Sample("cpu.usage", 42.0, now),
               "cpu.temperature": Sample("cpu.temperature", 95.0, now)}
    writer.write(config, samples, [ActiveAlert("cpu.temperature", "CPU <hot>", 95, 90, now)])
    out = run_genmon(tmp_path)
    assert out.startswith("<txt>") and "42 %" in out
    assert config.metric("cpu.usage").color in out
    assert "#f2495c" in out                       # temperature in alert
    assert "&lt;hot&gt;" in out                   # tooltip escaped
    assert "<txtclick>systrail dashboard</txtclick>" in out


def test_genmon_without_state_says_not_running(tmp_path):
    assert "not running" in run_genmon(tmp_path)


def test_genmon_stale_state_says_not_running(tmp_path):
    (tmp_path / "systrail").mkdir()
    (tmp_path / "systrail" / "state.json").write_text(json.dumps(
        {"version": 1, "timestamp": 1.0, "metrics": {}, "indicators": [], "alerts": []}))
    assert "not running" in run_genmon(tmp_path)


@pytest.mark.parametrize("path", [
    "gnome/systrail@systrail.local/metadata.json",
    "gnome/legacy/systrail@systrail.local/metadata.json",
    "kde/org.systrail.monitor/metadata.json",
])
def test_metadata_files_are_valid_json(path):
    data = json.loads((APPLETS / path).read_text(encoding="utf-8"))
    assert data


def test_gnome_shell_versions_split_at_45():
    modern = json.loads((APPLETS / "gnome/systrail@systrail.local/metadata.json").read_text())
    legacy = json.loads((APPLETS / "gnome/legacy/systrail@systrail.local/metadata.json")
                        .read_text())
    assert min(int(v) for v in modern["shell-version"]) == 45
    assert max(int(v) for v in legacy["shell-version"]) == 44
    assert modern["uuid"] == legacy["uuid"] == "systrail@systrail.local"
    assert "export default class" in (APPLETS / "gnome/systrail@systrail.local/extension.js"
                                      ).read_text()
    assert "function init()" in (APPLETS / "gnome/legacy/systrail@systrail.local/extension.js"
                                 ).read_text()


def test_every_applet_folder_has_a_readme():
    for folder in ("gnome", "kde", "xfce", "lxde", "."):
        assert (APPLETS / folder / "README.md").is_file()


def test_genmon_is_executable():
    assert os.access(GENMON, os.X_OK)
