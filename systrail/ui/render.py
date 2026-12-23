"""Rendering of the tray icons: tiny Grafana-style live panels drawn with QPainter.

:class:`IconRenderer` is a stateless, function-like class: given an :class:`IconModel` (plain
data: style, series, threshold, alert state) it returns a ``QImage``. It never touches the tray,
the history or the configuration, which makes it fully testable offscreen (render, then assert
pixel colors). The low-level helpers at the top (:func:`smooth_path`, :func:`draw_text`,
:func:`fit_font`...) are shared with the dashboard panel painters so that tray icons and
dashboard panels look alike.

Styles (Strategy pattern, one method per style, selected through ``_STYLES``):

``graph``  time series of the window, smooth line and vertical gradient fill, two series for
           two-metric indicators, thin red threshold line, value overlay and tiny label;
``bar``    vertical level bar(s) with a threshold tick;
``gauge``  270 degree ring from 0 to the scale maximum, red past the threshold;
``text``   the value only, as large as possible.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from systrail.core.units import compact_value
from systrail.ui.qt import QtCore, QtGui
from systrail.ui.series import Series, scale_max
from systrail.ui.theme import DARK, LIGHT, Theme

Qt = QtCore.Qt

#: Grafana red, used for threshold lines and alert borders whatever the metric color.
ALERT_COLOR = "#f2495c"
PAUSED_COLOR = "#8e9297"
#: Width of the threshold line on every graph, in logical pixels.
THRESHOLD_LINE_W = 1.0


# --- shared painting helpers ------------------------------------------------------------------
def qcolor(value: str, alpha: Optional[int] = None) -> "QtGui.QColor":
    """``QColor`` from ``#rrggbb`` with an optional alpha (0-255)."""
    color = QtGui.QColor(value)
    if not color.isValid():
        color = QtGui.QColor("#888888")
    if alpha is not None:
        color.setAlpha(max(0, min(255, int(alpha))))
    return color


def new_image(width: int, height: int) -> "QtGui.QImage":
    """Transparent ARGB image."""
    image = QtGui.QImage(max(1, width), max(1, height),
                         QtGui.QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(QtGui.QColor(0, 0, 0, 0))
    return image


def antialias(painter: "QtGui.QPainter") -> None:
    painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QtGui.QPainter.RenderHint.TextAntialiasing, True)
    painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform, True)


def smooth_path(points: Sequence[Tuple[float, float]]) -> "QtGui.QPainterPath":
    """Smooth polyline through ``points`` without overshoot.

    Uses quadratic segments between the midpoints of consecutive points (the classic
    "midpoint smoothing"): the curve stays inside the convex hull of the data, so a value at 0
    or 100 % never draws below the axis or above the top, unlike Catmull-Rom splines.
    """
    path = QtGui.QPainterPath()
    if not points:
        return path
    path.moveTo(QtCore.QPointF(*points[0]))
    if len(points) == 1:
        return path
    if len(points) == 2:
        path.lineTo(QtCore.QPointF(*points[1]))
        return path
    for i in range(1, len(points) - 1):
        x0, y0 = points[i]
        x1, y1 = points[i + 1]
        path.quadTo(QtCore.QPointF(x0, y0), QtCore.QPointF((x0 + x1) / 2, (y0 + y1) / 2))
    path.lineTo(QtCore.QPointF(*points[-1]))
    return path


def area_path(line: "QtGui.QPainterPath", points: Sequence[Tuple[float, float]],
              baseline: float) -> "QtGui.QPainterPath":
    """Close ``line`` down to ``baseline`` to fill the area under the curve."""
    area = QtGui.QPainterPath(line)
    if points:
        area.lineTo(QtCore.QPointF(points[-1][0], baseline))
        area.lineTo(QtCore.QPointF(points[0][0], baseline))
        area.closeSubpath()
    return area


def vertical_gradient(color: str, top: float, bottom: float, top_alpha: int = 150,
                      bottom_alpha: int = 10) -> "QtGui.QLinearGradient":
    """Grafana-like "opacity gradient" fill: strong under the line, fading to the axis."""
    gradient = QtGui.QLinearGradient(0, top, 0, bottom)
    gradient.setColorAt(0.0, qcolor(color, top_alpha))
    gradient.setColorAt(1.0, qcolor(color, bottom_alpha))
    return gradient


