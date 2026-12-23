"""Tests of the dashboard panel widgets (offscreen painting)."""

from __future__ import annotations

from ui_helpers import NOW, has_color_near, require_qt

require_qt()

import pytest  # noqa: E402

from systrail.config.schema import PANEL_TYPES, PanelConfig  # noqa: E402
from systrail.core.model import Unit  # noqa: E402
from systrail.ui.series import Series, ThresholdMark  # noqa: E402
from systrail.ui.theme import DARK, LIGHT  # noqa: E402
from systrail.ui.widgets import PANEL_WIDGETS, create_panel  # noqa: E402
from systrail.ui.widgets.bargauge import BarGaugePanel, bar_rows  # noqa: E402
from systrail.ui.widgets.stat import format_delta  # noqa: E402
from systrail.ui.widgets.timeseries import TimeseriesPanel  # noqa: E402
from ui_helpers import qapp  # noqa: E402,F401

pytestmark = pytest.mark.usefixtures("qapp")


def make(points, color="#00ff00", threshold=None, unit=Unit.PERCENT, maximum=100.0,
         details=None, key="cpu.usage"):
    return Series(key, "CPU usage", color, unit, points, threshold, maximum, details or {})


FULL = [(NOW - 300 + i * 2, 40 + (i % 20)) for i in range(151)]
DATASETS = {"empty": [], "one": [(NOW, 42.0)], "full": FULL}


@pytest.mark.parametrize("panel_type", PANEL_TYPES)
@pytest.mark.parametrize("dataset", sorted(DATASETS))
@pytest.mark.parametrize("theme", [DARK, LIGHT])
def test_every_panel_paints(panel_type, dataset, theme):
    panel = create_panel(PanelConfig("p", "CPU usage", panel_type, ["cpu.usage"]), theme)
    panel.set_data([make(DATASETS[dataset], threshold=ThresholdMark(90))], NOW - 300, NOW)
    image = panel.render_image(400)
    assert image.width() == 400
    if dataset == "full":
        assert has_color_near(image, "#00ff00", tolerance=120)


def test_factory_registry_and_fallback():
    assert set(PANEL_WIDGETS) == set(PANEL_TYPES)
    panel = create_panel(PanelConfig("p", "t", "unknown", ["cpu.usage"]), DARK)
    assert isinstance(panel, TimeseriesPanel)


def test_threshold_line_in_timeseries():
    panel = create_panel(PanelConfig("p", "t", "timeseries", ["cpu.usage"]), DARK)
    panel.set_data([make(FULL, color="#0000ff", threshold=ThresholdMark(90))], NOW - 300, NOW)
    assert has_color_near(panel.render_image(500), "#f2495c", tolerance=90, minimum=20)
    panel.set_data([make(FULL, color="#0000ff")], NOW - 300, NOW)
    assert not has_color_near(panel.render_image(500), "#f2495c", tolerance=90, minimum=20)


@pytest.mark.parametrize("panel_type", PANEL_TYPES)
@pytest.mark.parametrize("active", [True, False])
def test_threshold_line_on_every_panel_type(panel_type, active):
    panel = create_panel(PanelConfig("p", "t", panel_type, ["cpu.usage"]), DARK)
    panel.set_data([make(FULL, color="#0000ff", threshold=ThresholdMark(90, active=active))],
                   NOW - 300, NOW)
    assert has_color_near(panel.render_image(400), "#f2495c", tolerance=60, minimum=5)
    panel.set_data([make(FULL, color="#0000ff")], NOW - 300, NOW)
    assert not has_color_near(panel.render_image(400), "#f2495c", tolerance=60, minimum=1)


def test_alert_frame_when_metric_in_alert():
    panel = create_panel(PanelConfig("p", "t", "stat", ["cpu.usage"]), DARK)
    panel.set_data([make(FULL, color="#0000ff")], NOW - 300, NOW, ["cpu.usage"])
    assert panel.in_alert
    assert has_color_near(panel.render_image(300), "#f2495c", tolerance=40, minimum=20)


def test_hover_values_at_cursor():
    panel = TimeseriesPanel(PanelConfig("p", "t", "timeseries", ["cpu.usage"]), DARK)
    panel.resize(500, panel.preferred_height())
    panel.set_data([make([(NOW - 10, 1.0), (NOW, 99.0)])], NOW - 10, NOW)
    panel.render_image(500)                                      # computes the plot rect
    assert panel.hover_values() == []
    panel.hover_x = panel._plot.right()
    values = panel.hover_values()
    assert values[0][1] == 99.0
    assert abs(panel.hover_time() - NOW) < 1e-6
    panel.render_image(500)                                      # crosshair painting


def test_timeseries_height_grows_with_series():
    small = TimeseriesPanel(PanelConfig("p", "t", "timeseries", ["cpu.usage"]), DARK)
    big = TimeseriesPanel(PanelConfig("p", "t", "timeseries",
                                      ["cpu.load1", "cpu.load5", "cpu.load15", "cpu.usage"]),
                          DARK)
    assert big.preferred_height() > small.preferred_height()


def test_bar_rows_use_details():
    a = make([(NOW, 50.0)], details={"/": 40.0, "/home": 90.0})
    b = make([(NOW, 10.0)], key="filesystem.inodes")
    rows = bar_rows([a, b])
    assert [r[0] for r in rows][:2] == ["CPU usage · /home", "CPU usage · /"]
    assert rows[-1][1] == 10.0


def test_bargauge_autoscaled_paints():
    panel = BarGaugePanel(PanelConfig("p", "t", "bargauge", ["disk.read"]), DARK)
    panel.set_data([make([(NOW, 3e6)], unit=Unit.BYTES_PER_SECOND, maximum=None,
                         details={"sda": 3e6, "nvme0n1": 1e6})], NOW - 60, NOW)
    assert has_color_near(panel.render_image(400), "#00ff00", tolerance=120)


def test_format_delta():
    assert format_delta(make([(1, 10.0), (2, 13.0)])) == "▲ 3.0 %"
    assert format_delta(make([(1, 10.0), (2, 8.0)])).startswith("▼")
    assert format_delta(make([(1, 10.0)])) == ""
    assert format_delta(make([(1, 5.0), (2, 125.0)], unit=Unit.SECONDS, maximum=None)) == "▲ 120 s"


def test_edit_mode_buttons_emit_signals():
    panel = create_panel(PanelConfig("p1", "t", "gauge", ["cpu.usage"]), DARK)
    got = []
    panel.edit_requested.connect(lambda i: got.append(("edit", i)))
    panel.remove_requested.connect(lambda i: got.append(("remove", i)))
    panel.move_requested.connect(lambda i, o: got.append(("move", i, o)))
    panel.set_edit_mode(True)
    assert panel.edit_mode and not panel._buttons[0].isHidden()
    for button in panel._buttons:
        button.click()
    assert got == [("move", "p1", -1), ("move", "p1", 1), ("edit", "p1"), ("remove", "p1")]
    panel.set_edit_mode(False)
    assert panel._buttons[0].isHidden()
