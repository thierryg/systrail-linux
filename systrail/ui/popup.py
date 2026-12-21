"""Tray "metric curves" popup: one Grafana-style sparkline per metric, next to the tray.

Optional view (``tray.click_action = "curves"``, or the "Metric curves" menu entry): a compact,
frameless, always-on-top panel opened from the tray icon, listing every selected metric with its
color, current value, a mini time series (smooth line, gradient fill, dashed threshold line) and
min/max over ``tray.curves_window_s``. Rows turn red when the last value breaches the threshold.
The popup closes on Escape, on a click outside (``Qt.Popup`` semantics) or from its buttons.

Positioning: next to the tray icon geometry when the tray host reports it (XEmbed, some SNI
hosts), else next to the mouse cursor (the click position, i.e. the tray), always clamped to the
available geometry of that screen.
"""

from __future__ import annotations

import time
from typing import Callable, List, Optional, Sequence

from systrail.config.schema import AppConfig
from systrail.core import catalog
from systrail.core.units import format_value
from systrail.i18n import tr
from systrail.ui.render import (ALERT_COLOR, antialias, area_path, dashed_pen, draw_text,
                                map_points, qcolor, smooth_path, vertical_gradient)
from systrail.ui.series import Series, build_series, scale_max
from systrail.ui.qt import QtCore, QtGui, QtWidgets, Signal
from systrail.ui.theme import Theme, apply_theme, resolve_theme
from systrail.ui.widgets.base import ui_font

Qt = QtCore.Qt

ROW_H = 46
POPUP_W = 440
MAX_HEIGHT_RATIO = 0.75


def curve_keys(config: AppConfig, available: Optional[Sequence[str]] = None) -> List[str]:
    """Metrics listed in the popup, in catalog order.

    ``tray.curves_metrics`` when set (unknown keys ignored), else every metric SysTrail collects
    (``config.needed_keys()``). ``available`` (keys this machine can produce) filters the result.
    """
    wanted = [k for k in config.tray.curves_metrics if catalog.has_spec(k)]
    if not wanted:
        wanted = config.needed_keys()
    order = {k: i for i, k in enumerate(catalog.keys())}
    keys = sorted(dict.fromkeys(wanted), key=lambda k: order.get(k, 1 << 20))
    if available is not None:
        allowed = set(available)
        keys = [k for k in keys if k in allowed]
    return keys


def popup_position(anchor: "QtCore.QRect", cursor: "QtCore.QPoint", size: "QtCore.QSize",
                   screen: "QtCore.QRect") -> "QtCore.QPoint":
    """Top-left corner of the popup: below/above the tray icon (or the cursor), on screen.

    The tray is usually in a top bar (GNOME, XFCE, LXDE) or a bottom panel (KDE, Windows-like
    layouts): the popup opens on the side with room and is clamped inside ``screen``.
    """
    if anchor.isValid() and not anchor.isEmpty():
        x = anchor.center().x() - size.width() // 2
        below = anchor.bottom() + 6
        above = anchor.top() - 6 - size.height()
    else:
        x = cursor.x() - size.width() // 2
        below = cursor.y() + 16
        above = cursor.y() - 16 - size.height()
    y = below if below + size.height() <= screen.bottom() else above
    x = max(screen.left() + 4, min(x, screen.right() - size.width() - 4))
    y = max(screen.top() + 4, min(y, screen.bottom() - size.height() - 4))
    return QtCore.QPoint(int(x), int(y))


