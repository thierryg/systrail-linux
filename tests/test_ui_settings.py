"""Tests of systrail.ui.settings (round trip of every tab)."""

from __future__ import annotations

from ui_helpers import require_qt

require_qt()

import pytest  # noqa: E402

from systrail.config.schema import AppConfig  # noqa: E402
from systrail.core import catalog  # noqa: E402
from systrail.errors import ConfigError  # noqa: E402
from systrail.i18n import LANGUAGES  # noqa: E402
from systrail.ui.settings import ColorButton, SettingsDialog  # noqa: E402
from ui_helpers import qapp  # noqa: E402,F401

pytestmark = pytest.mark.usefixtures("qapp")


def dialog(config=None, **kwargs):
    return SettingsDialog(config or AppConfig(), **kwargs)


def test_unchanged_round_trip_equals_input():
    config = AppConfig()
    assert dialog(config).result_config() == config


def test_round_trip_of_customized_config():
    config = AppConfig()
    config.language = "ja"
    config.theme = "light"
    config.metric("memory.available").threshold.value = 768 * 1024 ** 2
    config.tray.indicators[0].style = "gauge"
    config.voice.engine = "piper"
    config.logs.files = ["/var/log/messages"]
    assert dialog(config).result_config() == config


def test_general_tab_lists_all_languages():
    d = dialog()
    codes = [d.general.language.itemData(i) for i in range(d.general.language.count())]
    assert codes == ["auto"] + list(LANGUAGES)
    assert LANGUAGES["ko"] in [d.general.language.itemText(i)
                              for i in range(d.general.language.count())]


def test_general_changes():
    d = dialog()
    d.general.language.setCurrentIndex(d.general.language.findData("fr"))
    d.general.theme.setCurrentIndex(d.general.theme.findData("dark"))
    d.general.interval.setValue(5.0)
    d.general.history.setValue(1200)
    d.general.state_file.setChecked(False)
    result = d.result_config()
    assert (result.language, result.theme, result.interval_s, result.history_size,
            result.state_file) == ("fr", "dark", 5.0, 1200, False)
    assert "history" in d.general.history_span.text()


def test_metrics_table_has_every_metric_grouped():
    d = dialog()
    assert set(d.metrics.rows) == set(catalog.keys())
    families = len(catalog.by_family())
    assert d.metrics.table.rowCount() == len(catalog.keys()) + families


def test_metric_threshold_changes_and_units():
    d = dialog()
    row = d.metrics.rows["cpu.temperature"]
    row.enabled.setChecked(False)
    row.color.set_color("#112233")
    row.alert.setChecked(True)
    row.comparator.setCurrentIndex(row.comparator.findData("<"))
    row.value.setValue(80)
    row.duration.setValue(15)
    row.cooldown.setValue(600)
    row.hysteresis.setValue(3)
    row.notify.setChecked(False)
    row.beep.setChecked(True)
    row.voice.setChecked(True)
    row.message.setText("Hot: {value}")
    mem = d.metrics.rows["memory.available"]
    assert mem.value.suffix() == " MiB"
    mem.value.setValue(1024)
    m = d.result_config().metric("cpu.temperature")
    assert (m.enabled, m.color) == (False, "#112233")
    t = m.threshold
    assert (t.enabled, t.comparator, t.value, t.duration_s, t.cooldown_s, t.hysteresis) == \
        (True, "<", 80.0, 15.0, 600.0, 3.0)
    assert (t.actions.notify, t.actions.beep, t.actions.voice, t.message) == \
        (False, True, True, "Hot: {value}")
    assert d.result_config().metric("memory.available").threshold.value == 1024 ** 3


def test_power_units_have_suffixes():
    d = dialog()
    watts = [k for k in catalog.keys() if catalog.get_spec(k).unit.value == "watts"]
    assert watts and all(d.metrics.rows[k].value.suffix() == " W" for k in watts)
    wh = [k for k in catalog.keys() if catalog.get_spec(k).unit.value == "watt_hours"]
    assert all(d.metrics.rows[k].value.suffix() == " Wh" for k in wh)


