"""Time series panel: axes, grid, smooth lines with gradient fill, threshold and legend.

Mirrors Grafana's default time series visualization: value axis on the left with formatted
units, time axis at the bottom, thin red threshold lines with a shaded "bad" region, a
legend table (last / min / max) and a hover crosshair showing the values at the cursor time.
"""

from __future__ import annotations

import time
from typing import List, Optional, Tuple

from systrail.core.units import format_value
from systrail.i18n import tr
from systrail.ui.qt import QtCore, QtGui
from systrail.ui.render import (ALERT_COLOR, area_path, draw_text, draw_threshold_line,
                                map_points, qcolor, smooth_path, solid_pen, vertical_gradient)
from systrail.ui.series import Series, axis_ticks, is_binary, scale_max, time_ticks
from systrail.ui.widgets.base import PANEL_H, PanelWidget, ui_font

Qt = QtCore.Qt

AXIS_W = 62
TIME_AXIS_H = 18
LEGEND_ROW_H = 17


#: Below this legend width only the "Last" value column is shown.
NARROW_LEGEND_W = 340.0


def legend_columns(width: float) -> int:
    """Number of value columns (Last, Min, Max) that fit in a legend ``width`` pixels wide."""
    return 3 if width >= NARROW_LEGEND_W else 1


def format_axis(value: float, series: Series) -> str:
    """Axis label: the series unit with no decimals for large values."""
    if value == 0:
        return format_value(0, series.unit, precision=0)
    return format_value(value, series.unit, precision=0 if value >= 10 else 1)