class CurveRow(QtWidgets.QWidget):
    """One metric: swatch, label, current value, sparkline, min/max."""

    def __init__(self, theme: Theme, parent: object = None) -> None:
        super().__init__(parent)
        self.theme = theme
        self.series: Optional[Series] = None
        self.start = 0.0
        self.end = 1.0
        self.setFixedHeight(ROW_H)
        self.setMinimumWidth(320)

    def set_data(self, series: Series, start: float, end: float) -> None:
        self.series, self.start, self.end = series, start, end
        self.setToolTip(tr(catalog.get_spec(series.key).description) + f"\n[{series.key}]")
        self.update()

    def paintEvent(self, _event: object) -> None:  # noqa: N802 - Qt API
        painter = QtGui.QPainter(self)
        try:
            self.paint(painter, QtCore.QRectF(self.rect()))
        finally:
            painter.end()

    def paint(self, painter: "QtGui.QPainter", rect: "QtCore.QRectF") -> None:
        antialias(painter)
        t = self.theme
        s = self.series
        if s is None:
            return
        breach = s.in_breach
        color = ALERT_COLOR if breach else s.color
        # left block: swatch, label, value
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(qcolor(s.color))
        painter.drawRoundedRect(QtCore.QRectF(rect.left() + 8, rect.top() + 10, 4,
                                              rect.height() - 20), 2, 2)
        text_w = 150.0
        painter.setFont(ui_font(11))
        label = QtGui.QFontMetrics(painter.font()).elidedText(
            s.label, Qt.TextElideMode.ElideRight, int(text_w))
        draw_text(painter, QtCore.QRectF(rect.left() + 18, rect.top() + 4, text_w, 18), label,
                  qcolor(t.muted), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                  shadow=False)
        painter.setFont(ui_font(15, bold=True))
        value = format_value(s.last, s.unit) if s.last is not None else "—"
        draw_text(painter, QtCore.QRectF(rect.left() + 18, rect.top() + 21, text_w, 22), value,
                  qcolor(color), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                  shadow=False)
        # right block: min/max
        stats_w = 74.0
        painter.setFont(ui_font(9))
        for i, (name, val) in enumerate(((tr("Max"), s.peak), (tr("Min"), s.minimum))):
            txt = f"{name} {format_value(val, s.unit) if val is not None else '—'}"
            draw_text(painter, QtCore.QRectF(rect.right() - stats_w - 6, rect.top() + 8 + i * 15,
                                             stats_w, 15), txt, qcolor(t.muted),
                      Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, shadow=False)
        # sparkline
        plot = QtCore.QRectF(rect.left() + 18 + text_w + 8, rect.top() + 6,
                             rect.width() - text_w - stats_w - 44, rect.height() - 12)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(qcolor(t.background))
        painter.drawRoundedRect(plot, 4, 4)
        if plot.width() < 20:
            return
        top = s.maximum if s.maximum else scale_max([s])
        points = map_points(s.points, self.start, self.end, top, plot.adjusted(2, 3, -2, -2))
        if s.threshold is not None and top > 0 and 0 <= s.threshold.value <= top:
            y = plot.bottom() - 2 - s.threshold.value / top * (plot.height() - 5)
            painter.setPen(dashed_pen(ALERT_COLOR, 1.0, 200))
            painter.drawLine(QtCore.QPointF(plot.left() + 2, y), QtCore.QPointF(plot.right() - 2, y))
        if len(points) >= 2:
            line = smooth_path(points)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QtGui.QBrush(vertical_gradient(color, plot.top(), plot.bottom(),
                                                            120, 8)))
            painter.drawPath(area_path(line, points, plot.bottom() - 2))
            pen = QtGui.QPen(qcolor(color), 1.6)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(line)
        elif not points:
            painter.setFont(ui_font(10))
            draw_text(painter, plot, tr("Waiting for data…"), qcolor(t.muted),
                      Qt.AlignmentFlag.AlignCenter, shadow=False)


