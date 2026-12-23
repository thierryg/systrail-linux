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
from systrail.core.history import History
from systrail.ui.statefile import (HISTORY_POINTS, STATE_VERSION, StateFileError,
                                   StateFileWriter, build_state, compact_text, downsample,
                                   round_sig)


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
    # Version 1 fields are unchanged (old applets keep working).
    assert {k: cpu[k] for k in ("value", "text", "short", "label", "color", "alert")} == \
        {"value": 12.5, "text": "12 %", "short": "CPU", "label": "CPU usage",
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


# --- version 2: live curves for the native applets --------------------------------------------
def history_of(values, key="cpu.usage", step=2.0, end=NOW):
    history = History(900)
    for i, value in enumerate(values):
        stamp = end - (len(values) - 1 - i) * step
        history.add_poll({key: Sample(key, value, stamp)})
    return history


def test_version_is_2_and_keeps_version_1_keys():
    doc = build_state(AppConfig(), samples(), [], "en", NOW)
    assert STATE_VERSION == 2 and doc["version"] == 2
    assert {"timestamp", "language", "metrics", "indicators", "alerts"} <= set(doc)


def test_round_sig():
    assert round_sig(12.3456) == 12.3 and round_sig(0.0012345) == 0.00123
    assert round_sig(123456.0) == 123000 and isinstance(round_sig(12.0), int)
    assert round_sig(float("nan")) is None and round_sig(float("inf")) is None
    assert round_sig(True) is None


def test_downsample_keeps_poll_resolution_when_short():
    points = [(NOW - (29 - i) * 2.0, float(i)) for i in range(30)]
    values = downsample(points, NOW, 60, 2.0)
    assert len(values) == 30 and values[0] == 0 and values[-1] == 29


def test_downsample_caps_at_60_points_and_averages():
    points = [(NOW - (299 - i) * 1.0, float(i % 2)) for i in range(300)]   # 0,1,0,1 ...
    values = downsample(points, NOW, 300, 1.0)
    assert len(values) == HISTORY_POINTS
    assert all(v is not None and 0.3 <= v <= 0.7 for v in values)


def test_downsample_marks_gaps_and_leading_empty_buckets():
    points = [(NOW - 10.0, 5.0), (NOW - 8.0, 6.0), (NOW, 7.0)]
    values = downsample(points, NOW, 60, 2.0)
    assert values[-1] == 7 and values[-6] == 5 and values[-5] == 6
    assert values[-4] is None and values[-2] is None       # engine paused 6 s: real gap
    assert values[0] is None                               # nothing collected yet


def test_downsample_fills_single_jitter_hole():
    # Two samples in one bucket and none in the next: a jitter artifact, not a gap.
    points = [(NOW - 4.0, 1.0), (NOW - 2.1, 2.0), (NOW - 1.9, 4.0), (NOW, 5.0)]
    values = downsample(points, NOW, 20, 2.0)
    assert None not in values[-3:]


def test_downsample_ignores_non_finite_and_old_points():
    points = [(NOW - 500, 1.0), (NOW - 2, float("nan")), (NOW, 3.0)]
    values = downsample(points, NOW, 60, 2.0)
    assert values[-1] == 3 and values[-2] is None and 1 not in values


def test_history_exported_for_indicator_metrics_only():
    config = AppConfig()
    history = history_of([10.0 + i * 0.123456 for i in range(40)])
    history.add_poll({"cpu.temperature": Sample("cpu.temperature", 50.0, NOW)})
    doc = build_state(config, {"cpu.usage": Sample("cpu.usage", 14.8, NOW),
                               "cpu.temperature": Sample("cpu.temperature", 50.0, NOW),
                               "system.uptime": Sample("system.uptime", 50.0, NOW)},
                      [], "en", NOW, history=history)
    cpu = doc["metrics"]["cpu.usage"]
    assert len(cpu["history"]) == config.tray.window_s // int(config.interval_s)
    assert all(v is None or v == round_sig(v) for v in cpu["history"])   # 3 significant digits
    assert 14.7 in cpu["history"] or 14.8 in cpu["history"]
    assert cpu["history"][-1] == 14.8
    assert cpu["min_text"] and cpu["max_text"]
    assert "history" in doc["metrics"]["cpu.temperature"]   # in the default TMP indicator
    assert "history" not in doc["metrics"]["system.uptime"]


def test_without_history_no_history_key():
    doc = build_state(AppConfig(), samples(), [], "en", NOW)
    assert "history" not in doc["metrics"]["cpu.usage"]


def test_scale_threshold_unit_and_compact():
    config = AppConfig()
    config.metric("cpu.usage").threshold.enabled = True
    config.metric("cpu.usage").threshold.value = 85.0
    config.metric("cpu.temperature").threshold.enabled = False
    doc = build_state(config, {"cpu.usage": Sample("cpu.usage", 12.5, NOW),
                               "cpu.temperature": Sample("cpu.temperature", 93.0, NOW),
                               "network.rx": Sample("network.rx", 1234567.0, NOW)}, [], "en", NOW)
    cpu, temp, net = (doc["metrics"][k] for k in ("cpu.usage", "cpu.temperature", "network.rx"))
    assert cpu["unit"] == "percent" and cpu["max"] == 100.0 and cpu["threshold"] == 85
    assert temp["threshold"] is None and temp["threshold_line"] == 90
    assert cpu["threshold_line"] == 85
    assert net["max"] is None and net["unit"] == "bytes_per_second"   # autoscale
    assert cpu["compact"] == "12%" and temp["compact"] == "93°" and net["compact"] == "1.2M"


def test_compact_text_unknown():
    from systrail.core.model import Unit
    assert compact_text(float("nan"), Unit.PERCENT) == "–"


def test_indicator_and_applet_fields():
    config = AppConfig()
    config.tray.indicators[0].style = "bar"
    config.tray.indicators[0].show_value = False
    config.tray.applet_width = 80
    config.tray.native_applet = "always"
    config.tray.blink_on_alert = False
    doc = build_state(config, {}, [], "en", NOW)
    first = doc["indicators"][0]
    assert first["style"] == "bar" and first["enabled"] is True and first["show_value"] is False
    assert doc["applet"] == {"width": 80, "blink": False, "show_threshold": True,
                             "mode": "always"}
    assert doc["interval"] == config.interval_s and doc["window"] == config.tray.window_s


def test_writer_passes_history_and_file_stays_small(tmp_path):
    path = tmp_path / "state.json"
    config = AppConfig()
    history = History(900)
    every = {}
    from systrail.core import catalog
    for i in range(400):
        poll = {k: Sample(k, 1234.5678 + i, NOW - (399 - i) * 2.0) for k in catalog.keys()}
        history.add_poll(poll)
        every = poll
    StateFileWriter(path, clock=FakeClock(NOW)).write(config, every, [], "en", history=history)
    doc = json.loads(path.read_text())
    assert doc["metrics"]["cpu.usage"]["history"][-1] == 1630          # 1633.5678, 3 digits
    assert path.stat().st_size < 16 * 1024
