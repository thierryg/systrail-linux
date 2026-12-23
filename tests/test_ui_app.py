"""Tests of systrail.ui.app (composition root with fake services and tray icons)."""

from __future__ import annotations

import json

from ui_helpers import FakeAlert, FakeTrayIcon, process_events, require_qt

require_qt()

import pytest  # noqa: E402

from systrail.config.store import ConfigStore  # noqa: E402
from systrail.core.model import Sample  # noqa: E402
from systrail.ui.app import QtNotifier, SysTrailApp, WindowManager, tray_hint  # noqa: E402
from systrail.ui.services import NullAlertEngine, NullDispatcher, Services  # noqa: E402
from systrail.ui.statefile import StateFileWriter  # noqa: E402
from ui_helpers import qapp  # noqa: E402,F401

pytestmark = pytest.mark.usefixtures("qapp")


class FakeCollector:
    name = "fake"
    keys = ["cpu.usage", "memory.usage", "cpu.temperature"]

    def available(self):
        return True

    def collect(self, now):
        return [Sample("cpu.usage", 97.0, now), Sample("memory.usage", 40.0, now),
                Sample("cpu.temperature", 50.0, now)]


class FiringEngine(NullAlertEngine):
    def evaluate(self, samples):
        if samples.get("cpu.usage") and samples["cpu.usage"].value > 90:
            return [FakeAlert("cpu.usage", "firing")]
        return []


class FakeDispatcher(NullDispatcher):
    def __init__(self):
        self.tests = []
        self.events = []
        self.configs = []

    def handle(self, event):
        self.events.append(event)

    def test(self, action):
        self.tests.append(action)

    def update_config(self, config):
        self.configs.append(config)


class ProbeDispatcher(FakeDispatcher):
    def __init__(self, config, notifier):
        super().__init__()
        self.config = config
        self.notifier = notifier
        self.closed = False
        self.seen_beep_hz = None

    def test(self, action):
        self.seen_beep_hz = self.config.beep.frequency_hz
        super().test(action)

    def close(self):
        self.closed = True


class FakeServices(Services):
    def __init__(self):
        self.dispatcher = FakeDispatcher()
        self.test_dispatchers = []

    def create_test_dispatcher(self, config, fallback_notifier=None):
        dispatcher = ProbeDispatcher(config, fallback_notifier)
        self.test_dispatchers.append(dispatcher)
        return dispatcher

    def build_collectors(self):
        return [FakeCollector()], {"power.energy": "root only"}

    def create_alerting(self, config, fallback_notifier=None):
        return FiringEngine(), self.dispatcher

    def tts_engines(self):
        return ["espeak"]

    def create_log_follower(self, config, on_record, on_error):
        on_error("journal", "Permission denied")
        return None


@pytest.fixture
def app(tmp_path, qapp):  # noqa: F811
    store = ConfigStore(tmp_path / "config.json")
    writer = StateFileWriter(tmp_path / "run" / "state.json")
    application = SysTrailApp(store, qapp, services=FakeServices(), icon_factory=FakeTrayIcon,
                              state_writer=writer)
    yield application
    application.shutdown()


def test_poll_updates_tray_alerts_and_state_file(app):
    app.engine.poll_once()
    process_events()
    assert app.tracker.is_active("cpu.usage")
    assert app.services.dispatcher.events
    doc = json.loads(app.state_writer.path.read_text())
    assert doc["metrics"]["cpu.usage"]["alert"] is True
    assert doc["alerts"][0]["key"] == "cpu.usage"
    assert "⚠" in app.tray.icons["cpu"].tooltip


def test_saving_config_reconfigures_live(app):
    config = app.config.copy()
    config.interval_s = 7.0
    config.history_size = 50
    config.tray.indicators = config.tray.indicators[:2]
    config.state_file = False
    app.store.save(config)
    process_events()
    assert app.engine.interval == 7.0 and app.history.size == 50
    assert list(app.tray.icons) == [i.id for i in config.tray.indicators]
    assert app.state_writer.enabled is False
    assert app.services.dispatcher.configs[-1].interval_s == 7.0


