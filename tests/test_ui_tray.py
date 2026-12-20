"""Tests of systrail.ui.tray (controller with fake icons, menu builder, tooltips)."""

from __future__ import annotations

from ui_helpers import NOW, FakeTrayIcon, make_history, process_events, require_qt

require_qt()

import pytest  # noqa: E402

from systrail.config.schema import AppConfig, IndicatorConfig  # noqa: E402
from systrail.ui.tray import MenuActions, TrayController, TrayMenuBuilder, tooltip_text  # noqa: E402
from ui_helpers import qapp  # noqa: E402,F401

pytestmark = pytest.mark.usefixtures("qapp")


def controller(config=None, alerts=None, actions=None):
    config = config or AppConfig()
    icons = []

    def factory():
        icon = FakeTrayIcon()
        icons.append(icon)
        return icon

    ctrl = TrayController(config, make_history(), actions or MenuActions(),
                          icon_factory=factory, now=lambda: NOW,
                          alerts=alerts or (lambda: {}))
    return ctrl, icons


def visible(icons):
    return [i for i in icons if i.visible]


def test_one_icon_per_enabled_indicator():
    config = AppConfig()
    ctrl, icons = controller(config)
    assert len(visible(icons)) == len([i for i in config.tray.indicators if i.enabled])
    assert all(i.icon is not None and i.tooltip for i in visible(icons))
    assert all(i.menu is ctrl.menu for i in icons)


def test_disabling_indicator_removes_only_its_icon():
    config = AppConfig()
    ctrl, icons = controller(config)
    created = len(icons)
    config = config.copy()
    config.tray.indicators[1].enabled = False
    ctrl.update_config(config)
    assert len(icons) == created                   # nothing recreated
    assert len(visible(icons)) == created - 1
    assert icons[1].deleted and not icons[1].visible


def test_adding_and_reordering_recreates_in_order():
    config = AppConfig()
    ctrl, icons = controller(config)
    config = config.copy()
    config.tray.indicators.reverse()
    ctrl.update_config(config)
    assert ctrl._order == [i.id for i in config.tray.indicators if i.enabled]
    config = config.copy()
    config.tray.indicators.append(IndicatorConfig("extra", "X", ["memory.swap"]))
    ctrl.update_config(config)
    assert "extra" in ctrl.icons
    assert len(visible(icons)) == len([i for i in config.tray.indicators if i.enabled])


def test_unchanged_config_keeps_icons():
    config = AppConfig()
    ctrl, icons = controller(config)
    count = len(icons)
    ctrl.update_config(config.copy())
    assert len(icons) == count


def test_tooltip_contains_values_and_stats():
    ctrl, icons = controller()
    tip = ctrl.icons["cpu"].tooltip
    assert "CPU usage" in tip and "%" in tip and "max" in tip


def test_tooltip_text_details_and_alert():
    from systrail.core.model import Unit
    from systrail.ui.series import Series
    s = Series("cpu.usage", "CPU usage", "#000000", Unit.PERCENT, [(1, 50.0)],
               details={"cpu0": 90.0, "cpu1": 10.0, "cpu2": 30, "cpu3": 40, "cpu4": 1})
    text = tooltip_text(IndicatorConfig("cpu", "CPU", ["cpu.usage"]), [s], 60,
                        {"cpu.usage": "too hot"})
    assert "cpu0" in text and "cpu4" not in text and "⚠ too hot" in text


def test_alert_starts_blink_timer():
    alerts = {"cpu.usage": "CPU high"}
    ctrl, icons = controller(alerts=lambda: alerts)
    assert ctrl._blink.isActive()
    alerts.clear()
    ctrl.refresh()
    assert not ctrl._blink.isActive() and ctrl.blink_on


def test_paused_state_rebuilds_menu():
    ctrl, _ = controller()
    ctrl.set_paused(True)
    names = {a.objectName(): a.text() for a in ctrl.menu.actions()}
    assert names["pause"] == "Resume monitoring"


def test_show_message_uses_first_icon():
    ctrl, icons = controller()
    assert ctrl.show_message("t", "b", "critical")
    assert visible(icons)[0].messages


def test_close_hides_everything():
    ctrl, icons = controller()
    ctrl.close()
    assert not visible(icons) and ctrl.icons == {}
    assert ctrl.show_message("t", "b") is False


