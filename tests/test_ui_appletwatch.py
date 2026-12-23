"""Tests of systrail.ui.appletwatch and TrayController.set_hidden (duplicate avoidance)."""

from __future__ import annotations

from ui_helpers import NOW, FakeTrayIcon, make_history, require_qt

require_qt()

import pytest  # noqa: E402

from systrail.config.schema import AppConfig  # noqa: E402
from systrail.config.store import ConfigStore  # noqa: E402
from systrail.core.clock import FakeClock  # noqa: E402
from systrail.ui.appletwatch import CHECK_MS, NativeAppletWatcher  # noqa: E402
from systrail.ui.heartbeat import write_heartbeat  # noqa: E402
from systrail.ui.services import NullAlertEngine, NullDispatcher, Services  # noqa: E402
from systrail.ui.statefile import StateFileWriter  # noqa: E402
from systrail.ui.tray import MenuActions, TrayController  # noqa: E402
from ui_helpers import qapp  # noqa: E402,F401

pytestmark = pytest.mark.usefixtures("qapp")


@pytest.fixture(autouse=True)
def tray_host(monkeypatch):
    """Tray host presence seen by the watcher (never the real session bus)."""
    host = {"present": True}
    monkeypatch.setattr("systrail.ui.appletwatch.tray_host_present", lambda: host["present"])
    return host


class Clock:
    def __init__(self, now=NOW):
        self.now = now

    def __call__(self):
        return self.now


def tray_controller(config):
    icons = []

    def factory():
        icon = FakeTrayIcon()
        icons.append(icon)
        return icon

    ctrl = TrayController(config, make_history(), MenuActions(), icon_factory=factory,
                          now=lambda: NOW)
    return ctrl, icons


def visible(icons):
    return [i for i in icons if i.visible and not i.deleted]


def watcher_for(tmp_path, mode="auto", state_file=True):
    config = AppConfig()
    config.tray.native_applet = mode
    config.state_file = state_file
    ctrl, icons = tray_controller(config)
    clock = Clock()
    path = tmp_path / "applet.json"
    watcher = NativeAppletWatcher(ctrl, lambda: config, path, now=clock)
    return watcher, ctrl, icons, clock, path, config


def test_set_hidden_hides_and_shows_every_icon():
    ctrl, icons = tray_controller(AppConfig())
    count = len(visible(icons))
    assert count > 0
    assert ctrl.set_hidden(True) is True and visible(icons) == []
    assert ctrl.set_hidden(True) is False                     # no change
    assert ctrl.show_message("t", "b") is False               # no balloon from hidden icons
    assert ctrl.set_hidden(False) is True and len(visible(icons)) == count


def test_icons_created_while_hidden_stay_hidden():
    config = AppConfig()
    ctrl, icons = tray_controller(config)
    ctrl.set_hidden(True)
    config = config.copy()
    config.tray.indicators.reverse()                          # reorder recreates every icon
    ctrl.update_config(config)
    assert visible(icons) == [] and ctrl.icons
    ctrl.set_hidden(False)
    assert len(visible(icons)) == len(ctrl.icons)


def test_auto_hides_with_fresh_heartbeat_and_shows_when_stale(tmp_path):
    watcher, ctrl, icons, clock, path, _ = watcher_for(tmp_path)
    assert watcher.check() is True and visible(icons)         # no applet yet
    write_heartbeat("gnome", path, FakeClock(NOW))
    assert watcher.check() is False and not visible(icons) and watcher.applet == "gnome"
    clock.now = NOW + 14
    assert watcher.check() is False
    clock.now = NOW + 16                                       # applet crashed or disabled
    assert watcher.check() is True and visible(icons) and watcher.applet is None


def test_auto_shows_icons_when_heartbeat_removed(tmp_path):
    watcher, ctrl, icons, clock, path, _ = watcher_for(tmp_path)
    write_heartbeat("kde", path, FakeClock(NOW))
    watcher.check()
    path.unlink()
    assert watcher.check() is True and visible(icons)


def test_locked_screen_does_not_register_the_icons(tmp_path, tray_host):
    """GNOME disables the applet and the tray host while locked, and restores both at unlock."""
    watcher, ctrl, icons, _, path, _ = watcher_for(tmp_path)
    write_heartbeat("gnome", path, FakeClock(NOW))
    watcher.check()
    path.unlink()
    tray_host["present"] = False                              # locked
    assert watcher.check() is False and watcher.check() is False and not visible(icons)
    tray_host["present"] = True                               # unlocked, applet not back yet
    assert watcher.check() is False and not visible(icons)
    write_heartbeat("gnome", path, FakeClock(NOW))
    assert watcher.check() is False and not visible(icons)
    path.unlink()                                             # applet disabled by the user
    assert watcher.check() is True and visible(icons)