class TimeseriesPanel(PanelWidget):
    """Multi-series time series with hover crosshair."""

    def __init__(self, config: object, theme: object, parent: object = None) -> None:
        super().__init__(config, theme, parent)
        self.setMouseTracking(True)
        self.hover_x: Optional[float] = None
        self._plot = QtCore.QRectF()

    def preferred_height(self) -> int:
        return PANEL_H + max(0, len(self.config.metrics) - 2) * LEGEND_ROW_H

    # -- hover ---------------------------------------------------------------------------------
    def mouseMoveEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        pos = event.position() if hasattr(event, "position") else event.localPos()
        self.hover_x = pos.x() if self._plot.contains(pos) else None
        self.update()

    def leaveEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        self.hover_x = None
        self.update()

    def hover_time(self) -> Optional[float]:
        """Timestamp under the cursor, or None."""
        if self.hover_x is None or self._plot.width() <= 0:
            return None
        ratio = (self.hover_x - self._plot.left()) / self._plot.width()
        return self.start + max(0.0, min(1.0, ratio)) * (self.end - self.start)

    def hover_values(self) -> List[Tuple[Series, Optional[float]]]:
        when = self.hover_time()
        if when is None:
            return []
        return [(s, s.value_at(when)) for s in self.series]

    # -- painting ------------------------------------------------------------------------------
    def paint_content(self, painter: "QtGui.QPainter", rect: "QtCore.QRectF") -> None:
        t = self.theme
        legend_h = LEGEND_ROW_H * (len(self.series) + 1) + 4
        plot = QtCore.QRectF(rect.left() + AXIS_W, rect.top() + 6, rect.width() - AXIS_W - 4,
                             rect.height() - legend_h - TIME_AXIS_H - 6)
        self._plot = plot
        if plot.height() < 20 or plot.width() < 20:
            return
        top = scale_max(self.series)
        ref = self.series[0]
        # grid and value axis
        painter.setFont(ui_font(11))
        for tick in axis_ticks(top, 4, is_binary(self.series)):
            y = plot.bottom() - tick / top * plot.height()
            painter.setPen(QtGui.QPen(qcolor(t.grid), 1))
            painter.drawLine(QtCore.QPointF(plot.left(), y), QtCore.QPointF(plot.right(), y))
            draw_text(painter, QtCore.QRectF(rect.left(), y - 8, AXIS_W - 8, 16),
                      format_axis(tick, ref), qcolor(t.muted),
                      Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, shadow=False)
        # time axis
        for tick in time_ticks(self.start, self.end, max(2, int(plot.width() / 90))):
            x = plot.left() + (tick - self.start) / (self.end - self.start) * plot.width()
            painter.setPen(QtGui.QPen(qcolor(t.grid), 1))
            painter.drawLine(QtCore.QPointF(x, plot.top()), QtCore.QPointF(x, plot.bottom()))
            label = time.strftime("%H:%M:%S" if self.end - self.start < 600 else "%H:%M",
                                  time.localtime(tick))
            if x + 30 > rect.right() or x - 30 < rect.left():
                continue                                  # label would be clipped
            draw_text(painter, QtCore.QRectF(x - 40, plot.bottom() + 2, 80, TIME_AXIS_H - 2),
                      label, qcolor(t.muted), Qt.AlignmentFlag.AlignCenter, shadow=False)
        self._paint_breach_zone(painter, plot, top)
        painter.save()
        painter.setClipRect(plot.adjusted(-2, -2, 2, 2))
        for series in self.series:
            pts = map_points(series.points, self.start, self.end, top, plot)
            if not pts:
                continue
            if len(pts) == 1:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(qcolor(series.color))
                painter.drawEllipse(QtCore.QPointF(*pts[0]), 3, 3)
                continue
            line = smooth_path(pts)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QtGui.QBrush(vertical_gradient(series.color, plot.top(),
                                                            plot.bottom(), 90, 0)))
            painter.drawPath(area_path(line, pts, plot.bottom()))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(solid_pen(qcolor(series.color), 1.8))
            painter.drawPath(line)
        painter.restore()
        self._paint_thresholds(painter, plot, top)
        self._paint_legend(painter, QtCore.QRectF(rect.left() + 4, plot.bottom() + TIME_AXIS_H + 4,
                                                  rect.width() - 8, legend_h - 4))
        if self.hover_x is not None:
            self._paint_crosshair(painter, plot, top)

    def _paint_breach_zone(self, painter: "QtGui.QPainter", plot: "QtCore.QRectF",
                           top: float) -> None:
        """Tint the alert region of the first active threshold (below the curves)."""
        for series in self.series:
            th = series.threshold
            if th is None or not th.active or not 0 < th.value <= top:
                continue
            y = plot.bottom() - th.value / top * plot.height()
            region = (QtCore.QRectF(plot.left(), plot.top(), plot.width(), y - plot.top())
                      if th.comparator == ">" else
                      QtCore.QRectF(plot.left(), y, plot.width(), plot.bottom() - y))
            painter.fillRect(region, qcolor(ALERT_COLOR, 22))
            return

    def _paint_thresholds(self, painter: "QtGui.QPainter", plot: "QtCore.QRectF",
                          top: float) -> None:
        """One thin red line per distinct threshold, above the curves."""
        for value in {s.threshold.value for s in self.series if s.threshold is not None}:
            if 0 < value <= top:
                draw_threshold_line(painter, plot.left(), plot.right(),
                                    plot.bottom() - value / top * plot.height())

    def _paint_legend(self, painter: "QtGui.QPainter", rect: "QtCore.QRectF") -> None:
        t = self.theme
        painter.setFont(ui_font(11, bold=True))
        # Responsive legend: narrow panels keep only the "Last" column (Grafana does the same).
        count = legend_columns(rect.width())
        cols = (tr("Last"), tr("Min"), tr("Max"))[:count]
        col_w = min(90.0, rect.width() * (0.17 if count == 3 else 0.3))
        name_w = rect.width() - col_w * len(cols)
        header = QtCore.QRectF(rect.left(), rect.top(), rect.width(), LEGEND_ROW_H)
        for i, name in enumerate(cols):
            draw_text(painter, QtCore.QRectF(header.left() + name_w + i * col_w, header.top(),
                                             col_w, LEGEND_ROW_H), name, qcolor(t.muted),
                      Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, shadow=False)
        painter.setFont(ui_font(11))
        metrics = QtGui.QFontMetrics(painter.font())
        for row, series in enumerate(self.series):
            y = rect.top() + LEGEND_ROW_H * (row + 1)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(qcolor(series.color))
            painter.drawRoundedRect(QtCore.QRectF(rect.left(), y + LEGEND_ROW_H / 2 - 2, 14, 4),
                                    1, 1)
            label = metrics.elidedText(series.label, Qt.TextElideMode.ElideRight,
                                       int(name_w - 24))
            draw_text(painter, QtCore.QRectF(rect.left() + 20, y, name_w - 20, LEGEND_ROW_H),
                      label, qcolor(t.text),
                      Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, shadow=False)
            for i, value in enumerate((series.last, series.minimum, series.peak)[:count]):
                text = format_value(value, series.unit) if value is not None else "—"
                color = qcolor(ALERT_COLOR) if (i == 0 and series.in_breach) else qcolor(t.text)
                draw_text(painter, QtCore.QRectF(rect.left() + name_w + i * col_w, y, col_w,
                                                 LEGEND_ROW_H), text, color,
                          Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                          shadow=False)

    def _paint_crosshair(self, painter: "QtGui.QPainter", plot: "QtCore.QRectF",
                         top: float) -> None:
        t = self.theme
        x = self.hover_x
        when = self.hover_time()
        if when is None:
            return
        pen = QtGui.QPen(qcolor(t.muted, 200), 1)
        pen.setStyle(Qt.PenStyle.DashLine)
        painter.setPen(pen)
        painter.drawLine(QtCore.QPointF(x, plot.top()), QtCore.QPointF(x, plot.bottom()))
        rows = []
        for series, value in self.hover_values():
            if value is None:
                continue
            ratio = max(0.0, min(1.0, value / top))
            painter.setPen(solid_pen(qcolor(t.panel), 2))
            painter.setBrush(qcolor(series.color))
            painter.drawEllipse(QtCore.QPointF(x, plot.bottom() - ratio * plot.height()), 4, 4)
            rows.append((series, format_value(value, series.unit)))
        if not rows:
            return
        painter.setFont(ui_font(11))
        metrics = QtGui.QFontMetrics(painter.font())
        title = time.strftime("%H:%M:%S", time.localtime(when))
        width = max([metrics.horizontalAdvance(title)] +
                    [metrics.horizontalAdvance(f"{s.label}  {v}") + 20 for s, v in rows]) + 16
        height = 20 + 16 * len(rows)
        left = x + 12 if x + 12 + width < plot.right() else x - 12 - width
        box = QtCore.QRectF(left, plot.top() + 4, width, height)
        painter.setPen(QtGui.QPen(qcolor(t.border), 1))
        painter.setBrush(qcolor(t.panel_header, 240))
        painter.drawRoundedRect(box, 4, 4)
        draw_text(painter, QtCore.QRectF(box.left() + 8, box.top() + 3, width - 16, 16), title,
                  qcolor(t.muted), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                  shadow=False)
        for i, (series, text) in enumerate(rows):
            y = box.top() + 19 + i * 16
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(qcolor(series.color))
            painter.drawRoundedRect(QtCore.QRectF(box.left() + 8, y + 6, 10, 4), 1, 1)
            draw_text(painter, QtCore.QRectF(box.left() + 24, y, width - 32, 16),
                      f"{series.label}", qcolor(t.text),
                      Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, shadow=False)
            draw_text(painter, QtCore.QRectF(box.left() + 24, y, width - 32, 16), text,
                      qcolor(t.text), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                      shadow=False)
