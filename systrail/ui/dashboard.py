"""Grafana-like dashboard window: a grid of live panels with an edit mode.

The window owns no data: at every poll :meth:`DashboardWindow.refresh` rebuilds the visible
series from the shared :class:`~systrail.core.history.History`. Layout edits (add, remove,
reorder, change type/metrics/width/title, time range) go through
:class:`~systrail.ui.dashmodel.DashboardModel` and are reported to ``on_change`` which saves the
new configuration through the ``ConfigStore`` (the change is applied live before that).
"""

from __future__ import annotations

import logging
import socket
import time
from typing import Callable, Dict, List, Optional

from systrail import APP_NAME
from systrail.config.schema import PANEL_TYPES, AppConfig, DashboardConfig, PanelConfig
from systrail.core import catalog
from systrail.i18n import N_, tr
from systrail.ui.dashmodel import (DashboardEditError, DashboardModel, available_ranges,
                                   clamp_range, effective_columns, responsive_layout)
from systrail.ui.qt import QtCore, QtGui, QtWidgets, exec_
from systrail.ui.labels import family_name
from systrail.ui.series import build_all
from systrail.ui.theme import Theme, apply_theme, checked_button_style, resolve_theme
from systrail.ui.widgets import PanelWidget, create_panel

log = logging.getLogger(__name__)
Qt = QtCore.Qt

PANEL_TYPE_NAMES: Dict[str, str] = {
    "timeseries": N_("Time series"), "gauge": N_("Gauge"), "stat": N_("Stat"),
    "bargauge": N_("Bar gauge"),
}