def test_unavailable_metric_row_has_reason():
    key = catalog.keys()[-1]
    d = dialog(unavailable={key: "root only"})
    for row in range(d.metrics.table.rowCount()):
        item = d.metrics.table.item(row, 0)
        if item is not None and item.text() == catalog.get_spec(key).label:
            assert "root only" in item.toolTip() and item.font().italic()
            break
    else:  # pragma: no cover
        raise AssertionError("row not found")


def test_tray_tab_edit_add_remove_move():
    config = AppConfig()
    d = dialog(config)
    tray = d.tray
    count = len(config.tray.indicators)
    tray.list.setCurrentRow(0)
    tray.label.setText("PROC")
    tray.label.textEdited.emit("PROC")
    tray.style.setCurrentIndex(tray.style.findData("bar"))
    tray.metric2.setCurrentIndex(tray.metric2.findData("cpu.iowait"))
    tray.add_indicator("memory.swap")
    assert tray.list.currentRow() == count
    tray.move_indicator(-1)
    tray.list.setCurrentRow(1)
    tray.remove_indicator()
    tray.icon_size.setValue(48)
    tray.window.setValue(120)
    tray.show_threshold.setChecked(False)
    tray.blink.setChecked(False)
    result = d.result_config().tray
    first = result.indicators[0]
    assert (first.label, first.style, first.metrics) == ("PROC", "bar",
                                                         ["cpu.usage", "cpu.iowait"])
    assert len(result.indicators) == count
    assert any(i.metrics == ["memory.swap"] for i in result.indicators)
    assert (result.icon_size, result.window_s, result.show_threshold, result.blink_on_alert) == \
        (48, 120, False, False)
    assert len({i.id for i in result.indicators}) == len(result.indicators)


def test_alerts_tab_round_trip_and_engines():
    d = dialog(tts_engines=lambda: ["espeak"])
    a = d.alerts
    texts = [a.engine.itemText(i) for i in range(a.engine.count())]
    assert any("eSpeak" in t and "✓" in t for t in texts)
    assert any("Piper" in t and "not installed" in t for t in texts)
    a.notify_enabled.setChecked(False)
    a.urgency.setCurrentIndex(a.urgency.findData("critical"))
    a.notify_timeout.setValue(3.5)
    a.frequency.setValue(660)
    a.beep_volume.setValue(40)
    a.repeat.setValue(3)
    a.voice_enabled.setChecked(True)
    a.engine.setCurrentIndex(a.engine.findData("kokoro"))
    a.kokoro_model.setText("/models/kokoro.onnx")
    a.speed.setValue(1.25)
    r = d.result_config()
    assert (r.notifications.enabled, r.notifications.urgency, r.notifications.timeout_ms) == \
        (False, "critical", 3500)
    assert (r.beep.frequency_hz, r.beep.volume, r.beep.repeat) == (660.0, 0.4, 3)
    assert (r.voice.enabled, r.voice.engine, r.voice.kokoro_model, r.voice.speed) == \
        (True, "kokoro", "/models/kokoro.onnx", 1.25)


def test_logs_tab_round_trip():
    d = dialog()
    d.logs.kernel.setChecked(False)
    d.logs.source.setCurrentIndex(d.logs.source.findData("files"))
    d.logs.files.setPlainText("/var/log/a\n\n  /var/log/b  \n")
    d.logs.max_lines.setValue(2000)
    d.logs.min_priority.setCurrentIndex(4)
    lg = d.result_config().logs
    assert (lg.kernel, lg.source, lg.files, lg.max_lines, lg.min_priority) == \
        (False, "files", ["/var/log/a", "/var/log/b"], 2000, 4)


