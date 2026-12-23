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
from systrail.collectors.base import SysFS
from systrail.config.schema import (PANEL_TYPES, AppConfig, DashboardConfig, DashboardTab,
                                    PanelConfig)
from systrail.core import catalog
from systrail.i18n import N_, tr
from systrail.logs.files import LOG_DIR
from systrail.ui import tools
from systrail.ui.dashmodel import (DashboardEditError, DashboardModel, available_ranges,
                                   clamp_range, effective_columns, responsive_layout)
from systrail.ui.qt import QtCore, QtGui, QtWidgets, exec_
from systrail.ui.qt_i18n import translate_buttons
from systrail.ui.labels import family_name
from systrail.ui.logfiles_view import LogFilesView
from systrail.ui.series import build_all
from systrail.ui.theme import Theme, apply_theme, checked_button_style, resolve_theme
from systrail.ui.widgets import PanelWidget, create_panel

log = logging.getLogger(__name__)
Qt = QtCore.Qt

PANEL_TYPE_NAMES: Dict[str, str] = {
    "timeseries": N_("Time series"), "gauge": N_("Gauge"), "stat": N_("Stat"),
    "bargauge": N_("Bar gauge"),
}


#: Tab bar id of the fixed "System logs" tab (not a dashboard tab: never saved nor edited).
LOGS_TAB = tools.LOGS