def range_label(seconds: int) -> str:
    """``60`` -> ``"Last 1 minute"`` style labels for the range selector."""
    if seconds < 3600:
        return tr("Last {count} min", count=seconds // 60)
    if seconds < 86400:
        return tr("Last {count} h", count=seconds // 3600)
    return tr("Last {count} d", count=seconds // 86400)


class PanelEditorDialog(QtWidgets.QDialog):
    """Edits one panel: title, visualization type, width and metrics (1 to 8)."""

    def __init__(self, panel: PanelConfig, parent: object = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("Edit panel"))
        self._id = panel.id
        form = QtWidgets.QFormLayout(self)
        self.title = QtWidgets.QLineEdit(panel.title)
        form.addRow(tr("Title"), self.title)
        self.type = QtWidgets.QComboBox()
        for name in PANEL_TYPES:
            self.type.addItem(tr(PANEL_TYPE_NAMES[name]), name)
        self.type.setCurrentIndex(max(0, self.type.findData(panel.type)))
        form.addRow(tr("Visualization"), self.type)
        self.width = QtWidgets.QSpinBox()
        self.width.setRange(1, 4)
        self.width.setValue(panel.width)
        self.width.setSuffix(" " + tr("columns"))
        form.addRow(tr("Width"), self.width)
        self.metrics = QtWidgets.QListWidget()
        self.metrics.setMinimumHeight(260)
        for family, specs in catalog.by_family().items():
            header = QtWidgets.QListWidgetItem(family_name(family))
            header.setFlags(Qt.ItemFlag.NoItemFlags)
            font = header.font()
            font.setBold(True)
            header.setFont(font)
            self.metrics.addItem(header)
            for spec in specs:
                item = QtWidgets.QListWidgetItem("   " + tr(spec.label))
                item.setData(Qt.ItemDataRole.UserRole, spec.key)
                item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Checked if spec.key in panel.metrics
                                   else Qt.CheckState.Unchecked)
                self.metrics.addItem(item)
        form.addRow(tr("Metrics"), self.metrics)
        self.error = QtWidgets.QLabel("")
        self.error.setObjectName("Muted")
        form.addRow(self.error)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Ok
                                             | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def selected_metrics(self) -> List[str]:
        keys = []
        for i in range(self.metrics.count()):
            item = self.metrics.item(i)
            key = item.data(Qt.ItemDataRole.UserRole)
            if key and item.checkState() == Qt.CheckState.Checked:
                keys.append(key)
        return keys

    def set_metrics(self, keys: List[str]) -> None:
        for i in range(self.metrics.count()):
            item = self.metrics.item(i)
            key = item.data(Qt.ItemDataRole.UserRole)
            if key:
                item.setCheckState(Qt.CheckState.Checked if key in keys
                                   else Qt.CheckState.Unchecked)

    def panel(self) -> PanelConfig:
        metrics = self.selected_metrics()
        title = self.title.text().strip()
        if not title and metrics:
            title = catalog.get_spec(metrics[0]).label
        return PanelConfig(id=self._id, title=title, type=self.type.currentData(),
                           metrics=metrics, width=self.width.value())

    def _accept(self) -> None:
        count = len(self.selected_metrics())
        if not 1 <= count <= 8:
            self.error.setText(tr("Select 1 to 8 metrics."))
            return
        self.accept()


class DashboardWindow(QtWidgets.QWidget):
    """The dashboard: toolbar (range, edit mode) and a scrollable grid of panels."""

    def __init__(self, config: AppConfig, history: object,
                 now: Optional[Callable[[], float]] = None,
                 alert_keys: Optional[Callable[[], List[str]]] = None,
                 on_change: Optional[Callable[[DashboardConfig], None]] = None,
                 parent: object = None) -> None:
        super().__init__(parent)
        self.setObjectName("SysTrailWindow")
        self.setWindowFlag(Qt.WindowType.Window, True)
        self._config = config.copy()
        self._history = history
        self._now = now or time.time
        self._alert_keys = alert_keys or (lambda: [])
        self._on_change = on_change
        self.model = DashboardModel(self._config.dashboard)
        self.panels: List[PanelWidget] = []
        self.theme: Theme = resolve_theme(self._config.theme)
        self._effective = 0                  # columns currently laid out (responsive grid)
        self.setMinimumSize(360, 320)
        self.resize(1280, 860)
        self._build()
        self.apply_config(self._config)

    # -- construction --------------------------------------------------------------------------
    def _build(self) -> None:
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        bar = QtWidgets.QToolBar()
        self.title_label = QtWidgets.QLabel()
        font = self.title_label.font()
        font.setPointSizeF(font.pointSizeF() * 1.25)
        font.setBold(True)
        self.title_label.setFont(font)
        bar.addWidget(self.title_label)
        spacer = QtWidgets.QWidget()
        spacer.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding,
                             QtWidgets.QSizePolicy.Policy.Preferred)
        bar.addWidget(spacer)
        self.add_button = QtWidgets.QPushButton()
        self.add_button.clicked.connect(self.add_panel_dialog)
        bar.addWidget(self.add_button)
        self.columns = QtWidgets.QSpinBox()
        self.columns.setRange(1, 8)
        self.columns.valueChanged.connect(self._columns_changed)
        self.columns_action = bar.addWidget(self.columns)
        self.edit_button = QtWidgets.QPushButton()
        self.edit_button.setCheckable(True)
        self.edit_button.toggled.connect(self.set_edit_mode)
        bar.addWidget(self.edit_button)
        self.range = QtWidgets.QComboBox()
        self.range.currentIndexChanged.connect(self._range_changed)
        bar.addWidget(self.range)
        layout.addWidget(bar)
        self.scroll = QtWidgets.QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.grid_host = QtWidgets.QWidget()
        self.grid = QtWidgets.QGridLayout(self.grid_host)
        self.grid.setContentsMargins(10, 10, 10, 10)
        self.grid.setSpacing(8)
        self.scroll.setWidget(self.grid_host)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.viewport().installEventFilter(self)
        layout.addWidget(self.scroll, 1)

    def retranslate(self) -> None:
        self.setWindowTitle(tr("{app} dashboard", app=APP_NAME))
        self.title_label.setText(f"  {APP_NAME} · {socket.gethostname()}")
        self.add_button.setText("＋ " + tr("Add panel"))
        self.edit_button.setText(tr("Edit dashboard"))
        self.columns.setSuffix(" " + tr("columns"))
        self._fill_ranges()

    # -- configuration -------------------------------------------------------------------------
    def apply_config(self, config: AppConfig) -> None:
        """Apply a new configuration (theme, panels, range) live."""
        self._config = config.copy()
        self.model = DashboardModel(self._config.dashboard)
        self.theme = resolve_theme(self._config.theme)
        apply_theme(self, self.theme)
        self.columns.blockSignals(True)
        self.columns.setValue(self._config.dashboard.columns)
        self.columns.blockSignals(False)
        self.retranslate()
        self.rebuild()
        self.set_edit_mode(self.edit_button.isChecked())

    def _fill_ranges(self) -> None:
        self.range.blockSignals(True)
        self.range.clear()
        ranges = available_ranges(self._config.history_size, self._config.interval_s)
        for seconds in ranges:
            self.range.addItem(range_label(seconds), seconds)
        current = clamp_range(self.model.config.range_s, self._config.history_size,
                              self._config.interval_s)
        self.range.setCurrentIndex(max(0, self.range.findData(current)))
        self.range.blockSignals(False)

    @property
    def range_s(self) -> int:
        data = self.range.currentData()
        return int(data) if data else self.model.config.range_s

    def rebuild(self) -> None:
        """Recreate the panel widgets from the model, then lay them out for the current width."""
        for panel in self.panels:
            self.grid.removeWidget(panel)
            panel.setParent(None)
            panel.deleteLater()
        self.panels = []
        for panel_cfg in self.model.config.panels:
            widget = create_panel(panel_cfg, self.theme, self.grid_host)
            widget.edit_requested.connect(self.edit_panel_dialog)
            widget.remove_requested.connect(self.remove_panel)
            widget.move_requested.connect(self.move_panel)
            self.panels.append(widget)
        self._effective = 0
        self.relayout()
        self.refresh(force=True)

    # -- responsive grid -----------------------------------------------------------------------
    def viewport_width(self) -> int:
        """Width available to the grid (the window width while it is not shown yet)."""
        if self.scroll.isVisible() and self.scroll.viewport().width() > 0:
            return self.scroll.viewport().width()
        return self.width()

    @property
    def effective_columns(self) -> int:
        """Columns currently used (dashboard.columns on wide windows, fewer when narrow)."""
        return self._effective

    def relayout(self, force: bool = False) -> bool:
        """Place the existing panel widgets for the current viewport width (no recreation).

        Returns True when the grid changed. Called on every viewport resize; cheap when the
        number of effective columns did not change.
        """
        dashboard = self.model.config
        margins = self.grid.contentsMargins()
        effective = effective_columns(dashboard.columns, self.viewport_width(),
                                      spacing=self.grid.spacing(),
                                      margins=margins.left() + margins.right())
        if effective == self._effective and not force:
            return False
        self._effective = effective
        for widget in self.panels:
            self.grid.removeWidget(widget)
        for col in range(8):
            self.grid.setColumnStretch(col, 1 if col < effective else 0)
        by_id = {w.config.id: w for w in self.panels}
        last_row = 0
        for panel_cfg, row, col, span in responsive_layout(dashboard.panels, dashboard.columns,
                                                           effective):
            widget = by_id.get(panel_cfg.id)
            if widget is not None:
                self.grid.addWidget(widget, row, col, 1, span)
                last_row = max(last_row, row)
        for row in range(self.grid.rowCount()):
            self.grid.setRowStretch(row, 0)
        self.grid.setRowStretch(last_row + 1, 1)
        return True

    def eventFilter(self, watched: object, event: object) -> bool:  # noqa: N802 - Qt API
        if watched is self.scroll.viewport() and event.type() == QtCore.QEvent.Type.Resize:
            self.relayout()
        return super().eventFilter(watched, event)

    def set_edit_mode(self, enabled: bool) -> None:
        self.edit_button.setStyleSheet(checked_button_style(self.theme) if enabled else "")
        self.add_button.setVisible(enabled)
        self.columns_action.setVisible(enabled)
        for panel in self.panels:
            panel.set_edit_mode(enabled)

    # -- data ----------------------------------------------------------------------------------
    def refresh(self, samples: object = None, force: bool = False) -> None:
        """Rebuild every panel's series from the history (called at each poll)."""
        if not force and not self.isVisible():
            return
        end = self._now()
        start = end - self.range_s
        alerts = list(self._alert_keys())
        for panel in self.panels:
            try:
                series = build_all(self._history, self._config, panel.config.metrics, start)
            except Exception:  # noqa: BLE001 - one bad panel must not blank the dashboard
                log.exception("cannot build series of panel %s", panel.config.id)
                series = []
            panel.set_data(series, start, end, alerts)

    # -- edit operations -----------------------------------------------------------------------
    def _commit(self, dashboard: DashboardConfig) -> None:
        self._config.dashboard = dashboard
        self.rebuild()
        self.set_edit_mode(self.edit_button.isChecked())
        if self._on_change is not None:
            self._on_change(dashboard)

    def add_panel(self, panel: PanelConfig) -> None:
        try:
            self._commit(self.model.add(panel))
        except DashboardEditError as exc:
            QtWidgets.QMessageBox.warning(self, tr("Edit dashboard"), str(exc))

    def remove_panel(self, panel_id: str) -> None:
        try:
            self._commit(self.model.remove(panel_id))
        except DashboardEditError as exc:
            log.warning("%s", exc)

    def move_panel(self, panel_id: str, offset: int) -> None:
        try:
            self._commit(self.model.move(panel_id, offset))
        except DashboardEditError as exc:
            log.warning("%s", exc)

    def update_panel(self, panel: PanelConfig) -> None:
        try:
            self._commit(self.model.update(panel))
        except DashboardEditError as exc:
            QtWidgets.QMessageBox.warning(self, tr("Edit dashboard"), str(exc))

    def add_panel_dialog(self) -> None:
        panel = PanelConfig(id=self.model.new_id(), title="", type="timeseries",
                            metrics=["cpu.usage"], width=2)
        dialog = PanelEditorDialog(panel, self)
        if exec_(dialog) == QtWidgets.QDialog.DialogCode.Accepted:
            self.add_panel(dialog.panel())

    def edit_panel_dialog(self, panel_id: str) -> None:
        try:
            panel = self.model.panels[self.model.index_of(panel_id)]
        except DashboardEditError:
            return
        dialog = PanelEditorDialog(panel, self)
        if exec_(dialog) == QtWidgets.QDialog.DialogCode.Accepted:
            self.update_panel(dialog.panel())

    def _range_changed(self, _index: int) -> None:
        data = self.range.currentData()
        if data is None:
            return
        self._commit_quiet(self.model.set_range(int(data)))

    def _columns_changed(self, value: int) -> None:
        self._commit(self.model.set_columns(value))

    def _commit_quiet(self, dashboard: DashboardConfig) -> None:
        """Save a change that does not need a rebuild (time range)."""
        self._config.dashboard = dashboard
        self.refresh(force=True)
        if self._on_change is not None:
            self._on_change(dashboard)

    def render_image(self) -> "QtGui.QImage":
        """Grab the window content (screenshots, tests)."""
        return self.grab().toImage()
