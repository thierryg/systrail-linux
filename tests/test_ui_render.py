"""Pixel tests of systrail.ui.render.IconRenderer (offscreen)."""

from __future__ import annotations

from ui_helpers import has_color_near, require_qt

require_qt()

import pytest  # noqa: E402

from systrail.core.model import Unit  # noqa: E402
from systrail.ui.render import ALERT_COLOR, IconModel, IconRenderer, smooth_path  # noqa: E402
from systrail.ui.series import Series, ThresholdMark  # noqa: E402

pytestmark = pytest.mark.usefixtures("qapp")
from ui_helpers import qapp  # noqa: E402,F401

NOW = 1000.0
RED = "#ff0000"
GREEN = "#00ff00"


def series(value=50.0, color=RED, threshold=None, unit=Unit.PERCENT, maximum=100.0, n=30):
    pts = [(NOW - 60 + i * 2, value) for i in range(n + 1)]
    return Series("cpu.usage", "CPU", color, unit, pts, threshold, maximum)


def render(style, items, **kwargs):
    kwargs.setdefault("label", "")
    model = IconModel(style=style, series=items, size=64, now=NOW, window_s=60,
                      show_value=kwargs.pop("show_value", False), **kwargs)
    return IconRenderer().render(model)


def test_image_size_and_transparent_corners():
    image = render("graph", [series()])
    assert image.width() == image.height() == 64
    from systrail.ui.qt import QtGui
    assert QtGui.qAlpha(image.pixel(0, 0)) < 60          # rounded panel corner


def test_minimum_size_is_16():
    model = IconModel("graph", "", [series()], size=4, now=NOW)
    assert IconRenderer().render(model).width() == 16


@pytest.mark.parametrize("style", ["graph", "bar", "gauge", "text"])
def test_every_style_uses_metric_color(style):
    image = render(style, [series(color=GREEN)], show_value=(style == "text"))
    assert has_color_near(image, GREEN, tolerance=90)


def test_graph_draws_line_at_value_height():
    image = render("graph", [series(value=50.0, color=GREEN)], show_threshold=False)
    # Plot area spans y ~ 0.06*64+0.22*inner .. bottom; the 50 % line is in the middle of it.
    assert has_color_near(image, GREEN, tolerance=60, region=(10, 32, 54, 44))
    assert not has_color_near(image, GREEN, tolerance=30, region=(10, 4, 54, 14))


def test_graph_second_series_drawn():
    image = render("graph", [series(80.0, RED), series(20.0, GREEN)], show_threshold=False)
    assert has_color_near(image, RED, tolerance=80) and has_color_near(image, GREEN, tolerance=80)


def test_threshold_line_drawn_only_when_enabled():
    th = ThresholdMark(90)
    blue = "#0000ff"
    with_line = render("graph", [series(10.0, blue, th)], show_threshold=True)
    without = render("graph", [series(10.0, blue, th)], show_threshold=False)
    assert has_color_near(with_line, ALERT_COLOR, tolerance=60)
    assert not has_color_near(without, ALERT_COLOR, tolerance=60)


def test_alert_border_and_blink_phase():
    blue = "#0000ff"
    alert = render("graph", [series(10.0, blue)], alert=True, show_threshold=False)
    border = (0, 20, 4, 44)
    assert has_color_near(alert, ALERT_COLOR, tolerance=60, region=border)
    hidden = render("graph", [series(10.0, blue)], alert=True, blink_on=False,
                    show_threshold=False)
    assert not has_color_near(hidden, ALERT_COLOR, tolerance=60, region=border)


def test_gauge_turns_red_past_threshold():
    blue = "#0000ff"
    breached = render("gauge", [series(95.0, blue, ThresholdMark(90))])
    normal = render("gauge", [series(50.0, blue, ThresholdMark(90))])
    assert has_color_near(breached, ALERT_COLOR, tolerance=60, minimum=40)
    assert has_color_near(normal, blue, tolerance=60, minimum=40)


def test_bar_level_proportional():
    full = render("bar", [series(100.0, GREEN)], show_threshold=False)
    low = render("bar", [series(5.0, GREEN)], show_threshold=False)
    top_region = (0, 18, 30, 30)
    assert has_color_near(full, GREEN, tolerance=120, region=top_region)
    assert not has_color_near(low, GREEN, tolerance=120, region=top_region)


def test_autoscaled_two_series_bar():
    rx = series(3e6, RED, unit=Unit.BYTES_PER_SECOND, maximum=None)
    tx = series(1e6, GREEN, unit=Unit.BYTES_PER_SECOND, maximum=None)
    image = render("bar", [rx, tx], show_value=True)
    assert has_color_near(image, GREEN, tolerance=120)


def test_paused_overlay_dims_icon():
    normal = render("graph", [series(50.0, GREEN)])
    paused = render("graph", [series(50.0, GREEN)], paused=True)
    assert has_color_near(normal, GREEN, tolerance=40, minimum=20)
    assert not has_color_near(paused, GREEN, tolerance=40, minimum=20)


def test_empty_series_and_unknown_style_do_not_crash():
    for style in ("graph", "bar", "gauge", "text", "unknown"):
        render(style, [], show_value=True, label="CPU")
        render(style, [series(n=0)], show_value=True, label="CPU")


def test_value_text_drawn():
    with_value = render("graph", [series(50.0, "#0000ff")], show_value=True,
                        show_threshold=False)
    assert has_color_near(with_value, "#ffffff", tolerance=30, minimum=10)


def test_smooth_path_endpoints():
    path = smooth_path([(0, 10), (5, 0), (10, 10), (15, 5)])
    rect = path.boundingRect()
    assert rect.left() == 0 and rect.right() == 15
    assert rect.top() >= 0 and rect.bottom() <= 10                   # no overshoot
    assert smooth_path([]).isEmpty()
