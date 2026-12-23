"""Bar gauge panel: horizontal bars per metric, or per detail entry (per filesystem, core...)."""

from __future__ import annotations

import math
from typing import List, Tuple

from systrail.core.units import format_value
from systrail.ui.qt import QtCore, QtGui
from systrail.ui.render import ALERT_COLOR, THRESHOLD_LINE_W, draw_text, qcolor
from systrail.ui.series import Series, nice_ceiling, top_details
from systrail.ui.widgets.base import PanelWidget, ui_font

Qt = QtCore.Qt

ROW_MIN_H = 22
ROW_MAX_H = 40

Row = Tuple[str, float, Series]


def bar_rows(series_list: List[Series], max_details: int = 6) -> List[Row]:
    """Rows to draw: the detail breakdown of each metric when it has one, else its value."""
    rows: List[Row] = []
    for series in series_list:
        if series.details:
            for name, value in top_details(series.details, max_details):
                label = f"{series.label} · {name}" if len(series_list) > 1 else name
                rows.append((label, value, series))
        elif series.last is not None:
            rows.append((series.label, series.last, series))
    return rows


def bar_top(series: Series, value: float) -> float:
    """Scale of one bar: the metric maximum, else a nice ceiling of the values shown."""
    if series.maximum is not None:
        return float(series.maximum)
    candidates = list(series.details.values()) + [value]
    if series.threshold is not None and series.threshold.active:
        candidates.append(series.threshold.value * 1.1)
    return nice_ceiling(max(candidates) * 1.05)


class BarGaugePanel(PanelWidget):
    """Grafana "gradient" bar gauge."""

    def paint_content(self, painter: "QtGui.QPainter", rect: "QtCore.QRectF") -> None:
        t = self.theme
        rows = bar_rows(self.series)
        if not rows:
            self.paint_no_data(painter, rect)
            return
        rows = rows[:max(1, int(rect.height() // ROW_MIN_H))]
        row_h = min(ROW_MAX_H, rect.height() / len(rows))
        label_w = min(rect.width() * 0.36, 180.0)
        value_w = 80.0
        painter.setFont(ui_font(12))
        metrics = QtGui.QFontMetrics(painter.font())
        for i, (label, value, series) in enumerate(rows):
            y = rect.top() + i * row_h
            draw_text(painter, QtCore.QRectF(rect.left(), y, label_w - 8, row_h),
                      metrics.elidedText(label, Qt.TextElideMode.ElideMiddle, int(label_w - 8)),
                      qcolor(t.text), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                      shadow=False)
            bar = QtCore.QRectF(rect.left() + label_w, y + row_h * 0.2,
                                rect.width() - label_w - value_w, row_h * 0.6)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(qcolor(t.grid))
            painter.drawRoundedRect(bar, 2, 2)
            top = bar_top(series, value)
            ratio = max(0.0, min(1.0, value / top)) if top > 0 else 0.0
            breached = series.threshold is not None and series.threshold.breached(value)
            color = ALERT_COLOR if breached else series.color
            gradient = QtGui.QLinearGradient(bar.left(), 0, bar.right(), 0)
            gradient.setColorAt(0.0, qcolor(series.color, 110))
            gradient.setColorAt(1.0, qcolor(color))
            painter.setBrush(QtGui.QBrush(gradient))
            painter.drawRoundedRect(QtCore.QRectF(bar.left(), bar.top(), bar.width() * ratio,
                                                  bar.height()), 2, 2)
            if series.threshold is not None and 0 < series.threshold.value < top:
                x = math.floor(bar.left() + series.threshold.value / top * bar.width()) + 0.5
                painter.setPen(QtGui.QPen(qcolor(ALERT_COLOR), THRESHOLD_LINE_W))
                painter.drawLine(QtCore.QPointF(x, bar.top() - 2),
                                 QtCore.QPointF(x, bar.bottom() + 2))
            draw_text(painter, QtCore.QRectF(bar.right(), y, value_w, row_h),
                      format_value(value, series.unit), qcolor(color).lighter(110),
                      Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, shadow=False)
