"""Tray "metric curves" popup: metric selection, positioning, rendering, tray and settings wiring."""

from __future__ import annotations

from ui_helpers import NOW, FakeTrayIcon, make_history, require_qt  # noqa: F401

require_qt()

import pytest  # noqa: E402

from systrail.config.schema import AppConfig  # noqa: E402
from systrail.core.history import History  # noqa: E402
from systrail.core.model import Sample  # noqa: E402
from systrail.ui.popup import CurvesPopup, curve_keys, popup_position  # noqa: E402
from systrail.ui.qt import QtCore, QtWidgets  # noqa: E402
from ui_helpers import qapp  # noqa: E402,F401

pytestmark = pytest.mark.usefixtures("qapp")
SCREEN = QtCore.QRect(0, 0, 1920, 1080)
SIZE = QtCore.QSize(440, 400)


def history_with(values, key="cpu.usage", step=2.0):
    history = History(500)
    for i, value in enumerate(values):
        history.add_poll({key: Sample(key, value, NOW - (len(values) - i) * step)})
    return history


# --- metric selection ---------------------------------------------------------------------
def test_default_lists_every_collected_metric():
    cfg = AppConfig()
    assert curve_keys(cfg) == cfg.needed_keys()


def test_explicit_selection_in_catalog_order_and_filtered():
    cfg = AppConfig()
    cfg.tray.curves_metrics = ["memory.usage", "cpu.usage", "bogus.metric"]
    assert curve_keys(cfg) == ["cpu.usage", "memory.usage"]
    assert curve_keys(cfg, available=["memory.usage"]) == ["memory.usage"]


def test_selected_metrics_are_collected():
    cfg = AppConfig()
    cfg.metrics["system.uptime"].enabled = False
    cfg.tray.curves_metrics = ["system.uptime"]
    assert "system.uptime" in cfg.needed_keys()


# --- configuration schema -----------------------------------------------------------------
def test_schema_defaults_and_round_trip():
    cfg = AppConfig()
    assert (cfg.tray.click_action, cfg.tray.curves_metrics, cfg.tray.curves_window_s) == \
        ("dashboard", [], 300)
    cfg.tray.click_action = "curves"
    cfg.tray.curves_metrics = ["cpu.usage"]
    cfg.tray.curves_window_s = 600
    back = AppConfig.from_dict(cfg.to_dict())
    assert (back.tray.click_action, back.tray.curves_metrics, back.tray.curves_window_s) == \
        ("curves", ["cpu.usage"], 600)


def test_schema_rejects_bad_values():
    cfg = AppConfig.from_dict({"tray": {"click_action": "explode", "curves_window_s": 5,
                                        "curves_metrics": ["cpu.usage", 3, "nope", "cpu.usage"]}})
    assert cfg.tray.click_action == "dashboard" and cfg.tray.curves_window_s == 300
    assert cfg.tray.curves_metrics == ["cpu.usage"]
    assert len([w for w in cfg.warnings if "tray." in w]) >= 3
    assert AppConfig.from_dict({"tray": {"curves_metrics": "cpu"}}).tray.curves_metrics == []


# --- positioning --------------------------------------------------------------------------
def test_opens_below_a_top_bar_icon():
    pos = popup_position(QtCore.QRect(1800, 0, 24, 24), QtCore.QPoint(), SIZE, SCREEN)
    assert pos.y() == 29 and pos.x() + SIZE.width() <= SCREEN.right()


def test_opens_above_a_bottom_panel_icon():
    pos = popup_position(QtCore.QRect(900, 1050, 24, 24), QtCore.QPoint(), SIZE, SCREEN)
    assert pos.y() + SIZE.height() <= 1050


def test_falls_back_to_cursor_and_stays_on_screen():
    pos = popup_position(QtCore.QRect(), QtCore.QPoint(5, 5), SIZE, SCREEN)
    assert pos.x() >= 4 and pos.y() >= 4
    pos = popup_position(QtCore.QRect(), QtCore.QPoint(1919, 1079), SIZE, SCREEN)
    assert pos.x() + SIZE.width() <= 1920 and pos.y() + SIZE.height() <= 1080


