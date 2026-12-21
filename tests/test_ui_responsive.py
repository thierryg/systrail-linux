"""Responsive dashboard: columns adapt to the window width, panels are re-laid out live."""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from systrail.config.schema import AppConfig, PanelConfig  # noqa: E402
from systrail.ui.dashmodel import (MIN_COLUMN_WIDTH, effective_columns,  # noqa: E402
                                   layout_grid, responsive_layout)

P = PanelConfig


def panels():
    return [P("a", "A", "timeseries", ["cpu.usage"], 2), P("b", "B", "gauge", ["cpu.usage"], 1),
            P("c", "C", "gauge", ["memory.usage"], 1), P("d", "D", "stat", ["power.total"], 4)]


# --- pure layout logic --------------------------------------------------------------------
@pytest.mark.parametrize("width,expected", [
    (2000, 4), (1300, 4), (1000, 3), (700, 2), (500, 1), (200, 1), (0, 1)])
def test_effective_columns_follow_width(width, expected):
    assert effective_columns(4, width) == expected


def test_effective_columns_never_exceed_configuration():
    assert effective_columns(2, 5000) == 2 and effective_columns(0, 5000) == 1


def test_min_column_width_is_respected():
    for width in range(300, 3000, 37):
        cols = effective_columns(8, width)
        usable = width - 20 - 8 * (cols - 1)
        assert cols == 1 or usable / cols >= MIN_COLUMN_WIDTH


def test_full_width_layout_is_unchanged():
    assert responsive_layout(panels(), 4, 4) == layout_grid(panels(), 4)


def test_single_column_makes_every_panel_full_width():
    placed = responsive_layout(panels(), 4, 1)
    assert [(r, c, s) for _, r, c, s in placed] == [(0, 0, 1), (1, 0, 1), (2, 0, 1), (3, 0, 1)]


def test_two_columns_keep_proportions():
    placed = {p.id: (r, c, s) for p, r, c, s in responsive_layout(panels(), 4, 2)}
    assert placed["a"] == (0, 0, 1)              # 2 of 4 -> 1 of 2
    assert placed["b"][2] == 1 and placed["c"][2] == 1
    assert placed["d"][1:] == (0, 2)              # full width stays full width


def test_order_is_preserved():
    assert [p.id for p, *_ in responsive_layout(panels(), 4, 3)] == ["a", "b", "c", "d"]


# --- window behavior ----------------------------------------------------------------------
qt = pytest.importorskip("systrail.ui.qt")


@pytest.fixture
def window(qapp_or_none=None):
    from systrail.core.history import History
    from systrail.ui.dashboard import DashboardWindow
    from systrail.ui.qt import QtWidgets
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    cfg = AppConfig()
    cfg.dashboard.panels = panels()
    win = DashboardWindow(cfg, History(10))
    yield win, app
    win.close()
    win.deleteLater()


def grid_positions(win):
    result = {}
    for widget in win.panels:
        index = win.grid.indexOf(widget)
        row, col, _rs, span = win.grid.getItemPosition(index)
        result[widget.config.id] = (row, col, span)
    return result


def test_window_drops_columns_when_narrow_and_restores_them(window):
    win, app = window
    win.resize(1400, 800)
    win.show()
    app.processEvents()
    assert win.effective_columns == 4
    wide_widgets = list(win.panels)
    win.resize(420, 800)
    app.processEvents()
    assert win.effective_columns == 1
    assert all(span == 1 and col == 0 for _r, col, span in grid_positions(win).values())
    assert win.panels == wide_widgets              # re-laid out, not recreated
    win.resize(1400, 800)
    app.processEvents()
    assert win.effective_columns == 4 and grid_positions(win)["a"] == (0, 0, 2)


def test_relayout_is_cheap_when_columns_do_not_change(window):
    win, app = window
    win.resize(1400, 800)
    win.show()
    app.processEvents()
    assert win.relayout() is False and win.relayout(force=True) is True


def test_hidden_window_uses_its_own_width(window):
    win, _app = window
    win.resize(700, 600)
    win.relayout(force=True)
    assert win.effective_columns == 2


def test_minimum_size_allows_phone_like_layout(window):
    win, _app = window
    assert win.minimumWidth() <= 400


def test_narrow_legend_shows_only_last_value():
    from systrail.ui.widgets.timeseries import legend_columns
    assert legend_columns(600) == 3 and legend_columns(250) == 1