def test_toggle_indicator_persists(app):
    ident = app.config.tray.indicators[0].id
    app.toggle_indicator(ident, False)
    process_events()
    saved = json.loads(app.store.path.read_text())
    assert saved["tray"]["indicators"][0]["enabled"] is False
    assert ident not in app.tray.icons


def test_pause_and_resume(app):
    app.toggle_pause()
    assert app.tray.paused and not app.engine.running
    app.toggle_pause()
    assert not app.tray.paused and app.engine.running


def test_language_change_applied(app):
    from systrail.i18n import translator
    config = app.config.copy()
    config.language = "fr"
    app.store.save(config)
    process_events()
    try:
        assert app.language == "fr" and translator().language == "fr"
    finally:
        config.language = "en"
        app.store.save(config)
        process_events()


def test_windows_open_once(app):
    app.windows.open_dashboard()
    first = app.windows.dashboard
    app.windows.open("dashboard")
    assert app.windows.dashboard is first and first.isVisible()
    app.windows.open_settings()
    assert app.windows.settings is not None
    app.windows.settings.close()


def test_log_window_starts_follower_and_shows_problem(app):
    app.windows.open_logs()
    process_events()
    assert "Permission denied" in app.windows.logs.banner.text()


def test_test_alert_uses_edited_config_in_dedicated_dispatcher(app):
    config = app.config.copy()
    config.beep.frequency_hz = 1234.0
    thread = app.test_alert("beep", config)
    thread.join(5.0)
    assert not thread.is_alive()
    test_dispatcher = app.services.test_dispatchers[-1]
    assert test_dispatcher.tests == ["beep"] and test_dispatcher.seen_beep_hz == 1234.0
    assert test_dispatcher.closed                          # released once the test is done
    assert test_dispatcher.notifier is app.notifier
    assert app.services.dispatcher.tests == []             # the live dispatcher is untouched
    assert app.services.dispatcher.configs == []
    assert app._alert_tests == []


def test_test_alert_unknown_action_is_ignored(app):
    assert app.test_alert("shout", app.config.copy()) is None
    assert app.services.test_dispatchers == []


def test_test_alert_failure_still_closes(app):
    class Boom(ProbeDispatcher):
        def test(self, action):
            raise RuntimeError("no audio")

    holder = []

    def factory(config, fallback_notifier=None):
        holder.append(Boom(config, fallback_notifier))
        return holder[-1]

    app.services.create_test_dispatcher = factory
    app.test_alert("voice", app.config.copy()).join(5.0)
    assert holder[0].closed


def test_real_test_dispatcher_is_synchronous_and_owns_backends():
    from systrail.alerting import AlertDispatcher
    from systrail.config.schema import AppConfig

    class Rec:
        available = True

        def notify(self, *args):
            pass

    config = AppConfig()
    config.beep.frequency_hz = 777.0
    dispatcher = Services().create_test_dispatcher(config, Rec())
    try:
        assert isinstance(dispatcher, AlertDispatcher) and dispatcher.synchronous
        assert dispatcher.config.beep.frequency_hz == 777.0
    finally:
        dispatcher.close()


def test_dashboard_edit_saved(app):
    dashboard = app.config.dashboard
    dashboard.columns = 2
    app.save_dashboard(dashboard)
    process_events()
    assert json.loads(app.store.path.read_text())["dashboard"]["columns"] == 2


def test_diagnostics_lists_unavailable_metrics(app):
    assert any("root only" in line for line in app.diagnostics())