def fit_font(text: str, max_width: float, max_height: float, bold: bool = True,
             family: str = "") -> "QtGui.QFont":
    """Largest font (in pixels) such that ``text`` fits in ``max_width`` x ``max_height``."""
    font = QtGui.QFont(family) if family else QtGui.QFont()
    font.setBold(bold)
    size = max(4, int(max_height))
    while size > 4:
        font.setPixelSize(size)
        metrics = QtGui.QFontMetricsF(font)
        if metrics.horizontalAdvance(text) <= max_width and metrics.height() * 0.8 <= max_height:
            break
        size -= 1
    font.setPixelSize(size)
    return font


def draw_text(painter: "QtGui.QPainter", rect: "QtCore.QRectF", text: str, color: "QtGui.QColor",
              flags: object = None, shadow: bool = True) -> None:
    """Draw text with a subtle 1 px shadow so it stays legible on light and dark panels."""
    if flags is None:
        flags = Qt.AlignmentFlag.AlignCenter
    if shadow:
        offset = max(1.0, painter.font().pixelSize() / 18.0)
        painter.setPen(QtGui.QColor(0, 0, 0, 170 if color.lightness() > 110 else 60))
        painter.drawText(rect.translated(offset, offset), flags, text)
    painter.setPen(color)
    painter.drawText(rect, flags, text)


def draw_threshold_line(painter: "QtGui.QPainter", left: float, right: float, y: float,
                        width: float = THRESHOLD_LINE_W) -> None:
    """Thin solid red horizontal line at the threshold height.

    A 1 px line is centered on a pixel row, otherwise antialiasing spreads it over two rows.
    """
    if width <= 1.0:
        y = math.floor(y) + 0.5
    pen = QtGui.QPen(qcolor(ALERT_COLOR))
    pen.setWidthF(width)
    pen.setCapStyle(Qt.PenCapStyle.FlatCap)
    painter.setPen(pen)
    painter.drawLine(QtCore.QPointF(left, y), QtCore.QPointF(right, y))


def solid_pen(color: "QtGui.QColor", width: float) -> "QtGui.QPen":
    pen = QtGui.QPen(color)
    pen.setWidthF(width)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    return pen


def map_points(points: Sequence[Tuple[float, float]], start: float, end: float, top: float,
               rect: "QtCore.QRectF") -> List[Tuple[float, float]]:
    """Map ``(timestamp, value)`` to pixel coordinates in ``rect`` (value 0..top, clamped)."""
    span = max(1e-9, end - start)
    top = top if top > 0 else 1.0
    result = []
    for t, v in points:
        if not math.isfinite(v):
            continue
        x = rect.left() + (t - start) / span * rect.width()
        ratio = max(0.0, min(1.0, v / top))
        y = rect.bottom() - ratio * rect.height()
        result.append((max(rect.left(), min(rect.right(), x)), y))
    return result


def threshold_color(series: Series, default: str) -> str:
    """Metric color, or the alert red when the last value breaches the threshold."""
    return ALERT_COLOR if series.in_breach else default


# --- tray icon model and renderer -------------------------------------------------------------
@dataclass
class IconModel:
    """Everything needed to draw one tray icon (plain data, no Qt objects)."""

    style: str
    label: str
    series: List[Series] = field(default_factory=list)
    size: int = 64
    window_s: float = 60.0
    now: float = 0.0
    show_value: bool = True
    show_threshold: bool = True
    alert: bool = False
    blink_on: bool = True              # blink phase: the alert border is hidden when False
    paused: bool = False
    panel: bool = True                 # draw the rounded panel background
    theme: Theme = DARK