class CurvesPopup(QtWidgets.QFrame):
    """The popup window (frameless, closes on outside click and Escape)."""

    dashboard_requested = Signal()
    settings_requested = Signal()

    def __init__(self, config: AppConfig, history: object,
                 now: Optional[Callable[[], float]] = None,
                 available: Optional[Callable[[], Sequence[str]]] = None,
                 parent: object = None) -> None:
        super().__init__(parent, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.setObjectName("SysTrailCurves")
        self.setFrameShape(QtWidgets.QFrame.Shape.StyledPanel)
        self._history = history
        self._now = now or time.time
        self._available = available
        self.config = config.copy()
        self.theme = resolve_theme(self.config.theme)
        self.rows: List[CurveRow] = []
        self._build()
        self.apply_config(self.config)

    def _build(self) -> None:
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)
        head = QtWidgets.QHBoxLayout()
        self.title = QtWidgets.QLabel()
        font = self.title.font()
        font.setBold(True)
        self.title.setFont(font)
        head.addWidget(self.title, 1)
        self.dashboard_button = QtWidgets.QToolButton()
        self.dashboard_button.clicked.connect(self._open_dashboard)
        head.addWidget(self.dashboard_button)
        self.settings_button = QtWidgets.QToolButton()
        self.settings_button.setText("⚙")
        self.settings_button.clicked.connect(self._open_settings)
        head.addWidget(self.settings_button)
        layout.addLayout(head)
        self.scroll = QtWidgets.QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.host = QtWidgets.QWidget()
        self.rows_layout = QtWidgets.QVBoxLayout(self.host)
        self.rows_layout.setContentsMargins(0, 0, 0, 0)
        self.rows_layout.setSpacing(2)
        self.scroll.setWidget(self.host)
        layout.addWidget(self.scroll, 1)
        self.empty = QtWidgets.QLabel()
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.empty)

    # -- configuration -------------------------------------------------------------------------
    def keys(self) -> List[str]:
        available = self._available() if self._available else None
        return curve_keys(self.config, available)

    def apply_config(self, config: AppConfig) -> None:
        self.config = config.copy()
        self.theme = resolve_theme(self.config.theme)
        apply_theme(self, self.theme)
        self.retranslate()
        self._rebuild_rows()
        self.refresh(force=True)

    def retranslate(self) -> None:
        minutes = self.config.tray.curves_window_s / 60
        span = f"{minutes:g} min" if minutes >= 1 else f"{self.config.tray.curves_window_s} s"
        self.title.setText(tr("Metric curves") + f" · {span}")
        self.dashboard_button.setText(tr("Dashboard"))
        self.settings_button.setToolTip(tr("Settings…"))
        self.empty.setText(tr("No metric selected."))

    def _rebuild_rows(self) -> None:
        for row in self.rows:
            self.rows_layout.removeWidget(row)
            row.setParent(None)
            row.deleteLater()
        self.rows = []
        for _key in self.keys():
            row = CurveRow(self.theme, self.host)
            self.rows_layout.addWidget(row)
            self.rows.append(row)
        self.rows_layout.addStretch(1)
        self.empty.setVisible(not self.rows)
        self.scroll.setVisible(bool(self.rows))
        self._resize_to_content()

    def _resize_to_content(self) -> None:
        screen = QtGui.QGuiApplication.primaryScreen()
        limit = int(screen.availableGeometry().height() * MAX_HEIGHT_RATIO) if screen else 800
        content = len(self.rows) * (ROW_H + 2) + 56
        self.resize(POPUP_W, max(120, min(limit, content)))

    # -- data ----------------------------------------------------------------------------------
    def refresh(self, samples: object = None, force: bool = False) -> None:
        """Update every row from the history (called at each poll while visible)."""
        if not force and not self.isVisible():
            return
        end = self._now()
        start = end - self.config.tray.curves_window_s
        for row, key in zip(self.rows, self.keys()):
            series = build_series(self._history, self.config, key, start)
            row.set_data(series, start, end)

    # -- showing -------------------------------------------------------------------------------
    def popup_at(self, anchor: Optional["QtCore.QRect"] = None) -> None:
        """Show next to ``anchor`` (tray icon geometry) or next to the mouse cursor."""
        self.refresh(force=True)
        cursor = QtGui.QCursor.pos()
        screen = QtGui.QGuiApplication.screenAt(cursor) or QtGui.QGuiApplication.primaryScreen()
        area = screen.availableGeometry() if screen else QtCore.QRect(0, 0, 1920, 1080)
        self.move(popup_position(anchor or QtCore.QRect(), cursor, self.size(), area))
        self.show()
        self.raise_()
        self.activateWindow()

    def toggle_at(self, anchor: Optional["QtCore.QRect"] = None) -> None:
        if self.isVisible():
            self.hide()
        else:
            self.popup_at(anchor)

    def keyPressEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        if event.key() == Qt.Key.Key_Escape:
            self.hide()
            return
        super().keyPressEvent(event)

    def _open_dashboard(self) -> None:
        self.hide()
        self.dashboard_requested.emit()

    def _open_settings(self) -> None:
        self.hide()
        self.settings_requested.emit()

    def render_image(self, width: int = POPUP_W, height: int = 0) -> "QtGui.QImage":
        """Offscreen rendering (tests, documentation screenshots)."""
        self.refresh(force=True)
        self.resize(width, height or self.height())
        self.ensurePolished()
        return self.grab().toImage()


__all__ = ["CurvesPopup", "CurveRow", "curve_keys", "popup_position", "ROW_H"]
