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


def run_genmon(runtime: Path, **extra: str) -> str:
    env = dict(os.environ, XDG_RUNTIME_DIR=str(runtime), SYSTRAIL_GENMON_MODE="text")
    env.update(extra)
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


# --- live curves (state file version 2, heartbeat, native drawing) ---------------------------
GNOME_MODERN = APPLETS / "gnome/systrail@systrail.local/extension.js"
GNOME_LEGACY = APPLETS / "gnome/legacy/systrail@systrail.local/extension.js"
PLASMOID = APPLETS / "kde/org.systrail.monitor/contents/ui/main.qml"
ROOT = APPLETS.parent.parent


def write_live_state(runtime: Path, alert: bool = False) -> dict:
    from systrail.core.history import History
    now = time.time()
    history = History(100)
    for i in range(30):
        history.add_poll({"cpu.usage": Sample("cpu.usage", 10.0 + i, now - (29 - i) * 2.0)})
    writer = StateFileWriter(env={"XDG_RUNTIME_DIR": str(runtime)})
    alerts = [ActiveAlert("cpu.usage", "hot", 39, 30, now)] if alert else []
    writer.write(AppConfig(), {"cpu.usage": history.latest("cpu.usage")}, alerts,
                 history=history)
    return json.loads(writer.path.read_text())


def test_genmon_writes_the_xfce_heartbeat(tmp_path):
    run_genmon(tmp_path)
    beat = json.loads((tmp_path / "systrail" / "applet.json").read_text())
    assert beat["applet"] == "xfce" and abs(beat["timestamp"] - time.time()) < 60


def test_genmon_image_mode_prints_img_click_and_tooltip(tmp_path):
    pytest.importorskip("systrail.ui.qt")
    write_live_state(tmp_path)
    out = run_genmon(tmp_path, SYSTRAIL_GENMON_MODE="image", SYSTRAIL_GENMON_HEIGHT="22",
                     SYSTRAIL_COMMAND=f"{sys.executable} -m systrail",
                     QT_QPA_PLATFORM="offscreen", PYTHONPATH=str(ROOT))
    image = tmp_path / "systrail" / "panel.png"
    assert out.startswith(f"<img>{image}</img>") and "<click>systrail curves</click>" in out
    assert "<tool>" in out and image.read_bytes()[:4] == b"\x89PNG"
    assert int.from_bytes(image.read_bytes()[20:24], "big") == 22


def test_genmon_falls_back_to_text_when_render_fails(tmp_path):
    write_live_state(tmp_path)
    out = run_genmon(tmp_path, SYSTRAIL_GENMON_MODE="image",
                     SYSTRAIL_COMMAND="/nonexistent/systrail")
    assert out.startswith("<txt>") and "%" in out