def range_label(seconds: int) -> str:
    """``60`` -> ``"Last 1 minute"`` style labels for the range selector."""
    if seconds < 3600:
        return tr("Last {count} min", count=seconds // 60)
    if seconds < 86400:
        return tr("Last {count} h", count=seconds // 3600)
    return tr("Last {count} d", count=seconds // 86400)


class PanelEditorDialog(QtWidgets.QDialog):
    """Edits one panel: title, visualization type, width and metrics (1 to 8)."""

    def __init__(self, panel: PanelConfig, parent: object = None,
                 tabs: Optional[List[DashboardTab]] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("Edit panel"))
        self._id = panel.id
        form = QtWidgets.QFormLayout(self)
        self.title = QtWidgets.QLineEdit(panel.title)
        form.addRow(tr("Title"), self.title)
        self.tab = QtWidgets.QComboBox()
        for tab in tabs or []:
            self.tab.addItem(tr(tab.title), tab.id)
        self.tab.setCurrentIndex(max(0, self.tab.findData(panel.tab)))
        if tabs:
            form.addRow(tr("Tab"), self.tab)
        else:
            self.tab.hide()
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
        translate_buttons(buttons)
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
                           metrics=metrics, width=self.width.value(),
                           tab=self.tab.currentData() or "")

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
                 parent: object = None, log_fs: Optional[SysFS] = None,
                 on_about: Optional[Callable[[], None]] = None) -> None:
        super().__init__(parent)
        self.setObjectName("SysTrailWindow")
        self.setWindowFlag(Qt.WindowType.Window, True)
        self._config = config.copy()
        self._history = history
        self._now = now or time.time
        self._alert_keys = alert_keys or (lambda: [])
        self._on_change = on_change
        self._on_about = on_about
        self.model = DashboardModel(self._config.dashboard)
        self.panels: List[PanelWidget] = []
        self._log_fs = log_fs
        self.logs_view: Optional[LogFilesView] = None      # created when first shown
        self.theme: Theme = resolve_theme(self._config.theme)
        self._effective = 0                  # columns currently laid out (responsive grid)
        self._built = False                  # apply_config() ran at least once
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
        # The action keeps the button hidden when the toolbar is shown or laid out again.
        self.add_action = bar.addWidget(self.add_button)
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
        self.about_button = QtWidgets.QToolButton()
        self.about_button.setText("ⓘ")
        self.about_button.clicked.connect(lambda _checked=False: self._on_about())
        bar.addWidget(self.about_button).setVisible(self._on_about is not None)
        layout.addWidget(bar)
        tabs_row = QtWidgets.QHBoxLayout()
        tabs_row.setContentsMargins(8, 4, 8, 0)
        tabs_row.setSpacing(4)
        self.tab_bar = QtWidgets.QTabBar()
        self.tab_bar.setObjectName("DashboardTabs")
        self.tab_bar.setExpanding(False)
        self.tab_bar.setDocumentMode(True)
        self.tab_bar.setUsesScrollButtons(True)
        self.tab_bar.setElideMode(Qt.TextElideMode.ElideRight)
        self.tab_bar.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tab_bar.currentChanged.connect(self._tab_changed)
        self.tab_bar.tabMoved.connect(self._tab_moved)
        self.tab_bar.tabCloseRequested.connect(self._tab_close_requested)
        self.tab_bar.tabBarDoubleClicked.connect(self._tab_double_clicked)
        self.tab_bar.customContextMenuRequested.connect(self._tab_context_menu)
        tabs_row.addWidget(self.tab_bar, 1)
        self.add_tab_button = QtWidgets.QToolButton()
        self.add_tab_button.setText("＋")
        self.add_tab_button.clicked.connect(self.add_tab_dialog)
        tabs_row.addWidget(self.add_tab_button)
        layout.addLayout(tabs_row)
        self.tools_bar = QtWidgets.QToolBar()              # overflow menu on narrow windows
        layout.addWidget(self.tools_bar)
        # QShortcut lives in QtWidgets with Qt 5 and in QtGui with Qt 6.
        shortcut_class = getattr(QtWidgets, "QShortcut", None) or QtGui.QShortcut
        for seq, step in (("Ctrl+PgDown", 1), ("Ctrl+PgUp", -1), ("Ctrl+Tab", 1),
                          ("Ctrl+Shift+Tab", -1)):
            shortcut_class(QtGui.QKeySequence(seq), self).activated.connect(
                lambda step=step: self.cycle_tab(step))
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
        self._layout = layout

    def retranslate(self) -> None:
        self.setWindowTitle(tr("{app} dashboard", app=APP_NAME))
        self.title_label.setText(f"  {APP_NAME} · {socket.gethostname()}")
        self.add_button.setText("＋ " + tr("Add panel"))
        self.edit_button.setText(tr("Edit dashboard"))
        self.add_tab_button.setToolTip(tr("Add tab"))
        self.about_button.setToolTip(tr("About {app}", app=APP_NAME))
        self._fill_tabs()
        self.columns.setSuffix(" " + tr("columns"))
        self._fill_ranges()

    # -- configuration -------------------------------------------------------------------------
    def apply_config(self, config: AppConfig) -> None:
        """Apply a new configuration (theme, panels, tabs, range) live."""
        if self._same_layout(config):
            # Our own save echoed back (tab switch, range change): nothing to rebuild.
            self._config = config.copy()
            self.model = DashboardModel(self._config.dashboard)
            return
        self._config = config.copy()
        self._built = True
        self.model = DashboardModel(self._config.dashboard)
        self.theme = resolve_theme(self._config.theme)
        apply_theme(self, self.theme)
        self.columns.blockSignals(True)
        self.columns.setValue(self._config.dashboard.columns)
        self.columns.blockSignals(False)
        self.retranslate()
        if self.logs_view is not None:
            self.logs_view.apply_config(self._config)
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

    # -- tabs ----------------------------------------------------------------------------------
    @property
    def current_tab(self) -> str:
        """Id of the tab shown (always a valid tab id)."""
        dashboard = self.model.config
        ids = [t.id for t in dashboard.tabs]
        return dashboard.current_tab if dashboard.current_tab in ids else ids[0]

    def _fill_tabs(self) -> None:
        bar = self.tab_bar
        bar.blockSignals(True)
        while bar.count():
            bar.removeTab(0)
        current = self.current_tab
        for tab in self.model.tabs:
            index = bar.addTab(tr(tab.title))
            bar.setTabData(index, tab.id)
            count = len(self.model.panels_of(tab.id))
            bar.setTabToolTip(index, tr("{count} panels", count=count))
        if not self.edit_button.isChecked():
            self._add_logs_tab()
        ids = [t.id for t in self.model.tabs]
        bar.setCurrentIndex(bar.count() - 1 if self.logs_shown
                            else ids.index(current) if current in ids else 0)
        bar.blockSignals(False)

    # -- system logs tab -----------------------------------------------------------------------
    @property
    def logs_shown(self) -> bool:
        """True while the fixed "System logs" tab is the one displayed."""
        return self.logs_view is not None and not self.logs_view.isHidden()

    def _add_logs_tab(self) -> None:
        index = self.tab_bar.addTab(tr("System logs"))
        self.tab_bar.setTabData(index, LOGS_TAB)
        self.tab_bar.setTabToolTip(index, LOG_DIR)

    def _sync_logs_tab(self, editing: bool) -> None:
        """The logs tab is last and fixed: it leaves the bar while the layout is edited."""
        last = self.tab_bar.count() - 1
        present = self.tab_bar.tabData(last) == LOGS_TAB
        self.tab_bar.blockSignals(True)
        if editing and present:
            self.tab_bar.removeTab(last)
        elif not editing and not present:
            self._add_logs_tab()
        self.tab_bar.blockSignals(False)

    def show_logs(self, shown: bool = True) -> None:
        """Switch between the panels and the live files of ``/var/log``."""
        if shown == self.logs_shown:
            return
        if shown and self.logs_view is None:
            self.logs_view = LogFilesView(self._config, fs=self._log_fs, parent=self)
            self._layout.addWidget(self.logs_view, 1)
        self.scroll.setVisible(not shown)
        self.logs_view.setVisible(shown)
        self.edit_button.setEnabled(not shown)
        self.range.setEnabled(not shown)
        self._fill_tools()

    # -- external tools ------------------------------------------------------------------------
    def _fill_tools(self) -> None:
        """Show the external programs of the current tab (the bar is hidden without any)."""
        for action in self.tools_bar.actions():
            self.tools_bar.removeAction(action)
            action.deleteLater()
        shown = tools.tools_for(LOGS_TAB if self.logs_shown else self.current_tab)
        for tool in shown:
            action = self.tools_bar.addAction(tool.name)
            action.setToolTip(tr(tool.description))
            action.triggered.connect(lambda _checked=False, tool=tool: self.launch_tool(tool))
        self.tools_bar.setVisible(bool(shown))

    def launch_tool(self, tool: "tools.Tool") -> None:
        """Start an external program; explain what is missing when it cannot start."""
        try:
            tools.start_detached(tools.command_for(tool))
        except FileNotFoundError:
            QtWidgets.QMessageBox.information(
                self, tool.name,
                tr("{program} is not installed. Install the '{package}' package of your "
                   "distribution.", program=tool.name, package=tool.program))
        except tools.NoTerminalError:
            QtWidgets.QMessageBox.information(self, tool.name,
                                              tr("No terminal emulator was found."))
        except OSError as exc:
            QtWidgets.QMessageBox.warning(self, tool.name, str(exc))

    def _same_layout(self, config: AppConfig) -> bool:
        """True when ``config`` only differs from the shown one by the current tab/range."""
        if not self._built:
            return False
        old, new = self._config.copy(), config.copy()
        for c in (old, new):
            c.dashboard.current_tab = ""
            c.dashboard.range_s = 0
        return old == new and self.model.config.range_s == config.dashboard.range_s

    def show_tab(self, tab_id: str) -> None:
        """Display tab ``tab_id`` and remember it (saved quietly)."""
        try:
            dashboard = self.model.set_current_tab(tab_id)
        except DashboardEditError as exc:
            log.warning("%s", exc)
            return
        self.show_logs(False)
        self._config.dashboard = dashboard
        ids = [t.id for t in dashboard.tabs]
        if self.tab_bar.currentIndex() != ids.index(tab_id):
            self.tab_bar.blockSignals(True)
            self.tab_bar.setCurrentIndex(ids.index(tab_id))
            self.tab_bar.blockSignals(False)
        self.rebuild()
        self.set_edit_mode(self.edit_button.isChecked())
        if self._on_change is not None:
            self._on_change(dashboard)

    def cycle_tab(self, step: int) -> None:
        count = self.tab_bar.count()
        if count > 1:
            self.tab_bar.setCurrentIndex((self.tab_bar.currentIndex() + step) % count)

    def _tab_changed(self, index: int) -> None:
        tab_id = self.tab_bar.tabData(index)
        if tab_id == LOGS_TAB:
            self.show_logs()
        elif tab_id and tab_id != self.current_tab:
            self.show_tab(tab_id)
        elif tab_id:                         # back from the logs to the same panels
            self.show_logs(False)
            self.refresh(force=True)

    def _tab_moved(self, source: int, target: int) -> None:
        tab_id = self.tab_bar.tabData(target)
        try:
            dashboard = self.model.move_tab(tab_id, target - source)
        except DashboardEditError as exc:
            log.warning("%s", exc)
            return
        self._config.dashboard = dashboard
        if self._on_change is not None:
            self._on_change(dashboard)

    def add_tab(self, title: str) -> None:
        try:
            self._commit(self.model.add_tab(title))
        except DashboardEditError as exc:
            QtWidgets.QMessageBox.warning(self, tr("Edit dashboard"), str(exc))

    def rename_tab(self, tab_id: str, title: str) -> None:
        try:
            self._commit(self.model.rename_tab(tab_id, title))
        except DashboardEditError as exc:
            QtWidgets.QMessageBox.warning(self, tr("Edit dashboard"), str(exc))

    def remove_tab(self, tab_id: str) -> None:
        try:
            self._commit(self.model.remove_tab(tab_id))
        except DashboardEditError as exc:
            QtWidgets.QMessageBox.warning(self, tr("Edit dashboard"), str(exc))

    def add_tab_dialog(self) -> None:
        title, ok = QtWidgets.QInputDialog.getText(self, tr("Add tab"), tr("Tab name:"))
        if ok and title.strip():
            self.add_tab(title)

    def rename_tab_dialog(self, tab_id: str) -> None:
        tabs = {t.id: t for t in self.model.tabs}
        if tab_id not in tabs:
            return
        title, ok = QtWidgets.QInputDialog.getText(self, tr("Rename tab"), tr("Tab name:"),
                                                   text=tr(tabs[tab_id].title))
        if ok and title.strip():
            self.rename_tab(tab_id, title)

    def confirm_remove_tab(self, tab_id: str) -> None:
        tabs = {t.id: t for t in self.model.tabs}
        if tab_id not in tabs:
            return
        count = len(self.model.panels_of(tab_id))
        answer = QtWidgets.QMessageBox.question(
            self, tr("Remove tab"),
            tr("Remove the tab \"{title}\" and its {count} panels?",
               title=tr(tabs[tab_id].title), count=count))
        if answer == QtWidgets.QMessageBox.StandardButton.Yes:
            self.remove_tab(tab_id)

    def _tab_close_requested(self, index: int) -> None:
        self.confirm_remove_tab(self.tab_bar.tabData(index))

    def _tab_double_clicked(self, index: int) -> None:
        if index >= 0 and self.edit_button.isChecked():
            self.rename_tab_dialog(self.tab_bar.tabData(index))

    def _tab_context_menu(self, pos: "QtCore.QPoint") -> None:
        index = self.tab_bar.tabAt(pos)
        if index < 0:
            return
        tab_id = self.tab_bar.tabData(index)
        if tab_id == LOGS_TAB:
            return
        menu = QtWidgets.QMenu(self)
        menu.addAction(tr("Rename tab"), lambda: self.rename_tab_dialog(tab_id))
        left = menu.addAction(tr("Move left"), lambda: self._move_tab_by(tab_id, -1))
        right = menu.addAction(tr("Move right"), lambda: self._move_tab_by(tab_id, 1))
        left.setEnabled(index > 0)
        right.setEnabled(index < len(self.model.tabs) - 1)
        menu.addSeparator()
        remove = menu.addAction(tr("Remove tab"), lambda: self.confirm_remove_tab(tab_id))
        remove.setEnabled(len(self.model.tabs) > 1)
        menu.addAction(tr("Add tab"), self.add_tab_dialog)
        menu.popup(self.tab_bar.mapToGlobal(pos))

    def _move_tab_by(self, tab_id: str, offset: int) -> None:
        try:
            self._commit(self.model.move_tab(tab_id, offset))
        except DashboardEditError as exc:
            log.warning("%s", exc)

    def rebuild(self) -> None:
        """Recreate the panel widgets of the current tab, then lay them out for the width."""
        for panel in self.panels:
            self.grid.removeWidget(panel)
            panel.setParent(None)
            panel.deleteLater()
        self.panels = []
        for panel_cfg in self.model.panels_of(self.current_tab):
            widget = create_panel(panel_cfg, self.theme, self.grid_host)
            widget.edit_requested.connect(self.edit_panel_dialog)
            widget.remove_requested.connect(self.remove_panel)
            widget.move_requested.connect(self.move_panel)
            self.panels.append(widget)
        self._fill_tools()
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
        for panel_cfg, row, col, span in responsive_layout(self.model.panels_of(self.current_tab),
                                                           dashboard.columns, effective):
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
        self.add_action.setVisible(enabled)
        self.add_button.setVisible(enabled)
        self.add_tab_button.setVisible(enabled)
        self._sync_logs_tab(enabled)
        self.tab_bar.setMovable(enabled)
        self.tab_bar.setTabsClosable(enabled and self.tab_bar.count() > 1)
        self.columns_action.setVisible(enabled)
        for panel in self.panels:
            panel.set_edit_mode(enabled)

    # -- data ----------------------------------------------------------------------------------
    def refresh(self, samples: object = None, force: bool = False) -> None:
        """Rebuild every panel's series from the history (called at each poll)."""
        if not force and (not self.isVisible() or self.logs_shown):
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
        self.show_logs(False)
        self._config.dashboard = dashboard
        self._fill_tabs()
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
                            metrics=["cpu.usage"], width=2, tab=self.current_tab)
        dialog = PanelEditorDialog(panel, self, tabs=self.model.tabs)
        if exec_(dialog) == QtWidgets.QDialog.DialogCode.Accepted:
            self.add_panel(dialog.panel())

    def edit_panel_dialog(self, panel_id: str) -> None:
        try:
            panel = self.model.panels[self.model.index_of(panel_id)]
        except DashboardEditError:
            return
        panel.tab = self.model.config.tab_of(panel)
        dialog = PanelEditorDialog(panel, self, tabs=self.model.tabs)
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
