"""Tests of systrail.ui.series (graph data preparation, no Qt)."""

from __future__ import annotations

from ui_helpers import NOW, make_history

from systrail.config.schema import AppConfig
from systrail.core.model import Unit
from systrail.ui.series import (Series, ThresholdMark, axis_ticks, build_series, is_binary,
                                nice_ceiling, scale_max, time_ticks, top_details, window_points)


def s(points, unit=Unit.PERCENT, maximum=100.0, threshold=None):
    return Series("cpu.usage", "CPU", "#3b82f6", unit, list(points), threshold, maximum)


def test_nice_ceiling_round_values():
    assert nice_ceiling(0.7) == 1.0
    assert nice_ceiling(1.3) == 2.0
    assert nice_ceiling(2.2) == 2.5
    assert nice_ceiling(4) == 5.0
    assert nice_ceiling(73) == 100.0
    assert nice_ceiling(0) == 1.0
    assert nice_ceiling(float("nan")) == 1.0


def test_nice_ceiling_binary_uses_1024_steps():
    mib = 1024 ** 2
    assert nice_ceiling(3.3 * mib, binary=True) == 5 * mib
    assert nice_ceiling(900, binary=True) == 1000


def test_axis_ticks_are_round():
    assert axis_ticks(100, 4) == [0, 25, 50, 75, 100]
    assert axis_ticks(110, 4) == [0, 50, 100]
    assert axis_ticks(0) == [0.0]


def test_time_ticks_round_and_inside():
    ticks = time_ticks(1000.5, 1300.5, 6)
    assert ticks and all(1000.5 <= t <= 1300.5 for t in ticks)
    assert all(t % 60 == 0 for t in ticks)
    assert time_ticks(10, 10) == []


def test_series_statistics():
    series = s([(1, 10.0), (2, 30.0), (3, 20.0)])
    assert series.last == 20.0
    assert series.minimum == 10.0
    assert series.peak == 30.0
    assert series.average == 20.0
    assert series.delta == 10.0
    assert series.value_at(2.2) == 30.0


def test_empty_series_statistics_are_none():
    series = s([])
    assert series.last is None and series.minimum is None and series.average is None
    assert series.delta is None and series.value_at(5) is None and not series.in_breach


def test_breach_follows_comparator():
    assert s([(1, 95.0)], threshold=ThresholdMark(90)).in_breach
    assert not s([(1, 50.0)], threshold=ThresholdMark(90)).in_breach
    assert s([(1, 5.0)], threshold=ThresholdMark(15, "<")).in_breach


def test_scale_max_fixed_and_autoscaled():
    assert scale_max([s([(1, 30.0)])]) == 100.0
    auto = s([(1, 730.0)], unit=Unit.COUNT, maximum=None)
    assert scale_max([auto]) == 1000.0
    with_threshold = s([(1, 10.0)], unit=Unit.COUNT, maximum=None, threshold=ThresholdMark(500))
    assert scale_max([with_threshold]) >= 550
    disabled = s([(1, 10.0)], unit=Unit.COUNT, maximum=None,
                 threshold=ThresholdMark(500, active=False))
    assert scale_max([disabled]) < 50                    # a disabled alert keeps the scale
    assert not s([(1, 95.0)], threshold=ThresholdMark(90, active=False)).in_breach
    assert scale_max([s([], unit=Unit.COUNT, maximum=None)]) == 1.0


def test_is_binary():
    assert is_binary([s([], unit=Unit.BYTES_PER_SECOND, maximum=None)])
    assert not is_binary([s([])])
    assert not is_binary([])


def test_window_points_filters_by_start():
    history = make_history(["cpu.usage"], points=10, step=2.0)
    points = window_points(history, "cpu.usage", NOW - 5)
    assert [t for t, _ in points] == [NOW - 4, NOW - 2, NOW]


def test_build_series_uses_config_color_and_threshold():
    config = AppConfig()
    config.metric("cpu.usage").color = "#123456"
    config.metric("cpu.usage").threshold.enabled = True
    config.metric("cpu.usage").threshold.value = 70
    history = make_history(["cpu.usage"], points=5)
    series = build_series(history, config, "cpu.usage", NOW - 100)
    assert series.color == "#123456"
    assert series.threshold == ThresholdMark(70, ">")
    assert len(series.points) == 5
    assert series.unit is Unit.PERCENT


def test_build_series_with_disabled_threshold_and_details():
    config = AppConfig()
    config.metric("filesystem.usage").threshold.enabled = False
    history = make_history(["filesystem.usage"], points=3)
    series = build_series(history, config, "filesystem.usage", 0)
    assert series.threshold == ThresholdMark(90, ">", active=False)
    assert set(series.details) == {"a", "b"}


def test_top_details_sorted_and_limited():
    assert top_details({"a": 1, "b": 5, "c": 3, "d": float("nan")}, 2) == [("b", 5), ("c", 3)]