def test_apply_calls_back_and_accept_closes():
    applied = []
    d = dialog(on_apply=applied.append)
    d.general.interval.setValue(3.0)
    assert d.apply() and applied[-1].interval_s == 3.0
    d.accept_and_apply()
    assert d.result() == 1 and len(applied) == 2


def test_apply_error_is_reported():
    def fail(_config):
        raise ConfigError("disk full")

    d = dialog(on_apply=fail)
    assert d.apply() is False and "disk full" in d.message.text()


def test_restore_defaults_without_saving():
    config = AppConfig()
    config.theme = "light"
    applied = []
    d = dialog(config, on_apply=applied.append)
    d.restore_defaults(confirm=False)
    assert d.result_config() == AppConfig() and applied == []


def test_test_buttons_forward_edited_config():
    calls = []
    d = dialog(on_test=lambda action, cfg: calls.append((action, cfg.beep.frequency_hz)))
    d.alerts.frequency.setValue(1000)
    d.alerts.test_beep.click()
    d.alerts.test_voice.click()
    d.alerts.test_notify.click()
    assert calls == [("beep", 1000.0), ("voice", 1000.0), ("notify", 1000.0)]
    assert dialog().alerts.test_beep.click() is None


def test_color_button_ignores_invalid():
    button = ColorButton("#ff0000")
    button.set_color("not a color")
    assert button.color == "#ff0000"


def test_voice_language_combo_lists_auto_and_native_names():
    a = dialog().alerts
    assert a.voice_language.count() == 1 + len(LANGUAGES)
    assert a.voice_language.itemData(0) == "auto"
    assert a.voice_language.itemText(0) == "Same as interface"
    assert [a.voice_language.itemText(i) for i in range(1, a.voice_language.count())] == \
        list(LANGUAGES.values())
    assert a.voice_language.currentData() == "auto"


@pytest.mark.parametrize("code", ["auto", "fr", "zh-Hant", "ko"])
def test_voice_language_round_trip(code):
    config = AppConfig()
    config.voice.language = code
    d = dialog(config)
    assert d.alerts.voice_language.currentData() == code
    assert d.result_config().voice.language == code


def test_voice_language_change_is_stored():
    d = dialog()
    d.alerts.voice_language.setCurrentIndex(d.alerts.voice_language.findData("ja"))
    result = d.result_config()
    assert result.voice.language == "ja" and result.language == "auto"


# --- voice hint, voice download, translated Qt texts -------------------------------------------------
import os  # noqa: E402
import time  # noqa: E402

from systrail.i18n import LOCALES_DIR, Translator, translator  # noqa: E402
from systrail.ui.qt import QtWidgets  # noqa: E402


@pytest.fixture
def french():
    previous = translator().language
    translator().set_language("fr")
    yield Translator(LOCALES_DIR, "fr")
    translator().set_language(previous)


def voice_dialog(tmp_path, language="fr", engine="piper", downloader=None, **kw):
    config = AppConfig()
    config.language = language
    config.voice.engine = engine
    env = {"XDG_DATA_HOME": str(tmp_path / "data"), "HOME": str(tmp_path)}
    return SettingsDialog(config, env=env, voice_downloader=downloader,
                          tts_engines=lambda: ["piper", "espeak"], **kw), env


def pump(page, timeout=5.0):
    deadline = time.monotonic() + timeout
    while page._download_thread is not None and time.monotonic() < deadline:
        QtWidgets.QApplication.processEvents()
        time.sleep(0.01)
    QtWidgets.QApplication.processEvents()


def test_voice_hint_shown_when_piper_has_no_voice_for_the_language(tmp_path):
    d, _env = voice_dialog(tmp_path)
    a = d.alerts
    assert a.effective_voice_language() == "fr"
    assert not a.voice_hint.isHidden() and "Français" in a.voice_hint.text()
    assert not a.download_voice.isHidden() and "Français" in a.download_voice.text()
    a.engine.setCurrentIndex(a.engine.findData("espeak"))
    assert a.voice_hint.isHidden()


