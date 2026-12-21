"""Unit tests of the configuration schema, store and XDG paths."""

from __future__ import annotations

import json
import os
import stat

import pytest

from systrail.config import paths
from systrail.config.schema import (AppConfig, IndicatorConfig, MetricConfig, PanelConfig,
                                    ThresholdConfig)
from systrail.config.store import ConfigStore
from systrail.core import catalog
from systrail.core.model import Comparator
from systrail.errors import ConfigError


# --- schema -----------------------------------------------------------------------------------
def test_defaults_cover_every_metric():
    cfg = AppConfig()
    assert set(cfg.metrics) == set(catalog.keys())
    assert [i.id for i in cfg.tray.indicators] == ["cpu", "gpu", "memory", "disk", "network",
                                                   "temperature", "power"]
    assert cfg.warnings == []


def test_default_metric_config_follows_catalog():
    m = MetricConfig.default_for("power.battery")
    assert m.threshold.enabled and m.threshold.comparator == "<" and m.threshold.value == 15
    assert m.threshold.direction is Comparator.BELOW and m.threshold.hysteresis == 5
    assert MetricConfig.default_for("disk.read").threshold.enabled is False
    assert MetricConfig.default_for("cpu.frequency").enabled is False
    assert MetricConfig.default_for("cpu.frequency").threshold.value == 6000.0
    assert MetricConfig.default_for("disk.read").threshold.value == 500 * 1024 ** 2


def test_default_threshold_never_90_in_a_foreign_unit():
    from systrail.core.model import Unit
    for key in catalog.keys():
        spec = catalog.get_spec(key)
        threshold = MetricConfig.default_for(key).threshold
        if spec.unit is not Unit.PERCENT and spec.unit is not Unit.CELSIUS:
            assert threshold.value != 90.0, key


def test_default_for_fallback_without_catalog_threshold(monkeypatch):
    import dataclasses
    from systrail.config.schema import NO_LIMIT
    original = catalog.get_spec

    def stripped(key):
        return dataclasses.replace(original(key), threshold=None)

    monkeypatch.setattr(catalog, "get_spec", stripped)
    assert MetricConfig.default_for("cpu.usage").threshold.value == 90.0        # percent
    freq = MetricConfig.default_for("cpu.frequency").threshold
    assert freq.value == NO_LIMIT and not freq.enabled
    temp = MetricConfig.default_for("cpu.temperature").threshold
    assert temp.value == 110.0 and not temp.enabled                             # its maximum


def test_round_trip_is_lossless():
    cfg = AppConfig()
    cfg.language = "fr"
    cfg.metric("cpu.usage").color = "#123456"
    cfg.tray.indicators.append(IndicatorConfig("temp", "TMP", ["cpu.temperature"], style="gauge"))
    back = AppConfig.from_dict(json.loads(json.dumps(cfg.to_dict())))
    assert back == cfg and back.warnings == []


def test_to_dict_drops_warnings():
    cfg = AppConfig.from_dict({"bogus": 1})
    assert cfg.warnings and "warnings" not in cfg.to_dict()


@pytest.mark.parametrize("raw,fragment", [
    ({"interval_s": -1}, "config.interval_s"),
    ({"interval_s": True}, "config.interval_s"),
    ({"language": "xx"}, "config.language"),
    ({"theme": "pink"}, "config.theme"),
    ({"metrics": {"cpu.usage": {"color": "red"}}}, "metrics.cpu.usage.color"),
    ({"metrics": {"cpu.usage": {"threshold": {"comparator": "="}}}}, "threshold.comparator"),
    ({"metrics": {"cpu.usage": {"threshold": {"actions": {"beep": "yes"}}}}}, "actions.beep"),
    ({"metrics": {"nope": {}}}, "metrics.nope"),
    ({"metrics": []}, "metrics"),
    ({"tray": {"indicators": "x"}}, "tray.indicators"),
    ({"tray": {"indicators": [{"id": "a", "metrics": ["zz"]}]}}, "tray.indicators[0]"),
    ({"tray": {"indicators": [{"id": "", "metrics": ["cpu.usage"]}]}}, "tray.indicators[0]"),
    ({"tray": {"indicators": [{"id": "a", "metrics": ["cpu.usage"], "style": "3d"}]}}, "style"),
    ({"tray": {"icon_size": 4}}, "tray.icon_size"),
    ({"dashboard": {"panels": [{"id": "p", "metrics": [], "type": "pie"}]}}, "dashboard.panels[0]"),
    ({"dashboard": {"panels": {}}}, "dashboard.panels"),
    ({"beep": {"volume": 2}}, "beep.volume"),
    ({"voice": {"engine": "sam"}}, "voice.engine"),
    ({"voice": {"language": "klingon"}}, "voice.language"),
    ({"voice": {"language": 3}}, "voice.language"),
    ({"logs": {"files": "/var/log/syslog"}}, "logs.files"),
    ({"logs": {"min_priority": 9}}, "logs.min_priority"),
    ({"notifications": {"urgency": "panic"}}, "notifications.urgency"),
    ({"version": 99}, "version"),
    ({"unknown_key": 1}, "unknown_key"),
])
def test_invalid_values_fall_back_with_a_warning(raw, fragment):
    cfg = AppConfig.from_dict(raw)
    assert any(fragment in w for w in cfg.warnings), cfg.warnings
    assert AppConfig.from_dict({}).warnings == []


