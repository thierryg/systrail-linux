"""Tests of the ``applet-heartbeat`` and ``render-panel`` commands (native panel applets)."""

from __future__ import annotations

import json
import os
import time

import pytest

from systrail import cli
from systrail.config.schema import AppConfig
from systrail.core.model import Sample


@pytest.fixture
def runtime(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setenv("SYSTRAIL_CONFIG", str(tmp_path / "config.json"))
    return tmp_path / "systrail"


def run(capsys, *argv):
    code = cli.main(list(argv))
    out, err = capsys.readouterr()
    return code, out, err


def test_applet_heartbeat_writes_and_removes(runtime, capsys):
    before = time.time()
    code, _, _ = run(capsys, "applet-heartbeat", "kde", "--pid", "7")
    assert code == cli.EXIT_OK
    doc = json.loads((runtime / "applet.json").read_text())
    assert doc["applet"] == "kde" and doc["pid"] == 7 and doc["timestamp"] >= before - 1
    assert run(capsys, "applet-heartbeat", "kde", "--remove")[0] == cli.EXIT_OK
    assert not (runtime / "applet.json").exists()
    assert run(capsys, "applet-heartbeat", "kde", "--remove")[0] == cli.EXIT_OK   # idempotent


def test_applet_heartbeat_rejects_bad_name(runtime, capsys):
    code, _, err = run(capsys, "applet-heartbeat", "../evil")
    assert code == cli.EXIT_USAGE and "../evil" in err
    assert not (runtime / "applet.json").exists()


def test_applet_heartbeat_does_not_import_qt(runtime, capsys):
    import subprocess
    import sys
    script = ("import sys; from systrail import cli; code = cli.main(['applet-heartbeat', "
              "'xfce']); bad = [m for m in sys.modules if m.split('.')[0] in "
              "('PyQt5', 'PyQt6', 'PySide6')]; print(code, bad)")
    result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True,
                            env=dict(os.environ), timeout=60, check=True)
    assert result.stdout.strip() == "0 []"


def test_parser_validates_render_panel_sizes():
    parser = cli.build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(["render-panel", "-o", "x.png", "--height", "5"])
    with pytest.raises(SystemExit):
        parser.parse_args(["render-panel"])                      # --output is required


def _write_state(runtime, now):
    from systrail.core.history import History
    from systrail.ui.statefile import StateFileWriter, build_state
    history = History(100)
    for i in range(30):
        history.add_poll({"cpu.usage": Sample("cpu.usage", 10.0 + i, now - (29 - i) * 2.0)})
    config = AppConfig()
    doc = build_state(config, {"cpu.usage": history.latest("cpu.usage")}, [], "en", now,
                      history=history)
    StateFileWriter(runtime / "state.json").write_document(doc)
    return doc


def render_panel(*argv):
    """Run ``systrail render-panel`` in a child process, like genmon does.

    In-process, the command would create a ``QGuiApplication`` that later widget tests of the
    same pytest session cannot use.
    """
    import subprocess
    import sys
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env = dict(os.environ, PYTHONPATH=root)
    return subprocess.run([sys.executable, "-m", "systrail", "render-panel", *argv], env=env,
                          capture_output=True, text=True, timeout=120)


def _png_size(path):
    data = path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")


def test_render_panel_png_from_live_state(runtime, tmp_path):
    pytest.importorskip("systrail.ui.qt")
    doc = _write_state(runtime, time.time())
    out = tmp_path / "out" / "panel.png"
    result = render_panel("--output", str(out), "--width", "50", "--height", "20")
    assert result.returncode == cli.EXIT_OK, result.stderr
    count = len(doc["indicators"])
    assert _png_size(out) == (count * 50 + (count - 1) * 4, 20)
    assert [p.name for p in out.parent.iterdir()] == ["panel.png"]   # atomic, no temp left


def test_render_panel_without_state_draws_placeholder(runtime, tmp_path):
    pytest.importorskip("systrail.ui.qt")
    out = tmp_path / "panel.png"
    result = render_panel("-o", str(out), "--state", str(tmp_path / "missing.json"))
    assert result.returncode == cli.EXIT_OK, result.stderr
    assert _png_size(out) == (56, 24)                         # one greyed "SysTrail" panel
