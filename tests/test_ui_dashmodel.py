"""Tests of systrail.ui.dashmodel (dashboard edit operations, no Qt)."""

from __future__ import annotations

import pytest

from systrail.config.schema import DashboardConfig, PanelConfig
from systrail.ui.dashmodel import (DashboardEditError, DashboardModel, available_ranges,
                                   clamp_range, layout_grid, validate_panel)


def panel(ident="p", metrics=("cpu.usage",), type_="timeseries", width=2):
    return PanelConfig(ident, "Title", type_, list(metrics), width)


def model():
    return DashboardModel(DashboardConfig(panels=[panel("a"), panel("b"), panel("c")]))


def ids(config):
    return [p.id for p in config.panels]


def test_add_append_and_insert():
    m = model()
    assert ids(m.add(panel("d"))) == ["a", "b", "c", "d"]
    assert ids(m.add(panel("e"), 0)) == ["e", "a", "b", "c", "d"]


def test_add_rejects_duplicates_and_invalid():
    m = model()
    with pytest.raises(DashboardEditError):
        m.add(panel("a"))
    with pytest.raises(DashboardEditError):
        m.add(panel("z", metrics=()))
    with pytest.raises(DashboardEditError):
        m.add(panel("z", metrics=("nope",)))
    with pytest.raises(DashboardEditError):
        m.add(panel("z", type_="pie"))
    with pytest.raises(DashboardEditError):
        m.add(panel("z", width=9))


def test_remove_and_move():
    m = model()
    assert ids(m.remove("b")) == ["a", "c"]
    assert ids(m.move("c", -1)) == ["c", "a"]
    assert ids(m.move("c", -5)) == ["c", "a"]
    with pytest.raises(DashboardEditError):
        m.remove("zzz")


def test_update_replaces_panel():
    m = model()
    new = panel("b", metrics=("memory.usage", "memory.swap"), type_="gauge", width=1)
    config = m.update(new)
    assert config.panels[1].type == "gauge" and config.panels[1].metrics == ["memory.usage",
                                                                             "memory.swap"]


def test_operations_do_not_alias_input():
    original = DashboardConfig(panels=[panel("a")])
    m = DashboardModel(original)
    m.remove("a")
    assert ids(original) == ["a"]


def test_new_id_unique():
    m = DashboardModel(DashboardConfig(panels=[panel("panel-1")]))
    assert m.new_id() == "panel-2"


def test_range_and_columns_validation():
    m = model()
    assert m.set_range(900).range_s == 900
    assert m.set_columns(3).columns == 3
    with pytest.raises(DashboardEditError):
        m.set_range(5)
    with pytest.raises(DashboardEditError):
        m.set_columns(0)


def test_available_ranges_limited_by_history():
    assert available_ranges(900, 2.0) == [60, 300, 900]
    assert available_ranges(10, 1.0) == [60]
    assert clamp_range(3600, 900, 2.0) == 900
    assert clamp_range(10, 900, 2.0) == 60


def test_layout_grid_wraps_rows():
    panels = [panel("a", width=2), panel("b", width=1), panel("c", width=2), panel("d", width=9)]
    grid = [(p.id, r, c, s) for p, r, c, s in layout_grid(panels, 4)]
    assert grid == [("a", 0, 0, 2), ("b", 0, 2, 1), ("c", 1, 0, 2), ("d", 2, 0, 4)]


def test_validate_panel_ok():
    validate_panel(panel())
