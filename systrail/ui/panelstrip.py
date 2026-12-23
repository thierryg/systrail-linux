"""Wide "mini panel" strip rendered from the state file (XFCE genmon, screenshots).

SNI/AppIndicator hosts force square tray icons, so live curves wider than tall can only be
drawn by native panel applets. The GNOME Shell extension and the Plasma widget draw them
themselves (Cairo, QML Canvas). The XFCE Generic Monitor plugin can only show an image: the
``systrail render-panel`` command draws the same strip with this module and genmon displays
the PNG.

The input is the state document (see :mod:`systrail.ui.statefile`), not the live engine, so
the command needs no running collector: it is a pure view, like the other applets. One mini
panel per enabled indicator, left to right: dark rounded background, gradient-filled smooth
curve of the first metric (the second metric as a second line), thin red threshold line,
label at the top left, current value at the top right, red border when in alert. A missing or
stale document draws greyed panels with "—".
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from typing import Any, List, Mapping, Optional, Sequence, Tuple

from systrail.ui.qt import QtCore, QtGui
from systrail.ui.render import (ALERT_COLOR, antialias, area_path, draw_text, draw_threshold_line,
                                fit_font, new_image, qcolor, smooth_path, solid_pen,
                                vertical_gradient)
from systrail.ui.series import nice_ceiling

Qt = QtCore.Qt

PANEL_BG = "#181b1f"
LABEL_COLOR = "#a9adb3"
STALE_COLOR = "#6e7681"
#: Horizontal gap between two mini panels, in pixels.
GAP = 4
#: Minimum age considered stale, whatever the poll interval (seconds).
MIN_STALE_S = 5.0


@dataclass
class MiniSeries:
    """One curve of a mini panel (values evenly spaced over the window, None = gap)."""

    values: List[Optional[float]] = field(default_factory=list)
    color: str = "#3b82f6"
    maximum: Optional[float] = None
    threshold: Optional[float] = None          # active limit: kept inside the scale
    line: Optional[float] = None               # limit to draw, also when the alert is disabled


@dataclass
class MiniPanel:
    """What one mini panel shows (plain data, built by :func:`panels_from_state`)."""

    label: str
    value: str = "—"
    series: List[MiniSeries] = field(default_factory=list)
    alert: bool = False
    stale: bool = False
    show_value: bool = True


def is_stale(state: Optional[Mapping[str, Any]], now: float) -> bool:
    """True when ``state`` is missing or older than three poll intervals."""
    if not isinstance(state, Mapping) or not isinstance(state.get("metrics"), Mapping):
        return True
    try:
        interval = float(state.get("interval") or 2.0)
        age = now - float(state.get("timestamp") or 0.0)
    except (TypeError, ValueError):
        return True
    return age > max(3.0 * interval, MIN_STALE_S)


def _number(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def panels_from_state(state: Optional[Mapping[str, Any]], now: Optional[float] = None
                      ) -> List[MiniPanel]:
    """Mini panels of the enabled indicators of ``state`` (greyed when stale)."""
    now = time.time() if now is None else now
    stale = is_stale(state, now)
    if not isinstance(state, Mapping):
        return [MiniPanel("SysTrail", stale=True)]
    metrics = state.get("metrics") if isinstance(state.get("metrics"), Mapping) else {}
    panels: List[MiniPanel] = []
    for indicator in state.get("indicators") or []:
        if not isinstance(indicator, Mapping) or indicator.get("enabled") is False:
            continue
        found = [metrics[k] for k in indicator.get("metrics") or []
                 if isinstance(metrics.get(k), Mapping)]
        series = [MiniSeries(values=[_number(v) for v in m.get("history") or []],
                             color=str(m.get("color") or "#3b82f6"),
                             maximum=_number(m.get("max")), threshold=_number(m.get("threshold")),
                             line=_number(m.get("threshold_line", m.get("threshold"))))
                  for m in found[:2]]
        first = found[0] if found else {}
        value = str(first.get("compact") or first.get("text") or "–")
        panels.append(MiniPanel(
            label=str(indicator.get("label") or ""),
            value="—" if stale or not found else value,
            series=[] if stale else series,
            alert=not stale and any(bool(m.get("alert")) for m in found),
            stale=stale, show_value=indicator.get("show_value") is not False))
    return panels or [MiniPanel("SysTrail", stale=True)]


def panel_scale(series: Sequence[MiniSeries], include_threshold: bool = True) -> float:
    """Top of the vertical scale shared by the curves of a panel."""
    fixed = [s.maximum for s in series if s.maximum is not None and s.maximum > 0]
    if fixed and len(fixed) == len(series):
        return max(fixed)
    peak = max([v for s in series for v in s.values if v is not None] or [0.0])
    if include_threshold:
        peak = max([peak] + [s.threshold for s in series[:1] if s.threshold is not None])
    return nice_ceiling(peak * 1.05) if peak > 0 else 1.0


def curve_segments(values: Sequence[Optional[float]], top: float, rect: "QtCore.QRectF"
                   ) -> List[List[Tuple[float, float]]]:
    """Pixel points of ``values`` (evenly spaced across ``rect``), split at the gaps."""
    count = len(values)
    if count < 2:
        return []
    step = rect.width() / (count - 1)
    segments: List[List[Tuple[float, float]]] = []
    current: List[Tuple[float, float]] = []
    for i, value in enumerate(values):
        if value is None:
            if current:
                segments.append(current)
            current = []
            continue
        ratio = max(0.0, min(1.0, value / top)) if top > 0 else 0.0
        current.append((rect.left() + i * step, rect.bottom() - ratio * rect.height()))
    if current:
        segments.append(current)
    return [s for s in segments if len(s) >= 2]


class PanelStripRenderer:
    """Draws mini panels side by side into one transparent ``QImage`` (stateless)."""

    def __init__(self, show_threshold: bool = True, blink_on: bool = True) -> None:
        self.show_threshold = show_threshold
        self.blink_on = blink_on

    def render(self, panels: Sequence[MiniPanel], panel_width: int = 56,
               height: int = 24, gap: int = GAP) -> "QtGui.QImage":
        panel_width = max(16, int(panel_width))
        height = max(12, int(height))
        count = max(1, len(panels))
        image = new_image(count * panel_width + (count - 1) * gap, height)
        painter = QtGui.QPainter(image)
        try:
            antialias(painter)
            for i, panel in enumerate(panels):
                rect = QtCore.QRectF(i * (panel_width + gap), 0, panel_width, height)
                self.draw_panel(painter, rect, panel)
        finally:
            painter.end()
        return image

    def draw_panel(self, painter: "QtGui.QPainter", rect: "QtCore.QRectF",
                   panel: MiniPanel) -> None:
        radius = min(5.0, rect.height() * 0.22)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(qcolor(PANEL_BG, 235))
        painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)
        pad = max(1.5, rect.height() * 0.08)
        inner = rect.adjusted(pad, pad, -pad, -pad)
        text_h = max(7.0, rect.height() * 0.36)
        plot = QtCore.QRectF(inner.left(), inner.top() + text_h * 0.55, inner.width(),
                             inner.height() - text_h * 0.55)
        if not panel.stale and panel.series:
            self._curves(painter, plot, panel.series)
        self._texts(painter, inner, text_h, panel)
        if panel.alert and self.blink_on:
            width = max(1.5, rect.height() * 0.08)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(solid_pen(qcolor(ALERT_COLOR), width))
            half = width / 2
            painter.drawRoundedRect(rect.adjusted(half, half, -half, -half), radius, radius)

    def _curves(self, painter: "QtGui.QPainter", plot: "QtCore.QRectF",
                series: Sequence[MiniSeries]) -> None:
        top = panel_scale(series, self.show_threshold)
        line_w = max(1.0, plot.height() * 0.08)
        for index in reversed(range(min(2, len(series)))):     # primary series drawn last
            s = series[index]
            for points in curve_segments(s.values, top, plot):
                line = smooth_path(points)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QtGui.QBrush(vertical_gradient(
                    s.color, plot.top(), plot.bottom(), 150 if index == 0 else 90, 10)))
                painter.drawPath(area_path(line, points, plot.bottom()))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(solid_pen(qcolor(s.color), line_w))
                painter.drawPath(line)
        for s in series[:2] if self.show_threshold else ():
            if s.line is not None and 0 < s.line <= top:
                draw_threshold_line(painter, plot.left(), plot.right(),
                                    plot.bottom() - s.line / top * plot.height())

    def _texts(self, painter: "QtGui.QPainter", inner: "QtCore.QRectF", text_h: float,
               panel: MiniPanel) -> None:
        value = panel.value if panel.show_value or panel.stale else ""
        color = qcolor(STALE_COLOR if panel.stale else "#ffffff")
        if panel.alert:
            color = qcolor(ALERT_COLOR).lighter(125)
        value_font = fit_font(value or "0", inner.width() * 0.62, text_h, bold=True)
        painter.setFont(value_font)
        value_w = QtGui.QFontMetricsF(value_font).horizontalAdvance(value) if value else 0.0
        top_row = QtCore.QRectF(inner.left(), inner.top() - 1, inner.width(), text_h + 1)
        if value:
            draw_text(painter, top_row, value, color,
                      Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop)
        room = inner.width() - value_w - 2
        if panel.label and room > 6:
            label_font = fit_font(panel.label, room, text_h * 0.85, bold=True)
            painter.setFont(label_font)
            draw_text(painter, QtCore.QRectF(inner.left(), top_row.top(), room, text_h),
                      panel.label, qcolor(STALE_COLOR if panel.stale else LABEL_COLOR),
                      Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)


def render_state(state: Optional[Mapping[str, Any]], width: Optional[int] = None,
                 height: int = 24, now: Optional[float] = None) -> "QtGui.QImage":
    """Render the mini panels of ``state`` (``width`` = per panel, default from the state)."""
    applet = state.get("applet") if isinstance(state, Mapping) else None
    applet = applet if isinstance(applet, Mapping) else {}
    if width is None:
        width = int(_number(applet.get("width")) or 56)
    renderer = PanelStripRenderer(show_threshold=applet.get("show_threshold") is not False)
    return renderer.render(panels_from_state(state, now), width, height)