def test_root_not_an_object():
    cfg = AppConfig.from_dict([1, 2])
    assert cfg.warnings and cfg.interval_s == 2.0


def test_duplicate_indicator_ids_are_dropped():
    raw = {"tray": {"indicators": [{"id": "a", "metrics": ["cpu.usage"]},
                                   {"id": "a", "metrics": ["memory.usage"]}]}}
    cfg = AppConfig.from_dict(raw)
    assert [i.metrics for i in cfg.tray.indicators] == [["cpu.usage"]]
    assert any("duplicate" in w for w in cfg.warnings)


def test_indicator_label_defaults_to_short_name():
    cfg = AppConfig.from_dict({"tray": {"indicators": [{"id": "t", "metrics": ["cpu.temperature"]}]}})
    assert cfg.tray.indicators[0].label == "TMP"


def test_empty_indicator_list_is_allowed():
    assert AppConfig.from_dict({"tray": {"indicators": []}}).tray.indicators == []


def test_integer_coercion():
    cfg = AppConfig.from_dict({"tray": {"icon_size": 48.0}, "beep": {"duration_ms": 100.0}})
    assert cfg.tray.icon_size == 48 and isinstance(cfg.tray.icon_size, int)
    assert cfg.beep.duration_ms == 100


def test_panel_defaults():
    p = PanelConfig.from_dict({"id": "p", "metrics": ["disk.read"]}, 0, type("P", (), {"add": lambda *a: None})())
    assert p.title == "Disk read" and p.type == "timeseries" and p.width == 2


def test_needed_keys_merge_enabled_indicators_and_panels():
    cfg = AppConfig()
    for m in cfg.metrics.values():
        m.enabled = False
    cfg.dashboard.panels = []
    cfg.tray.indicators = [IndicatorConfig("n", "NET", ["network.rx", "network.tx"]),
                           IndicatorConfig("off", "OFF", ["gpu.usage"], enabled=False)]
    cfg.metric("cpu.usage").enabled = True
    assert cfg.needed_keys() == ["cpu.usage", "network.rx", "network.tx"]


def test_metric_accessor_recreates_missing_entries():
    cfg = AppConfig()
    del cfg.metrics["cpu.usage"]
    assert cfg.metric("cpu.usage").color == catalog.get_spec("cpu.usage").color


def test_copy_is_deep():
    cfg = AppConfig()
    other = cfg.copy()
    other.metric("cpu.usage").color = "#000000"
    assert cfg.metric("cpu.usage").color != "#000000"


def test_threshold_direction():
    assert ThresholdConfig(comparator="<").direction is Comparator.BELOW


# --- store ------------------------------------------------------------------------------------
def test_store_missing_file_gives_defaults(tmp_path):
    store = ConfigStore(tmp_path / "c.json")
    assert not store.exists() and store.load() == AppConfig()


def test_store_save_and_load(tmp_path):
    store = ConfigStore(tmp_path / "sub" / "c.json")
    cfg = AppConfig()
    cfg.interval_s = 5.0
    store.save(cfg)
    assert store.exists() and store.load().interval_s == 5.0
    assert not [p for p in (tmp_path / "sub").iterdir() if p.name.startswith(".config-")]
    assert stat.S_IMODE(os.stat(store.path).st_mode) == 0o644