def test_left_click_opens_dashboard():
    opened = []
    ctrl, icons = controller(actions=MenuActions(open_dashboard=lambda: opened.append(1)))
    from systrail.ui.qt import QtWidgets
    icons[0].activated.emit(QtWidgets.QSystemTrayIcon.ActivationReason.Trigger)
    assert opened == [1]


def test_menu_builder_entries_and_callbacks():
    calls = []
    actions = MenuActions(open_dashboard=lambda: calls.append("dash"),
                          toggle_indicator=lambda ident, on: calls.append((ident, on)),
                          quit=lambda: calls.append("quit"))
    config = AppConfig()
    menu = TrayMenuBuilder(actions).build(config)
    names = [a.objectName() for a in menu.actions() if a.objectName()]
    for expected in ("dashboard", "inventory", "logs", "settings", "pause", "about", "quit"):
        assert expected in names
    sub = [a for a in menu.actions() if a.menu() is not None][0].menu()
    entries = sub.actions()
    assert len(entries) == len(config.tray.indicators)
    assert all(a.isCheckable() for a in entries)
    entries[0].setChecked(False)
    [a for a in menu.actions() if a.objectName() == "dashboard"][0].trigger()
    [a for a in menu.actions() if a.objectName() == "quit"][0].trigger()
    process_events()
    assert (config.tray.indicators[0].id, False) in calls
    assert "dash" in calls and "quit" in calls


def test_broken_indicator_does_not_stop_others(monkeypatch):
    ctrl, icons = controller()
    original = ctrl.model_for

    def flaky(indicator, now, alerts=None):
        if indicator.id == "cpu":
            raise RuntimeError("boom")
        return original(indicator, now, alerts)

    monkeypatch.setattr(ctrl, "model_for", flaky)
    for icon in icons:
        icon.tooltip = ""
    ctrl.refresh()
    assert icons[0].tooltip == "" and icons[1].tooltip


# -- icon theme ----------------------------------------------------------------------------------
def test_icon_theme_explicit_choices():
    from systrail.ui.theme import DARK, LIGHT
    from systrail.ui.tray import icon_theme
    assert icon_theme("dark") is DARK and icon_theme("light") is LIGHT


def test_icon_theme_auto_follows_desktop(monkeypatch):
    from systrail.ui import theme as theme_mod
    from systrail.ui.tray import icon_theme
    monkeypatch.setattr(theme_mod, "desktop_prefers_dark", lambda env=None: False)
    assert icon_theme("auto").name == "light"
    monkeypatch.setattr(theme_mod, "desktop_prefers_dark", lambda env=None: True)
    assert icon_theme("auto").name == "dark"
    monkeypatch.setattr(theme_mod, "desktop_prefers_dark", lambda env=None: None)
    assert icon_theme("auto").name == "dark"                 # nothing tells: Grafana dark


def test_models_use_configured_icon_theme():
    config = AppConfig()
    config.theme = "light"
    ctrl, _icons = controller(config)
    indicator = ctrl.enabled_indicators()[0]
    assert ctrl.model_for(indicator, NOW).theme.name == "light"
    config2 = config.copy()
    config2.theme = "dark"
    ctrl.update_config(config2)
    assert ctrl.model_for(indicator, NOW).theme.name == "dark"


def test_theme_change_repaints_only_when_palette_changes(monkeypatch):
    from systrail.ui import theme as theme_mod
    config = AppConfig()
    config.theme = "auto"
    monkeypatch.setattr(theme_mod, "desktop_prefers_dark", lambda env=None: True)
    ctrl, icons = controller(config)
    painted = []
    monkeypatch.setattr(ctrl, "refresh", lambda samples=None: painted.append(1))
    assert ctrl.on_theme_changed() is False and painted == []
    monkeypatch.setattr(theme_mod, "desktop_prefers_dark", lambda env=None: False)
    assert ctrl.on_theme_changed() is True and painted == [1]
    assert ctrl.theme.name == "light"


def test_palette_change_event_triggers_theme_check(monkeypatch):
    from systrail.ui.qt import QtCore, QtGui, QtWidgets
    ctrl, _icons = controller()
    calls = []
    monkeypatch.setattr(ctrl, "on_theme_changed", lambda: calls.append(1))
    app = QtWidgets.QApplication.instance()
    event = QtCore.QEvent(QtCore.QEvent.Type.ApplicationPaletteChange)
    assert ctrl.eventFilter(app, event) is False
    assert ctrl.eventFilter(object(), event) is False         # other objects ignored
    process_events()
    assert calls == [1]
    ctrl.close()