# --- widget -------------------------------------------------------------------------------
def make_popup(values=(10, 20, 95, 40), keys=("cpu.usage",)):
    cfg = AppConfig()
    cfg.tray.curves_metrics = list(keys)
    return CurvesPopup(cfg, history_with(values), now=lambda: NOW)


def test_one_row_per_metric_with_data():
    popup = make_popup()
    popup.refresh(force=True)
    assert len(popup.rows) == 1
    series = popup.rows[0].series
    assert series.key == "cpu.usage" and series.last == 40 and series.peak == 95


def test_breach_is_flagged():
    popup = make_popup(values=(10, 99))
    popup.refresh(force=True)
    assert popup.rows[0].series.in_breach


def test_hidden_popup_does_not_refresh():
    popup = make_popup()
    popup.rows[0].series = None
    popup.refresh()
    assert popup.rows[0].series is None


def test_render_and_empty_state():
    image = make_popup().render_image(440, 200)
    assert not image.isNull() and image.width() == 440
    popup = CurvesPopup(AppConfig(), History(10), now=lambda: NOW, available=lambda: [])
    assert popup.rows == [] and not popup.empty.isHidden()


def test_apply_config_rebuilds_rows():
    popup = make_popup()
    cfg = popup.config.copy()
    cfg.tray.curves_metrics = ["cpu.usage", "memory.usage"]
    popup.apply_config(cfg)
    assert len(popup.rows) == 2


def test_toggle_and_escape():
    popup = make_popup()
    popup.toggle_at(QtCore.QRect(100, 0, 24, 24))
    assert popup.isVisible()
    popup.toggle_at()
    assert not popup.isVisible()


def test_buttons_request_windows():
    popup = make_popup()
    calls = []
    popup.dashboard_requested.connect(lambda: calls.append("dash"))
    popup.settings_requested.connect(lambda: calls.append("settings"))
    popup.dashboard_button.click()
    popup.settings_button.click()
    assert calls == ["dash", "settings"]


# --- tray and settings wiring -------------------------------------------------------------
def test_tray_left_click_follows_click_action():
    from systrail.ui.tray import MenuActions, TrayController
    calls = []
    cfg = AppConfig()
    cfg.tray.click_action = "curves"
    icons = []

    def factory():
        icons.append(FakeTrayIcon())
        return icons[-1]

    actions = MenuActions(open_dashboard=lambda: calls.append("dash"),
                          open_curves=lambda anchor=None: calls.append("curves"))
    TrayController(cfg, make_history(), actions, icon_factory=factory, now=lambda: NOW)
    trigger = QtWidgets.QSystemTrayIcon.ActivationReason
    icons[0].activated.emit(trigger.Trigger)
    icons[0].activated.emit(trigger.DoubleClick)
    assert calls == ["curves", "dash"]


def test_menu_has_curves_entry():
    from systrail.ui.tray import MenuActions, TrayMenuBuilder
    menu = TrayMenuBuilder(MenuActions()).build(AppConfig())
    assert "curves" in [a.objectName() for a in menu.actions()]


def test_settings_page_round_trip():
    from systrail.ui.settings import TrayPage
    page = TrayPage()
    cfg = AppConfig()
    cfg.tray.click_action = "curves"
    cfg.tray.curves_window_s = 900
    cfg.tray.curves_metrics = ["memory.usage"]
    page.load(cfg)
    out = AppConfig()
    page.store(out)
    assert (out.tray.click_action, out.tray.curves_window_s, out.tray.curves_metrics) == \
        ("curves", 900, ["memory.usage"])


def test_ipc_and_cli_know_curves():
    from systrail import cli
    from systrail.ui.ipc import COMMANDS
    assert "curves" in COMMANDS
    assert cli.build_parser().parse_args(["curves"]).command == "curves"