def test_store_corrupt_file_is_kept_aside(tmp_path):
    path = tmp_path / "c.json"
    path.write_text("{not json", encoding="utf-8")
    cfg = ConfigStore(path).load()
    assert cfg.interval_s == 2.0 and "invalid JSON" in cfg.warnings[0]
    assert not path.exists() and list(tmp_path.glob("c.json.corrupt-*"))


def test_store_load_existing_for_live_reload(tmp_path):
    path = tmp_path / "c.json"
    store = ConfigStore(path)
    assert store.load_existing() is None                     # missing: keep running config
    cfg = AppConfig()
    cfg.interval_s = 7.0
    store.save(cfg)
    assert store.load_existing().interval_s == 7.0
    path.write_text("{half written", encoding="utf-8")
    assert store.load_existing() is None
    assert path.read_text(encoding="utf-8") == "{half written"   # never renamed aside
    assert not list(tmp_path.glob("c.json.corrupt-*"))


def test_store_load_existing_reports_schema_warnings(tmp_path):
    path = tmp_path / "c.json"
    path.write_text('{"interval_s": "fast"}', encoding="utf-8")
    cfg = ConfigStore(path).load_existing()
    assert cfg is not None and cfg.warnings and cfg.interval_s == 2.0


def test_store_notifies_listeners_and_isolates_failures(tmp_path):
    store = ConfigStore(tmp_path / "c.json")
    got = []
    store.add_listener(lambda c: (_ for _ in ()).throw(RuntimeError("x")))
    store.add_listener(got.append)
    store.save(AppConfig())
    assert len(got) == 1


def test_store_reset(tmp_path):
    store = ConfigStore(tmp_path / "c.json")
    cfg = AppConfig()
    cfg.language = "ja"
    store.save(cfg)
    assert store.reset().language == "auto" and store.load().language == "auto"


def test_store_write_error_is_wrapped(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    with pytest.raises(ConfigError):
        ConfigStore(blocker / "c.json").save(AppConfig())


def test_store_read_error_is_wrapped(tmp_path):
    directory = tmp_path / "c.json"
    directory.mkdir()
    with pytest.raises(ConfigError):
        ConfigStore(directory).load()


# --- paths ------------------------------------------------------------------------------------
def test_xdg_paths_honor_environment():
    env = {"HOME": "/home/u", "XDG_CONFIG_HOME": "/cfg", "XDG_DATA_HOME": "/data",
           "XDG_STATE_HOME": "/state", "XDG_RUNTIME_DIR": "/run/user/1000"}
    assert str(paths.config_dir(env)) == "/cfg/systrail"
    assert str(paths.data_dir(env)) == "/data/systrail"
    assert str(paths.state_dir(env)) == "/state/systrail"
    assert str(paths.state_file(env)) == "/run/user/1000/systrail/state.json"


def test_xdg_paths_defaults_and_relative_values_ignored():
    env = {"HOME": "/home/u", "XDG_CONFIG_HOME": "relative"}
    assert str(paths.config_file(env)) == "/home/u/.config/systrail/config.json"
    assert str(paths.data_dir(env)) == "/home/u/.local/share/systrail"
    assert str(paths.runtime_dir(env)).startswith("/tmp/systrail-")


def test_config_file_override():
    assert str(paths.config_file({"HOME": "/h", "SYSTRAIL_CONFIG": "/x/y.json"})) == "/x/y.json"


def test_voice_language_default_and_round_trip():
    assert AppConfig().voice.language == "auto"
    for code in ("auto", "en", "fr", "zh-Hant", "ko"):
        cfg = AppConfig.from_dict({"voice": {"language": code}})
        assert cfg.voice.language == code and cfg.warnings == []
        assert AppConfig.from_dict(json.loads(json.dumps(cfg.to_dict()))) == cfg


def test_invalid_voice_language_falls_back_to_auto():
    cfg = AppConfig.from_dict({"voice": {"language": "xx", "engine": "piper"}})
    assert cfg.voice.language == "auto" and cfg.voice.engine == "piper"
    assert any("voice.language" in w for w in cfg.warnings)