def test_gnome_shared_blocks_are_identical():
    result = subprocess.run([sys.executable, str(ROOT / "tools" / "sync_gnome_extension.py"),
                             "--check"], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    for path in (GNOME_MODERN, GNOME_LEGACY):
        text = path.read_text(encoding="utf-8")
        assert "BEGIN SHARED DRAWING" in text and "BEGIN SHARED INDICATOR" in text


def test_gnome_extension_features():
    text = GNOME_MODERN.read_text(encoding="utf-8")
    for needle in ("St.DrawingArea", "monitor_directory", "applet.json", "'gnome'",
                   "FALLBACK_POLL_SECONDS = 1", "threshold_line", "LinearGradient",
                   "['systrail', command]", "MENU_CURVE_WIDTH = 220", "MENU_CURVE_HEIGHT = 48"):
        assert needle in text, needle
    assert "import Cairo from 'cairo'" in text
    assert "const Cairo = imports.cairo" in GNOME_LEGACY.read_text(encoding="utf-8")
    for code in ("en", "fr", "de", "nl", "es", "pt", "id", "zh-Hant", "ja", "ru", "ko"):
        assert f"'{code}': {{dashboard:" in text, code


def _node():
    import shutil
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    return node


def test_gnome_modern_extension_parses_as_es_module():
    with open(GNOME_MODERN, "rb") as handle:
        result = subprocess.run([_node(), "--input-type=module", "--check"], stdin=handle,
                                capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr


def test_gnome_legacy_extension_parses():
    result = subprocess.run([_node(), "--check", str(GNOME_LEGACY)], capture_output=True,
                            text=True, timeout=60)
    assert result.returncode == 0, result.stderr


def test_gnome_drawing_code_renders_with_gjs_cairo(tmp_path):
    """Run the shared Cairo drawing block in gjs (no shell needed) and check the PNG."""
    import re
    import shutil
    gjs = shutil.which("gjs")
    if gjs is None:
        pytest.skip("gjs is not installed")
    write_live_state(tmp_path, alert=True)
    block = re.search(r"// ---- BEGIN SHARED DRAWING.*?// ---- END SHARED DRAWING ----",
                      GNOME_LEGACY.read_text(encoding="utf-8"), re.S).group(0)
    out = tmp_path / "gjs.png"
    script = tmp_path / "draw.js"
    script.write_text("const Cairo = imports.cairo;\nconst GLib = imports.gi.GLib;\n" + block + r"""
const [ok, bytes] = GLib.file_get_contents(ARGV[0]);
const state = JSON.parse(imports.byteArray.toString(bytes));
const panels = panelsFromState(state, Date.now() / 1000);
const surface = new Cairo.ImageSurface(Cairo.Format.ARGB32, 56, 26);
const cr = new Cairo.Context(surface);
drawPanel(cr, 56, 26, panels[0], {showThreshold: true, blinkOn: true});
surface.writeToPNG(ARGV[1]);
print(JSON.stringify({label: panels[0].label, value: panels[0].value, alert: panels[0].alert,
                      stale: panels[0].stale, points: panels[0].series[0].values.length,
                      fr: menuText('fr', 'curves'), zh: menuText('zh-Hant', 'settings'),
                      fallback: menuText('xx', 'dashboard')}));
""", encoding="utf-8")
    result = subprocess.run([gjs, str(script), str(tmp_path / "systrail" / "state.json"),
                             str(out)], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    info = json.loads(result.stdout.strip().splitlines()[-1])
    assert info == {"label": "CPU", "value": "39%", "alert": True, "stale": False,
                    "points": 30, "fr": "Courbes des métriques", "zh": "設定…",
                    "fallback": "Dashboard"}
    data = out.read_bytes()
    assert data[:4] == b"\x89PNG" and int.from_bytes(data[16:20], "big") == 56


def test_plasmoid_draws_curves_and_sends_heartbeat():
    text = PLASMOID.read_text(encoding="utf-8")
    for needle in ("Canvas", "createLinearGradient", "quadraticCurveTo",
                   "systrail applet-heartbeat kde", "--remove", "systrail curves",
                   "systrail settings", "history"):
        assert needle in text, needle
    assert text.count("{") == text.count("}")


GNOME_SCENARIO = r"""
const dir = GLib.build_filenamev([GLib.get_user_runtime_dir(), 'systrail']);
const statePath = GLib.build_filenamev([dir, 'state.json']);
const beatPath = GLib.build_filenamev([dir, 'applet.json']);
const readJson = p => JSON.parse(ByteArray.toString(GLib.file_get_contents(p)[1]));
const result = {};
const loop = new GLib.MainLoop(null, false);
const ind = new SysTrailIndicator();
GLib.timeout_add(GLib.PRIORITY_DEFAULT, 400, () => {
    result.beat = readJson(beatPath).applet;
    result.panels = ind._panels.map(p => [p.label, p.value, p.stale, p.alert]);
    result.areas = ind._areas.length;
    result.width = ind._areas[0].width;
    result.margin = ind._areas[0].style;
    result.menu = Object.keys(ind._entries).map(k => ind._entries[k].label.text);
    ind._areas.forEach(a => a.paint());
    result.painted = ind._areas[0].surface.getWidth();
    ind.menu.open();
    result.rows = ind._menuRows.length;
    result.range = ind._menuRows[0].range.text;
    result.value = ind._menuRows[0].value.markup;
    result.blinking = ind._blinkId !== 0;
    // A new state written atomically (temporary file + rename), like StateFileWriter.
    const state = readJson(statePath);
    state.language = 'de';
    state.applet.width = 80;
    state.timestamp = Date.now() / 1000;
    const tmp = GLib.build_filenamev([dir, '.state-test.json']);
    GLib.file_set_contents(tmp, JSON.stringify(state));
    Gio.File.new_for_path(tmp).move(Gio.File.new_for_path(statePath),
        Gio.FileCopyFlags.OVERWRITE, null, null);
    return GLib.SOURCE_REMOVE;
});
GLib.timeout_add(GLib.PRIORITY_DEFAULT, 1200, () => {
    result.monitored = {width: ind._areas[0].width,
        menu: Object.keys(ind._entries).map(k => ind._entries[k].label.text)};
    Gio.File.new_for_path(statePath).delete(null);       // SysTrail stopped
    return GLib.SOURCE_REMOVE;
});
GLib.timeout_add(GLib.PRIORITY_DEFAULT, 2000, () => {
    result.stopped = ind._panels.map(p => [p.value, p.stale]);
    result.stoppedRows = ind._rowsSection.items.length;
    ind.destroy();
    result.beatRemoved = !GLib.file_test(beatPath, GLib.FileTest.EXISTS);
    result.destroyed = ind.destroyed === true;
    loop.quit();
    return GLib.SOURCE_REMOVE;
});
loop.run();
print(JSON.stringify(result));
"""


def test_gnome_indicator_logic_with_fake_shell(tmp_path):
    """Run the shared indicator (real GLib/Gio/Cairo, fake St/PanelMenu) through a scenario."""
    import re
    import shutil
    gjs = shutil.which("gjs")
    if gjs is None:
        pytest.skip("gjs is not installed")
    write_live_state(tmp_path, alert=True)
    text = GNOME_LEGACY.read_text(encoding="utf-8")
    shared = "\n".join(m.group(0) for m in re.finditer(
        r"// ---- BEGIN SHARED (\w+).*?// ---- END SHARED \1 ----", text, re.S))
    harness = (Path(__file__).parent / "fixtures" / "applets" / "gnome-harness.js").read_text(
        encoding="utf-8")
    script = tmp_path / "scenario.js"
    script.write_text(harness + "\n" + shared + "\n" + GNOME_SCENARIO, encoding="utf-8")
    env = dict(os.environ, XDG_RUNTIME_DIR=str(tmp_path))
    result = subprocess.run([gjs, str(script)], capture_output=True, text=True, timeout=60,
                            env=env)
    assert result.returncode == 0, result.stderr
    info = json.loads(result.stdout.strip().splitlines()[-1])
    labels = [i.label for i in AppConfig().tray.indicators if i.enabled]
    assert info["beat"] == "gnome"
    assert [p[0] for p in info["panels"]] == labels and info["areas"] == len(labels)
    assert info["panels"][0] == ["CPU", "39%", False, True]       # CPU in alert
    assert info["width"] == 56 and "margin: 3px" in info["margin"] and info["painted"] == 56
    assert info["menu"] == ["Dashboard", "Metric curves", "Settings…"]
    assert info["rows"] == len(labels) and info["range"].startswith("min ")
    assert "#f2495c" in info["value"] and info["blinking"] is True
    assert info["monitored"] == {"width": 80,
                                 "menu": ["Dashboard", "Metrikkurven", "Einstellungen…"]}
    assert all(p == ["—", True] for p in info["stopped"]) and info["stoppedRows"] == 1
    assert info["beatRemoved"] and info["destroyed"]