def test_applet_not_back_after_unlock_shows_the_icons(tmp_path, tray_host):
    watcher, ctrl, icons, _, path, _ = watcher_for(tmp_path)
    write_heartbeat("gnome", path, FakeClock(NOW))
    watcher.check()
    path.unlink()
    tray_host["present"] = False
    watcher.check()
    tray_host["present"] = True
    assert watcher.check() is False
    assert watcher.check() is True and visible(icons)


@pytest.mark.parametrize("applet, present", [("xfce", False), ("gnome", None)])
def test_icons_shown_when_no_lock_can_be_told(tmp_path, tray_host, applet, present):
    watcher, ctrl, icons, _, path, _ = watcher_for(tmp_path)
    write_heartbeat(applet, path, FakeClock(NOW))
    watcher.check()
    path.unlink()
    tray_host["present"] = present
    assert watcher.check() is True and visible(icons)


def test_auto_keeps_icons_without_state_file(tmp_path):
    watcher, ctrl, icons, clock, path, _ = watcher_for(tmp_path, state_file=False)
    write_heartbeat("gnome", path, FakeClock(NOW))
    assert watcher.check() is True and visible(icons)


def test_always_never_shows_icons(tmp_path):
    watcher, ctrl, icons, clock, path, _ = watcher_for(tmp_path, mode="always")
    assert watcher.check() is False and not visible(icons)


def test_never_always_shows_icons(tmp_path):
    watcher, ctrl, icons, clock, path, _ = watcher_for(tmp_path, mode="never")
    write_heartbeat("gnome", path, FakeClock(NOW))
    assert watcher.check() is True and visible(icons)


def test_mode_change_applied_at_next_check(tmp_path):
    watcher, ctrl, icons, clock, path, config = watcher_for(tmp_path, mode="never")
    write_heartbeat("gnome", path, FakeClock(NOW))
    watcher.check()
    config.tray.native_applet = "auto"
    assert watcher.check() is False and not visible(icons)


def test_start_checks_at_once_and_stop(tmp_path):
    watcher, ctrl, icons, clock, path, _ = watcher_for(tmp_path, mode="always")
    watcher.start()
    assert watcher.active and not visible(icons) and watcher._timer.interval() == CHECK_MS
    watcher.stop()
    assert not watcher.active


# --- integration in the application --------------------------------------------------------
class QuietServices(Services):
    def build_collectors(self):
        return [], {}

    def create_alerting(self, config, fallback_notifier=None):
        return NullAlertEngine(), NullDispatcher()

    def create_log_follower(self, config, on_record, on_error):
        return None


def test_app_hides_tray_icons_while_applet_heartbeat_is_fresh(tmp_path, qapp):  # noqa: F811
    from systrail.ui.app import SysTrailApp
    writer = StateFileWriter(tmp_path / "run" / "state.json")
    app = SysTrailApp(ConfigStore(tmp_path / "config.json"), qapp, services=QuietServices(),
                      icon_factory=FakeTrayIcon, state_writer=writer, watch_config=False)
    try:
        assert app.applet_watcher.path == tmp_path / "run" / "applet.json"
        assert app.applet_watcher.check() is True and not app.tray.hidden
        write_heartbeat("gnome", app.applet_watcher.path)
        assert app.applet_watcher.check() is False and app.tray.hidden
        config = app.config.copy()
        config.tray.native_applet = "never"
        app.apply_config(config)                              # re-checked at once
        assert not app.tray.hidden
    finally:
        app.shutdown()


def test_app_never_shows_icons_when_applet_already_runs(tmp_path, qapp):  # noqa: F811
    """Icons that must not be seen are never registered with the panel."""
    from systrail.ui.app import SysTrailApp
    shown = []

    class RecordingIcon(FakeTrayIcon):
        def show(self):
            shown.append(self)
            super().show()

    writer = StateFileWriter(tmp_path / "run" / "state.json")
    heartbeat = tmp_path / "run" / "applet.json"
    write_heartbeat("gnome", heartbeat)
    app = SysTrailApp(ConfigStore(tmp_path / "config.json"), qapp, services=QuietServices(),
                      icon_factory=RecordingIcon, state_writer=writer, watch_config=False)
    try:
        app.applet_watcher.check()
        assert app.tray.icons and app.tray.hidden and shown == []
        heartbeat.unlink()                                    # applet disabled: icons come back
        app.applet_watcher.check()
        assert len(shown) == len(app.tray.icons)
    finally:
        app.shutdown()


def test_settings_tray_page_native_applet_round_trip():
    from systrail.ui.settings import TrayPage
    page = TrayPage()
    config = AppConfig()
    config.tray.native_applet = "always"
    config.tray.applet_width = 72
    page.load(config)
    assert page.native_applet.currentData() == "always" and page.applet_width.value() == 72
    assert [page.native_applet.itemData(i) for i in range(page.native_applet.count())] == \
        ["auto", "always", "never"]
    page.native_applet.setCurrentIndex(page.native_applet.findData("never"))
    page.applet_width.setValue(40)
    out = AppConfig()
    page.store(out)
    assert out.tray.native_applet == "never" and out.tray.applet_width == 40