def test_about_shows_license_and_repository(app, monkeypatch):
    from systrail import APP_COPYRIGHT, APP_URL
    text = app.about_text()
    assert "MIT" in text and APP_COPYRIGHT in text and f'href="{APP_URL}"' in text
    shown = []
    monkeypatch.setattr("systrail.ui.app.QtWidgets.QMessageBox.about",
                        lambda *args: shown.append(args[2]))
    app.windows.open_dashboard()
    app.windows.dashboard.about_button.click()
    assert shown == [text]


def test_shutdown_removes_state_file(app):
    app.engine.poll_once()
    assert app.state_writer.path.exists()
    app.shutdown()
    assert not app.state_writer.path.exists()


def test_qt_notifier_queues_to_tray(app):
    notifier = QtNotifier(app.tray)
    notifier.notify("title", "body", "critical", 1000)
    process_events()
    first = app.tray.icons[app.tray._order[0]]
    assert first.messages and first.messages[0][0] == "title"


def test_tray_hint_per_desktop():
    assert "AppIndicator" in tray_hint({"XDG_CURRENT_DESKTOP": "ubuntu:GNOME"})
    assert "LXDE" in tray_hint({"XDG_CURRENT_DESKTOP": "LXDE"})
    assert tray_hint({}) != ""


def test_window_manager_unknown_name_opens_dashboard(app):
    manager = WindowManager(app)
    manager.open("nonsense")
    assert manager.dashboard is not None
    manager.close_all()


# -- external configuration changes -------------------------------------------------------------
def test_reload_config_applies_external_change(app):
    external = ConfigStore(app.store.path)                 # another process (the CLI)
    config = external.load()
    config.interval_s = 9.0
    external.save(config)
    assert app.reload_config() is True
    assert app.engine.interval == 9.0 and app.config.interval_s == 9.0
    assert app.reload_config() is False                     # same content: nothing to do


def test_reload_config_ignores_own_saves(app):
    config = app.config.copy()
    config.interval_s = 4.0
    app.store.save(config)
    process_events()
    assert app.config.interval_s == 4.0
    assert app.reload_config() is False


def test_reload_config_ignores_invalid_json_and_keeps_file(app):
    app.store.path.write_text("{ broken", encoding="utf-8")
    assert app.reload_config() is False
    assert app.store.path.read_text(encoding="utf-8") == "{ broken"   # not renamed aside


def test_reload_command_from_single_instance(app):
    external = ConfigStore(app.store.path)
    config = external.load()
    config.history_size = 77
    external.save(config)
    app.handle_command("reload-config")
    assert app.history.size == 77


def test_handle_command_opens_windows(app, monkeypatch):
    opened = []
    monkeypatch.setattr(app.windows, "open", opened.append)
    app.handle_command("logs")
    assert opened == ["logs"]


def test_watcher_reloads_after_atomic_rename(app):
    import time
    assert app.config_watcher is not None and app.config_watcher.active
    external = ConfigStore(app.store.path)
    for value in (8.0, 6.0):                                  # the second save tests re-arming
        config = external.load()
        config.interval_s = value
        external.save(config)                                 # temp file + rename
        deadline = time.time() + 5.0
        while app.config.interval_s != value and time.time() < deadline:
            process_events()
            time.sleep(0.02)
        assert app.config.interval_s == value


def test_language_override_wins_over_config(tmp_path, qapp):  # noqa: F811
    from systrail.i18n import translator
    store = ConfigStore(tmp_path / "config.json")
    config = store.load()
    config.language = "fr"
    store.save(config)
    application = SysTrailApp(store, qapp, services=FakeServices(), icon_factory=FakeTrayIcon,
                              state_writer=StateFileWriter(tmp_path / "state.json"),
                              language="de", watch_config=False)
    try:
        assert application.language == "de" and translator().language == "de"
        changed = application.config.copy()
        changed.language = "ja"
        changed.interval_s = 3.0
        application.apply_config(changed)
        assert translator().language == "de"                  # still the session override
        assert json.loads(store.path.read_text())["language"] == "fr"   # never saved
    finally:
        application.shutdown()
        translator().set_language("en")
