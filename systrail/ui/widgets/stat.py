"""Stat panel: big value, sparkline with its threshold line and the change since its start."""

from __future__ import annotations

from systrail.core.model import Unit
from systrail.core.units import format_value
from systrail.ui.qt import QtCore, QtGui
from systrail.ui.render import (ALERT_COLOR, area_path, draw_text, draw_threshold_line, fit_font,
                                map_points, qcolor, smooth_path, solid_pen, vertical_gradient)
from systrail.ui.series import Series, scale_max
from systrail.ui.widgets.base import PanelWidget, ui_font

Qt = QtCore.Qt


def format_delta(series: Series) -> str:
    """``"▲ 3.0 %"`` / ``"▼ 1.2 MiB/s"`` / ``""`` when unknown or zero."""
    delta = series.delta
    if delta is None or abs(delta) < 1e-9:
        return ""
    arrow = "▲" if delta > 0 else "▼"
    if series.unit is Unit.SECONDS:              # a duration delta reads better in seconds
        return f"{arrow} {abs(delta):.0f} s"
    return f"{arrow} {format_value(abs(delta), series.unit)}"


class StatPanel(PanelWidget):
    """Big-number tiles with a background sparkline (one tile per metric)."""

    def paint_content(self, painter: "QtGui.QPainter", rect: "QtCore.QRectF") -> None:
        count = max(1, len(self.series))
        horizontal = rect.width() / count >= 110
        for i, series in enumerate(self.series):
            if horizontal:
                cell = QtCore.QRectF(rect.left() + i * rect.width() / count, rect.top(),
                                     rect.width() / count, rect.height())
            else:
                cell = QtCore.QRectF(rect.left(), rect.top() + i * rect.height() / count,
                                     rect.width(), rect.height() / count)
            self.paint_stat(painter, cell.adjusted(3, 2, -3, -2), series)

    def paint_stat(self, painter: "QtGui.QPainter", rect: "QtCore.QRectF",
                   series: Series) -> None:
        t = self.theme
        color = ALERT_COLOR if series.in_breach else series.color
        spark = QtCore.QRectF(rect.left(), rect.top() + rect.height() * 0.5, rect.width(),
                              rect.height() * 0.5)
        top = scale_max([series])
        pts = map_points(series.points, self.start, self.end, top, spark)
        if len(pts) >= 2:
            line = smooth_path(pts)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QtGui.QBrush(vertical_gradient(color, spark.top(), spark.bottom(),
                                                            80, 5)))
            painter.drawPath(area_path(line, pts, spark.bottom()))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(solid_pen(qcolor(color), 1.6))
            painter.drawPath(line)
        if series.threshold is not None and 0 < series.threshold.value <= top:
            draw_threshold_line(painter, spark.left(), spark.right(),
                                spark.bottom() - series.threshold.value / top * spark.height())
        painter.setFont(ui_font(11))
        draw_text(painter, QtCore.QRectF(rect.left(), rect.top(), rect.width(), 16),
                  series.label, qcolor(t.muted), Qt.AlignmentFlag.AlignCenter, shadow=False)
        text = format_value(series.last, series.unit) if series.last is not None else "—"
        value_rect = QtCore.QRectF(rect.left(), rect.top() + 16, rect.width(),
                                   rect.height() * 0.4)
        painter.setFont(fit_font(text, rect.width() * 0.9, value_rect.height()))
        draw_text(painter, value_rect, text, qcolor(color).lighter(115 if t.dark else 85),
                  Qt.AlignmentFlag.AlignCenter, shadow=t.dark)
        delta = format_delta(series)
        if delta:
            painter.setFont(ui_font(11, bold=True))
            draw_text(painter, QtCore.QRectF(rect.left(), value_rect.bottom(), rect.width(), 16),
                      delta, qcolor(t.muted), Qt.AlignmentFlag.AlignCenter, shadow=False)
