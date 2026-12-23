"""Tests of systrail.ui.panelstrip (wide mini panels rendered from the state file)."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from ui_helpers import NOW, require_qt  # noqa: E402

require_qt()

import pytest  # noqa: E402

from systrail.config.schema import AppConfig  # noqa: E402
from systrail.core.history import History  # noqa: E402
from systrail.core.model import Sample  # noqa: E402
from systrail.ui.panelstrip import (GAP, MiniPanel, MiniSeries, PanelStripRenderer,  # noqa: E402
                                    curve_segments, is_stale, panel_scale, panels_from_state,
                                    render_state)
from systrail.ui.qt import QtCore, QtGui  # noqa: E402
from systrail.ui.render import ALERT_COLOR  # noqa: E402
from systrail.ui.statefile import build_state  # noqa: E402
from ui_helpers import qapp  # noqa: E402,F401

pytestmark = pytest.mark.usefixtures("qapp")


def live_state(alert=False):
    config = AppConfig()
    history = History(900)
    for i in range(40):
        stamp = NOW - (39 - i) * 2.0
        history.add_poll({"cpu.usage": Sample("cpu.usage", 20.0 + i, stamp),
                          "memory.usage": Sample("memory.usage", 50.0, stamp)})
    samples = {"cpu.usage": history.latest("cpu.usage"),
               "memory.usage": history.latest("memory.usage")}
    alerts = []
    if alert:
        from systrail.ui.alertstate import ActiveAlert
        alerts = [ActiveAlert("cpu.usage", "hot", 59, 50, NOW)]
    return build_state(config, samples, alerts, "en", NOW, history=history)


def test_is_stale():
    state = live_state()
    assert not is_stale(state, NOW + 5)
    assert is_stale(state, NOW + 7)                     # 3 x 2 s interval
    assert is_stale(None, NOW) and is_stale({"timestamp": NOW}, NOW)
    assert is_stale(dict(state, timestamp="x"), NOW)
    assert not is_stale(dict(state, interval=10), NOW + 25)


def test_panels_from_live_state():
    panels = panels_from_state(live_state(), NOW)
    assert [p.label for p in panels] == [i.label for i in AppConfig().tray.indicators
                                         if i.enabled]
    cpu = panels[0]
    assert cpu.value == "59%" and not cpu.stale and not cpu.alert
    assert cpu.series[0].maximum == 100.0 and cpu.series[0].values[-1] == 59
    assert len(panels[2].series) >= 1                   # RAM indicator


def test_panels_stale_and_missing():
    stale = panels_from_state(live_state(), NOW + 3600)
    assert all(p.stale and p.value == "—" and not p.series for p in stale)
    assert panels_from_state(None, NOW)[0].stale
    assert panels_from_state({"metrics": {}, "indicators": []}, NOW)[0].label == "SysTrail"


def test_disabled_indicator_skipped():
    state = live_state()
    state["indicators"][0]["enabled"] = False
    assert panels_from_state(state, NOW)[0].label != "CPU"


def test_panel_scale():
    assert panel_scale([MiniSeries([1.0], maximum=100.0)]) == 100.0
    assert panel_scale([MiniSeries([3.0, None, 7.0])]) == 10.0
    assert panel_scale([MiniSeries([3.0], threshold=40.0)]) == 50.0
    assert panel_scale([MiniSeries([3.0], threshold=40.0)], include_threshold=False) == 5.0
    assert panel_scale([MiniSeries([None])]) == 1.0
    mixed = [MiniSeries([10.0], maximum=100.0), MiniSeries([300.0])]
    assert panel_scale(mixed) == 500.0                  # one autoscaled series: autoscale


def test_disabled_threshold_drawn_without_stretching_the_scale():
    def red_rows(line):
        panel = MiniPanel("", "", [MiniSeries([1.0, 1.0], "#0000ff", 100.0, None, line)])
        image = PanelStripRenderer().render([panel], 56, 26)
        return [y for y in range(26) if pixel(image, 28, y).red() > 200]
    assert len(red_rows(60.0)) == 1                     # one pixel thin
    assert red_rows(None) == [] and red_rows(150.0) == []
    assert panel_scale([MiniSeries([3.0], line=40.0)]) == 5.0


def test_curve_segments_split_at_gaps():
    rect = QtCore.QRectF(0, 0, 40, 10)
    segments = curve_segments([0.0, 5.0, None, 10.0, 10.0, None, 3.0], 10.0, rect)
    assert len(segments) == 2                           # the last single point is dropped
    assert segments[0][0] == (0.0, 10.0) and segments[1][0][1] == 0.0
    assert curve_segments([1.0], 10.0, rect) == []


def pixel(image, x, y):
    return QtGui.QColor(image.pixel(x, y))


def test_render_size_and_content():
    image = render_state(live_state(), width=60, height=24, now=NOW)
    count = len(panels_from_state(live_state(), NOW))
    assert image.width() == count * 60 + (count - 1) * GAP and image.height() == 24
    assert QtGui.QColor.fromRgba(image.pixel(30, 12)).alpha() > 200    # panel background
    assert QtGui.QColor.fromRgba(image.pixel(60 + GAP // 2, 12)).alpha() == 0   # gap


def test_render_alert_border_is_red():
    image = render_state(live_state(alert=True), width=60, height=24, now=NOW)
    color = pixel(image, 30, 23)
    expected = QtGui.QColor(ALERT_COLOR)
    assert abs(color.red() - expected.red()) < 40 and color.green() < 120


def test_render_without_blink_has_no_border():
    renderer = PanelStripRenderer(blink_on=False)
    panels = panels_from_state(live_state(alert=True), NOW)
    image = renderer.render(panels, 60, 24)
    assert pixel(image, 30, 23).red() < 150


def test_render_state_default_width_from_applet_section():
    state = live_state()
    state["applet"]["width"] = 40
    count = len(panels_from_state(state, NOW))
    assert render_state(state, height=20, now=NOW).width() == count * 40 + (count - 1) * GAP