def test_voice_hint_follows_voice_language_and_interface(tmp_path):
    d, _env = voice_dialog(tmp_path, engine="kokoro")
    a = d.alerts
    assert a.voice_hint.isHidden()                                  # Kokoro speaks French
    a.voice_language.setCurrentIndex(a.voice_language.findData("ko"))
    assert "Kokoro" in a.voice_hint.text() and not a.voice_hint.isHidden()
    assert a.download_voice.isHidden()                              # no Piper voice for Korean
    a.voice_language.setCurrentIndex(a.voice_language.findData("auto"))
    d.general.language.setCurrentIndex(d.general.language.findData("ru"))
    assert a.effective_voice_language() == "ru" and "Русский" in a.download_voice.text()


def test_download_button_fetches_the_voice_and_sets_the_model(tmp_path):
    calls = []

    def downloader(language, target, progress):
        calls.append((language, target))
        progress(50, 100)
        folder = os.path.join(target, "piper")
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, "fr_FR-siwis-medium.onnx")
        open(path, "w").close()
        with open(path + ".json", "w") as handle:
            handle.write('{"language": {"code": "fr_FR"}}')
        return path

    d, env = voice_dialog(tmp_path, downloader=downloader)
    a = d.alerts
    a.download_voice.click()
    pump(a)
    assert calls == [("fr", os.path.join(env["XDG_DATA_HOME"], "systrail", "voices"))]
    assert a.piper_model.text().endswith("voices/piper/fr_FR-siwis-medium.onnx")
    assert a.voice_hint.isHidden()
    assert d.result_config().voice.piper_model == a.piper_model.text()


def test_download_errors_are_shown_not_raised(tmp_path):
    from systrail.errors import TTSError

    def failing(language, target, progress):
        raise TTSError("offline")

    d, _env = voice_dialog(tmp_path, downloader=failing)
    d.alerts.download_voice.click()
    pump(d.alerts)
    assert "offline" in d.alerts.voice_status.text() and d.alerts.piper_model.text() == ""

    def crashing(language, target, progress):
        raise RuntimeError("bug")

    d, _env = voice_dialog(tmp_path, downloader=crashing)
    d.alerts.download_voice.click()
    pump(d.alerts)
    assert "bug" in d.alerts.voice_status.text()


def test_download_cancel(tmp_path):
    from systrail.alerting.voices import DownloadCancelled

    def cancellable(language, target, progress):
        for _ in range(500):
            if not progress(1, 0):
                raise DownloadCancelled("cancelled")
            time.sleep(0.01)
        return ""

    d, _env = voice_dialog(tmp_path, downloader=cancellable)
    a = d.alerts
    a.download_voice.click()
    assert not a.download_voice.isEnabled()
    a._cancel.set()
    pump(a)
    assert a.voice_status.text() == "Download cancelled." and a.download_voice.isEnabled()


def test_standard_buttons_are_translated(french):
    d = dialog()
    buttons = QtWidgets.QDialogButtonBox.StandardButton
    for name, source in (("Apply", "Apply"), ("Cancel", "Cancel"),
                         ("RestoreDefaults", "Restore defaults"), ("Ok", "OK")):
        assert d.buttons.button(getattr(buttons, name)).text() == french.tr(source)
    assert d.buttons.button(buttons.Cancel).text() != "Cancel"


def test_test_status_uses_translated_action_names(french):
    d = dialog(on_test=lambda action, cfg: None)
    d.alerts.test_voice.click()
    assert d.message.text() == french.tr("Test sent: {action}", action=french.tr("voice"))
    assert ": voice" not in d.message.text()


def test_kokoro_rows_have_distinct_labels():
    fr = Translator(LOCALES_DIR, "fr")
    for code in LANGUAGES:
        t = Translator(LOCALES_DIR, code)
        assert t.tr("Kokoro voices file") != t.tr("Kokoro voice name"), code
    assert fr.tr("Kokoro voices file") != fr.tr("Kokoro voice name")