class IconRenderer:
    """Draws :class:`IconModel` instances into ``QImage`` objects (stateless)."""

    def __init__(self) -> None:
        self._styles: Dict[str, Callable[["QtGui.QPainter", "QtCore.QRectF", IconModel], None]] = {
            "graph": self._graph, "bar": self._bar, "gauge": self._gauge, "text": self._text}

    @property
    def styles(self) -> List[str]:
        return list(self._styles)

    def render(self, model: IconModel) -> "QtGui.QImage":
        """Return the icon as a ``size`` x ``size`` transparent image."""
        size = max(16, int(model.size))
        image = new_image(size, size)
        painter = QtGui.QPainter(image)
        try:
            antialias(painter)
            rect = QtCore.QRectF(0, 0, size, size)
            self._background(painter, rect, model)
            inner = rect.adjusted(size * 0.06, size * 0.06, -size * 0.06, -size * 0.06)
            draw = self._styles.get(model.style, self._graph)
            draw(painter, inner, model)
            if model.paused:
                self._paused(painter, rect)
            if model.alert and model.blink_on:
                self._alert_border(painter, rect)
        finally:
            painter.end()
        return image

    def render_pixmap(self, model: IconModel) -> "QtGui.QPixmap":
        return QtGui.QPixmap.fromImage(self.render(model))

    # -- common layers -------------------------------------------------------------------------
    @staticmethod
    def _radius(rect: "QtCore.QRectF") -> float:
        return rect.width() * 0.14

    @staticmethod
    def _threshold_width(rect: "QtCore.QRectF") -> float:
        """The tray scales the icon down: keep the line visible once it is about 22 px wide."""
        return max(THRESHOLD_LINE_W, rect.width() * 0.03)

    def _background(self, painter: "QtGui.QPainter", rect: "QtCore.QRectF",
                    model: IconModel) -> None:
        if not model.panel:
            return
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(qcolor(model.theme.panel, 235))
        r = self._radius(rect)
        painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), r, r)

    def _alert_border(self, painter: "QtGui.QPainter", rect: "QtCore.QRectF") -> None:
        width = max(2.0, rect.width() * 0.07)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(solid_pen(qcolor(ALERT_COLOR), width))
        r = self._radius(rect)
        half = width / 2
        painter.drawRoundedRect(rect.adjusted(half, half, -half, -half), r, r)

    def _paused(self, painter: "QtGui.QPainter", rect: "QtCore.QRectF") -> None:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QtGui.QColor(0, 0, 0, 140))
        r = self._radius(rect)
        painter.drawRoundedRect(rect, r, r)
        w = rect.width()
        painter.setBrush(qcolor("#e6e6e6"))
        bar_w, bar_h = w * 0.12, w * 0.42
        top = rect.center().y() - bar_h / 2
        painter.drawRoundedRect(QtCore.QRectF(rect.center().x() - bar_w * 1.5, top, bar_w, bar_h),
                                2, 2)
        painter.drawRoundedRect(QtCore.QRectF(rect.center().x() + bar_w * 0.5, top, bar_w, bar_h),
                                2, 2)

    def _label(self, painter: "QtGui.QPainter", rect: "QtCore.QRectF", model: IconModel) -> float:
        """Draw the tiny label at the top-left; return the height it uses."""
        if not model.label:
            return 0.0
        height = rect.height() * 0.24
        font = fit_font(model.label, rect.width() * 0.9, height, bold=True)
        painter.setFont(font)
        color = qcolor(model.theme.muted if model.theme.dark else model.theme.text)
        draw_text(painter, QtCore.QRectF(rect.left(), rect.top() - rect.height() * 0.02,
                                         rect.width(), height),
                  model.label, color, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
                  shadow=False)
        return height

    def _values(self, painter: "QtGui.QPainter", rect: "QtCore.QRectF", model: IconModel,
                height_ratio: float = 0.5, align: object = None) -> None:
        """Overlay the current value(s), bold, one line per series."""
        if not model.show_value or not model.series:
            return
        texts = [(compact_value(s.last, s.unit) if s.last is not None else "–", s)
                 for s in model.series[:2]]
        lines = len(texts)
        line_h = rect.height() * (height_ratio if lines == 1 else height_ratio * 0.62)
        total = line_h * lines
        top = rect.bottom() - total if align == "bottom" else rect.center().y() - total / 2 \
            + rect.height() * 0.08
        for i, (text, series) in enumerate(texts):
            font = fit_font(text, rect.width(), line_h, bold=True)
            painter.setFont(font)
            if lines == 1:
                color = qcolor("#ffffff" if model.theme.dark else "#111217")
            else:
                color = qcolor(series.color).lighter(135 if model.theme.dark else 80)
            if series.in_breach and model.show_threshold:
                color = qcolor(ALERT_COLOR).lighter(120)
            draw_text(painter, QtCore.QRectF(rect.left(), top + i * line_h, rect.width(), line_h),
                      text, color, Qt.AlignmentFlag.AlignCenter)

    # -- styles --------------------------------------------------------------------------------
    def _graph(self, painter: "QtGui.QPainter", rect: "QtCore.QRectF", model: IconModel) -> None:
        plot = QtCore.QRectF(rect.left(), rect.top() + rect.height() * 0.22, rect.width(),
                             rect.height() * 0.78)
        top = scale_max(model.series, include_threshold=model.show_threshold)
        start = model.now - model.window_s
        line_w = max(1.2, rect.width() * 0.035)
        # Areas first (so no fill ever hides a line), then lines; the primary series last.
        mapped = []
        for index in reversed(range(min(2, len(model.series)))):
            series = model.series[index]
            pts = map_points(series.points, start, model.now, top, plot)
            if len(pts) >= 2:
                mapped.append((index, series, pts, smooth_path(pts)))
        painter.setPen(Qt.PenStyle.NoPen)
        for index, series, pts, line in mapped:
            painter.setBrush(QtGui.QBrush(vertical_gradient(
                series.color, plot.top(), plot.bottom(), 150 if index == 0 else 110, 12)))
            painter.drawPath(area_path(line, pts, plot.bottom()))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for index, series, pts, line in mapped:
            painter.setPen(solid_pen(qcolor(series.color), line_w))
            painter.drawPath(line)
        if model.show_threshold:
            for series in model.series[:2]:
                if series.threshold is not None and 0 < series.threshold.value <= top:
                    y = plot.bottom() - series.threshold.value / top * plot.height()
                    draw_threshold_line(painter, plot.left(), plot.right(), y,
                                        self._threshold_width(rect))
        self._label(painter, rect, model)
        self._values(painter, plot, model, 0.55)

    def _bar(self, painter: "QtGui.QPainter", rect: "QtCore.QRectF", model: IconModel) -> None:
        label_h = rect.height() * 0.22
        area = QtCore.QRectF(rect.left(), rect.top() + label_h, rect.width(),
                             rect.height() - label_h)
        series_list = model.series[:2] or []
        count = max(1, len(series_list))
        gap = area.width() * 0.08
        bar_w = (area.width() * 0.44 - gap * (count - 1)) / count
        top = scale_max(series_list, include_threshold=model.show_threshold) \
            if series_list else 100.0
        track = qcolor(model.theme.grid if model.theme.dark else "#d8dbe0")
        for i, series in enumerate(series_list):
            x = area.left() + i * (bar_w + gap)
            bar = QtCore.QRectF(x, area.top(), bar_w, area.height())
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(track)
            painter.drawRoundedRect(bar, 2, 2)
            value = series.last or 0.0
            ratio = max(0.0, min(1.0, value / top)) if top > 0 else 0.0
            filled = QtCore.QRectF(bar.left(), bar.bottom() - ratio * bar.height(), bar.width(),
                                   ratio * bar.height())
            color = threshold_color(series, series.color) if model.show_threshold \
                else series.color
            gradient = QtGui.QLinearGradient(0, bar.top(), 0, bar.bottom())
            gradient.setColorAt(0.0, qcolor(color).lighter(125))
            gradient.setColorAt(1.0, qcolor(color))
            painter.setBrush(QtGui.QBrush(gradient))
            painter.drawRoundedRect(filled, 2, 2)
            if model.show_threshold and series.threshold is not None \
                    and 0 < series.threshold.value <= top:
                y = bar.bottom() - series.threshold.value / top * bar.height()
                draw_threshold_line(painter, bar.left() - 2, bar.right() + 2, y,
                                    self._threshold_width(rect))
        self._label(painter, rect, model)
        value_rect = QtCore.QRectF(area.left() + area.width() * 0.46, area.top(),
                                   area.width() * 0.54, area.height())
        self._values(painter, value_rect, model, 0.5)

    def _gauge(self, painter: "QtGui.QPainter", rect: "QtCore.QRectF", model: IconModel) -> None:
        series = model.series[0] if model.series else None
        side = min(rect.width(), rect.height())
        pen_w = max(2.5, side * 0.13)
        ring = QtCore.QRectF(rect.center().x() - side / 2 + pen_w / 2,
                             rect.center().y() - side / 2 + pen_w / 2,
                             side - pen_w, side - pen_w)
        track = solid_pen(qcolor(model.theme.grid if model.theme.dark else "#d8dbe0"), pen_w)
        track.setCapStyle(Qt.PenCapStyle.FlatCap)
        painter.setPen(track)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawArc(ring, 225 * 16, -270 * 16)
        if series is not None:
            top = scale_max([series], include_threshold=model.show_threshold)
            value = series.last or 0.0
            ratio = max(0.0, min(1.0, value / top)) if top > 0 else 0.0
            color = threshold_color(series, series.color) if model.show_threshold \
                else series.color
            pen = solid_pen(qcolor(color), pen_w)
            pen.setCapStyle(Qt.PenCapStyle.FlatCap)
            painter.setPen(pen)
            painter.drawArc(ring, 225 * 16, -int(270 * 16 * ratio))
            if model.show_threshold and series.threshold is not None \
                    and 0 < series.threshold.value <= top:
                angle = math.radians(225 - 270 * series.threshold.value / top)
                c = ring.center()
                r_in, r_out = ring.width() / 2 - pen_w * 0.7, ring.width() / 2 + pen_w * 0.7
                painter.setPen(solid_pen(qcolor(ALERT_COLOR), self._threshold_width(rect)))
                painter.drawLine(
                    QtCore.QPointF(c.x() + r_in * math.cos(angle), c.y() - r_in * math.sin(angle)),
                    QtCore.QPointF(c.x() + r_out * math.cos(angle),
                                   c.y() - r_out * math.sin(angle)))
        if model.show_value and series is not None:
            text = compact_value(series.last, series.unit) if series.last is not None else "–"
            inner = ring.adjusted(pen_w * 0.8, pen_w * 0.8, -pen_w * 0.8, -pen_w * 0.8)
            painter.setFont(fit_font(text, inner.width(), inner.height() * 0.62))
            color = qcolor("#ffffff" if model.theme.dark else "#111217")
            draw_text(painter, inner, text, color)
        if model.label:
            painter.setFont(fit_font(model.label, side * 0.42, side * 0.2))
            draw_text(painter, QtCore.QRectF(rect.left(), rect.bottom() - side * 0.22,
                                             rect.width(), side * 0.22),
                      model.label, qcolor(model.theme.muted), Qt.AlignmentFlag.AlignCenter,
                      shadow=False)

    def _text(self, painter: "QtGui.QPainter", rect: "QtCore.QRectF", model: IconModel) -> None:
        label_h = self._label(painter, rect, model)
        area = QtCore.QRectF(rect.left(), rect.top() + label_h, rect.width(),
                             rect.height() - label_h)
        if not model.series:
            return
        lines = model.series[:2]
        line_h = area.height() / len(lines)
        for i, series in enumerate(lines):
            text = compact_value(series.last, series.unit) if series.last is not None else "–"
            painter.setFont(fit_font(text, area.width(), line_h * 0.95))
            color = threshold_color(series, series.color) if model.show_threshold \
                else series.color
            draw_text(painter, QtCore.QRectF(area.left(), area.top() + i * line_h, area.width(),
                                             line_h), text, qcolor(color).lighter(115))


def theme_for_panel(dark: bool) -> Theme:
    """Icon palette for a dark (True) or light (False) panel.

    Used by :func:`systrail.ui.tray.icon_theme`, which decides ``dark`` from ``config.theme``.
    """
    return DARK if dark else LIGHT
