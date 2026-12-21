"""Tests of systrail.ui.dashboard (window, edit mode, panel editor)."""

from __future__ import annotations

from ui_helpers import NOW, make_history, require_qt

require_qt()

import pytest  # noqa: E402

from systrail.config.schema import AppConfig, PanelConfig  # noqa: E402
from systrail.ui.dashboard import DashboardWindow, PanelEditorDialog, range_label  # noqa: E402
from ui_helpers import qapp  # noqa: E402,F401

pytestmark = pytest.mark.usefixtures("qapp")


def window(config=None, changes=None):
    config = config or AppConfig()
    return DashboardWindow(config, make_history(), now=lambda: NOW,
                           alert_keys=lambda: ["cpu.usage"],
                           on_change=(changes.append if changes is not None else None))


def test_builds_one_widget_per_panel_with_data():
    config = AppConfig()
    w = window(config)
    # Only the panels of the current tab are built.
    assert len(w.panels) == len(config.dashboard.panels_of(config.dashboard.current_tab))
    assert all(p.series for p in w.panels)
    assert w.panels[0].alert_keys == ["cpu.usage"]


def test_edit_mode_shows_controls():
    w = window()
    w.show()
    w.edit_button.setChecked(True)
    assert w.add_button.isVisible()
    assert all(p.edit_mode for p in w.panels)
    w.edit_button.setChecked(False)
    assert not w.add_button.isVisible()
    w.close()


def test_add_remove_move_update_report_changes():
    changes = []
    w = window(changes=changes)
    count = len(w.panels)
    w.add_panel(PanelConfig("new", "Swap", "stat", ["memory.swap"], 1))
    assert len(w.panels) == count + 1 and changes[-1].panels[-1].id == "new"
    w.move_panel("new", -1)                        # moves within its tab
    assert changes[-1].panels_of("overview")[-2].id == "new"
    w.update_panel(PanelConfig("new", "Swap!", "gauge", ["memory.swap"], 2))
    assert w.panels[-2].config.title == "Swap!"
    w.remove_panel("new")
    assert len(w.panels) == count and len(changes) == 4


def test_range_selector_limited_and_saved():
    changes = []
    config = AppConfig()
    config.history_size, config.interval_s = 900, 2.0
    w = window(config, changes)
    ranges = [w.range.itemData(i) for i in range(w.range.count())]
    assert ranges == [60, 300, 900]
    w.range.setCurrentIndex(0)
    assert changes[-1].range_s == 60 and w.range_s == 60
    assert w.panels[0].start == NOW - 60


def test_columns_change_relayouts():
    changes = []
    w = window(changes=changes)
    w.columns.setValue(2)
    assert changes[-1].columns == 2


def test_apply_config_theme_and_panels():
    w = window()
    config = AppConfig()
    config.theme = "light"
    config.dashboard.panels = config.dashboard.panels[:2]
    w.apply_config(config)
    assert w.theme.name == "light" and len(w.panels) == 2


def test_refresh_skipped_when_hidden_unless_forced():
    w = window()
    w.panels[0].set_data([], 0, 1)
    w.refresh()
    assert w.panels[0].series == []
    w.refresh(force=True)
    assert w.panels[0].series


def test_panel_editor_dialog_round_trip():
    dialog = PanelEditorDialog(PanelConfig("x", "Old", "timeseries", ["cpu.usage"], 2))
    dialog.title.setText("New")
    dialog.type.setCurrentIndex(dialog.type.findData("bargauge"))
    dialog.width.setValue(3)
    dialog.set_metrics(["filesystem.usage", "filesystem.inodes"])
    panel = dialog.panel()
    assert panel == PanelConfig("x", "New", "bargauge", ["filesystem.usage", "filesystem.inodes"],
                                3)


def test_panel_editor_rejects_empty_selection():
    dialog = PanelEditorDialog(PanelConfig("x", "", "timeseries", ["cpu.usage"], 2))
    dialog.set_metrics([])
    dialog._accept()
    assert dialog.result() == 0 and dialog.error.text()


def test_range_labels():
    assert "1" in range_label(60) and "h" in range_label(3600) and "d" in range_label(86400)


def test_grab_window():
    w = window()
    w.resize(1000, 700)
    assert not w.render_image().isNull()
