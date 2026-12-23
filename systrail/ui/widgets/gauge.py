"""Gauge panel: one 240 degree arc per metric, colored by threshold state.

Like Grafana's gauge, a thin outer band shows the threshold zones (green on the safe side, red
beyond) and the value arc turns red once the threshold is breached. A thin red line across the arc
marks the threshold itself, also when its alert is disabled (no zones then).
"""

from __future__ import annotations

import math

from systrail.core.units import format_value
from systrail.ui.qt import QtCore, QtGui
from systrail.ui.render import (ALERT_COLOR, THRESHOLD_LINE_W, draw_text, fit_font, qcolor,
                                solid_pen)
from systrail.ui.series import Series, scale_max
from systrail.ui.widgets.base import PanelWidget, ui_font

Qt = QtCore.Qt

START_DEG = 210
SPAN_DEG = 240


def _flat(color: "QtGui.QColor", width: float) -> "QtGui.QPen":
    pen = solid_pen(color, width)
    pen.setCapStyle(Qt.PenCapStyle.FlatCap)
    return pen


class GaugePanel(PanelWidget):
    """Arc gauges, side by side when the panel shows several metrics."""

    def paint_content(self, painter: "QtGui.QPainter", rect: "QtCore.QRectF") -> None:
        count = max(1, len(self.series))
        cell_w = rect.width() / count
        for i, series in enumerate(self.series):
            self.paint_gauge(painter, QtCore.QRectF(rect.left() + i * cell_w, rect.top(), cell_w,
                                                    rect.height()), series)

    def paint_gauge(self, painter: "QtGui.QPainter", rect: "QtCore.QRectF",
                    series: Series) -> None:
        t = self.theme
        label_h = 18 if len(self.series) > 1 else 0
        side = min(rect.width() * 0.9, (rect.height() - label_h) * 1.05)
        thickness = max(6.0, side * 0.1)
        band = max(2.0, thickness * 0.3)
        ring = QtCore.QRectF(rect.center().x() - side / 2 + thickness,
                             rect.top() + thickness + band,
                             side - 2 * thickness, side - 2 * thickness)
        top = scale_max([series])
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(_flat(qcolor(t.grid), thickness))
        painter.drawArc(ring, START_DEG * 16, -SPAN_DEG * 16)
        th = series.threshold
        offset = thickness / 2 + band / 2 + 1.5
        outer = ring.adjusted(-offset, -offset, offset, offset)
        if th is not None and th.active and 0 < th.value < top:
            split = SPAN_DEG * th.value / top
            safe, bad = _flat(qcolor(t.ok), band), _flat(qcolor(ALERT_COLOR), band)
            first, second = (safe, bad) if th.comparator == ">" else (bad, safe)
            painter.setPen(first)
            painter.drawArc(outer, START_DEG * 16, -int(split * 16))
            painter.setPen(second)
            painter.drawArc(outer, int((START_DEG - split) * 16), -int((SPAN_DEG - split) * 16))
        value = series.last
        ratio = max(0.0, min(1.0, (value or 0.0) / top)) if top > 0 else 0.0
        color = ALERT_COLOR if series.in_breach else series.color
        painter.setPen(_flat(qcolor(color), thickness))
        painter.drawArc(ring, START_DEG * 16, -int(SPAN_DEG * 16 * ratio))
        if th is not None and 0 < th.value < top:
            angle = math.radians(START_DEG - SPAN_DEG * th.value / top)
            center, half = ring.center(), ring.width() / 2
            inside, outside = half - thickness / 2, half + thickness / 2 + band + 1.5
            painter.setPen(_flat(qcolor(ALERT_COLOR), THRESHOLD_LINE_W))
            painter.drawLine(
                QtCore.QPointF(center.x() + inside * math.cos(angle),
                               center.y() - inside * math.sin(angle)),
                QtCore.QPointF(center.x() + outside * math.cos(angle),
                               center.y() - outside * math.sin(angle)))
        text = format_value(value, series.unit) if value is not None else "—"
        inner = ring.adjusted(thickness, thickness, -thickness, -thickness)
        painter.setFont(fit_font(text, inner.width() * 0.95, inner.height() * 0.34))
        draw_text(painter, inner, text, qcolor(color).lighter(115 if t.dark else 90),
                  Qt.AlignmentFlag.AlignCenter, shadow=False)
        painter.setFont(ui_font(10))
        c = ring.center()
        r = ring.width() / 2
        for angle, label in ((START_DEG, format_value(0, series.unit, 0)),
                             (START_DEG - SPAN_DEG, format_value(top, series.unit, 0))):
            rad = math.radians(angle)
            x, y = c.x() + r * math.cos(rad), c.y() - r * math.sin(rad) + thickness * 0.6
            draw_text(painter, QtCore.QRectF(x - 40, y, 80, 14), label, qcolor(t.muted),
                      Qt.AlignmentFlag.AlignCenter, shadow=False)
        if label_h:
            painter.setFont(ui_font(11))
            draw_text(painter, QtCore.QRectF(rect.left(), rect.bottom() - label_h, rect.width(),
                                             label_h), series.label, qcolor(t.muted),
                      Qt.AlignmentFlag.AlignCenter, shadow=False)
