"""Base class of the dashboard panels (Template Method pattern).

:class:`PanelWidget` paints what every Grafana panel has (rounded frame, header with the title,
alert marker, "no data" placeholder) and delegates the content to :meth:`paint_content`,
implemented by each panel type. In edit mode it shows small header buttons (edit, move,
remove) and emits signals handled by the dashboard window.
"""

from __future__ import annotations

from typing import List, Optional

from systrail.config.schema import PanelConfig
from systrail.i18n import tr
from systrail.ui.qt import QtCore, QtGui, QtWidgets, Signal
from systrail.ui.render import antialias, draw_text, qcolor
from systrail.ui.series import Series
from systrail.ui.theme import Theme

Qt = QtCore.Qt

HEADER_H = 30
PANEL_H = 230


def ui_font(pixels: int, bold: bool = False) -> "QtGui.QFont":
    font = QtGui.QFont()
    font.setPixelSize(max(6, int(pixels)))
    font.setBold(bold)
    return font


class PanelWidget(QtWidgets.QWidget):
    """One dashboard panel: frame, header and a type-specific content area."""

    edit_requested = Signal(str)
    remove_requested = Signal(str)
    move_requested = Signal(str, int)

    def __init__(self, config: PanelConfig, theme: Theme, parent: object = None) -> None:
        super().__init__(parent)
        self.config = config
        self.theme = theme
        self.series: List[Series] = []
        self.start = 0.0
        self.end = 1.0
        self.alert_keys: List[str] = []
        self._edit_mode = False
        self.setMinimumHeight(self.preferred_height())
        self.setMinimumWidth(160)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding,
                           QtWidgets.QSizePolicy.Policy.Fixed)
        self._buttons = self._build_buttons()
        self.set_edit_mode(False)

    # -- edit mode -----------------------------------------------------------------------------
    def _build_buttons(self) -> List["QtWidgets.QToolButton"]:
        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(6, 4, 6, 4)
        layout.setSpacing(2)
        layout.addStretch(1)
        buttons = []
        for text, tip, slot in (("◀", tr("Move left"), lambda: self._emit_move(-1)),
                                ("▶", tr("Move right"), lambda: self._emit_move(1)),
                                ("✎", tr("Edit panel"), self._emit_edit),
                                ("✕", tr("Remove panel"), self._emit_remove)):
            button = QtWidgets.QToolButton(self)
            button.setText(text)
            button.setToolTip(tip)
            button.setAutoRaise(True)
            button.setFixedSize(22, 22)
            button.clicked.connect(slot)
            layout.addWidget(button, 0, Qt.AlignmentFlag.AlignTop)
            buttons.append(button)
        return buttons

    def _emit_move(self, offset: int) -> None:
        self.move_requested.emit(self.config.id, offset)

    def _emit_edit(self) -> None:
        self.edit_requested.emit(self.config.id)

    def _emit_remove(self) -> None:
        self.remove_requested.emit(self.config.id)

    @property
    def edit_mode(self) -> bool:
        return self._edit_mode

    def set_edit_mode(self, enabled: bool) -> None:
        self._edit_mode = bool(enabled)
        for button in self._buttons:
            button.setVisible(self._edit_mode)
        self.update()

    # -- data ----------------------------------------------------------------------------------
    def preferred_height(self) -> int:
        return PANEL_H

    def set_theme(self, theme: Theme) -> None:
        self.theme = theme
        self.update()

    def set_data(self, series: List[Series], start: float, end: float,
                 alert_keys: Optional[List[str]] = None) -> None:
        """Replace the plotted data and repaint."""
        self.series = list(series)
        self.start = float(start)
        self.end = float(max(end, start + 1e-6))
        self.alert_keys = list(alert_keys or [])
        self.update()

    @property
    def has_data(self) -> bool:
        return any(s.points for s in self.series)

    @property
    def in_alert(self) -> bool:
        return any(key in self.alert_keys for key in self.config.metrics)

    # -- painting (Template Method) ------------------------------------------------------------
    def paintEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        painter = QtGui.QPainter(self)
        try:
            self.paint(painter, QtCore.QRectF(self.rect()))
        finally:
            painter.end()

    def paint(self, painter: "QtGui.QPainter", rect: "QtCore.QRectF") -> None:
        """Paint the whole panel into ``rect`` (also used to render offscreen)."""
        antialias(painter)
        t = self.theme
        frame = rect.adjusted(0.5, 0.5, -0.5, -0.5)
        painter.setPen(QtGui.QPen(qcolor(t.critical if self.in_alert else t.border),
                                  1.5 if self.in_alert else 1.0))
        painter.setBrush(qcolor(t.panel))
        painter.drawRoundedRect(frame, 4, 4)
        self.paint_header(painter, QtCore.QRectF(rect.left() + 10, rect.top(),
                                                 rect.width() - 20, HEADER_H))
        content = QtCore.QRectF(rect.left() + 10, rect.top() + HEADER_H, rect.width() - 20,
                                rect.height() - HEADER_H - 8)
        if not self.has_data:
            self.paint_no_data(painter, content)
        else:
            self.paint_content(painter, content)

    def paint_header(self, painter: "QtGui.QPainter", rect: "QtCore.QRectF") -> None:
        t = self.theme
        painter.setFont(ui_font(13, bold=True))
        title = self.config.title
        right = rect.adjusted(0, 0, -100 if self._edit_mode else 0, 0)
        elided = QtGui.QFontMetrics(painter.font()).elidedText(
            tr(title), Qt.TextElideMode.ElideRight, int(right.width() - 16))
        draw_text(painter, right, elided, qcolor(t.text),
                  Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, shadow=False)
        if self.in_alert:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(qcolor(t.critical))
            width = QtGui.QFontMetricsF(painter.font()).horizontalAdvance(elided)
            painter.drawEllipse(QtCore.QPointF(rect.left() + width + 10, rect.center().y()), 4, 4)

    def paint_no_data(self, painter: "QtGui.QPainter", rect: "QtCore.QRectF") -> None:
        painter.setFont(ui_font(13))
        draw_text(painter, rect, tr("No data"), qcolor(self.theme.muted),
                  Qt.AlignmentFlag.AlignCenter, shadow=False)

    def paint_content(self, painter: "QtGui.QPainter", rect: "QtCore.QRectF") -> None:
        """Draw the panel body (overridden by each panel type)."""
        raise NotImplementedError

    def render_image(self, width: int = 480, height: int = 0) -> "QtGui.QImage":
        """Render the panel into an image without showing it (tests, screenshots)."""
        from systrail.ui.render import new_image
        height = height or self.preferred_height()
        image = new_image(width, height)
        painter = QtGui.QPainter(image)
        try:
            self.paint(painter, QtCore.QRectF(0, 0, width, height))
        finally:
            painter.end()
        return image
