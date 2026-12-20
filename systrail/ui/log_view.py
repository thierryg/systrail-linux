"""Live kernel log and syslog viewer.

Records arrive from the log follower threads through the event bus and the Qt bridge, possibly
hundreds per second during a burst. :class:`LogTableModel` therefore never inserts rows one by
one: records are appended to a pending buffer and flushed every 200 ms in a single
``beginInsertRows``/``endInsertRows`` batch; the oldest rows are dropped in one batch too when
``max_rows`` is exceeded. Filtering (text or regular expression, minimum priority, source) is a
:class:`QSortFilterProxyModel` so the underlying model stays append-only.
"""

from __future__ import annotations

import logging
import re
import time
from typing import Any, Callable, List, Optional

from systrail.config.schema import AppConfig
from systrail.i18n import N_, tr
from systrail.ui.qt import QtCore, QtGui, QtWidgets
from systrail.ui.theme import apply_theme, resolve_theme

log = logging.getLogger(__name__)
Qt = QtCore.Qt

FLUSH_MS = 200
PRIORITY_NAMES = ("emerg", "alert", "crit", "err", "warning", "notice", "info", "debug")
PRIORITY_COLORS = ("#f2495c", "#f2495c", "#f2495c", "#ff7383", "#ff9830", "#5794f2", "", "#8e9297")
COLUMNS = (N_("Time"), N_("Source"), N_("Priority"), N_("Identifier"), N_("PID"), N_("Message"))


def priority_name(priority: int) -> str:
    return PRIORITY_NAMES[priority] if 0 <= priority < len(PRIORITY_NAMES) else str(priority)


def format_record(record: Any) -> str:
    """One line of text for "save to file" and copy (syslog-like)."""
    stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(record.timestamp))
    pid = f"[{record.pid}]" if getattr(record, "pid", None) else ""
    return (f"{stamp} {record.source:<6} {priority_name(record.priority):<7} "
            f"{record.identifier}{pid}: {record.message}")


class LogTableModel(QtCore.QAbstractTableModel):
    """Bounded, append-only table of log records with batched inserts."""

    def __init__(self, max_rows: int = 5000, parent: Optional["QtCore.QObject"] = None) -> None:
        super().__init__(parent)
        self.max_rows = max(1, int(max_rows))
        self._rows: List[Any] = []
        self._pending: List[Any] = []
        self.paused = False
        self.timer = QtCore.QTimer(self)
        self.timer.setInterval(FLUSH_MS)
        self.timer.timeout.connect(self.flush)
        self.timer.start()

    # -- feeding -------------------------------------------------------------------------------
    def enqueue(self, record: Any) -> None:
        """Buffer a record (cheap; the view updates at the next flush)."""
        self._pending.append(record)
        if len(self._pending) > self.max_rows:          # burst while paused: keep the newest
            del self._pending[:len(self._pending) - self.max_rows]

    def flush(self) -> int:
        """Insert the pending records in one batch; return how many rows were added."""
        if self.paused or not self._pending:
            return 0
        batch, self._pending = self._pending, []
        overflow = len(self._rows) + len(batch) - self.max_rows
        if overflow > 0:
            drop_existing = min(overflow, len(self._rows))
            if drop_existing:
                self.beginRemoveRows(QtCore.QModelIndex(), 0, drop_existing - 1)
                del self._rows[:drop_existing]
                self.endRemoveRows()
            if len(batch) > self.max_rows:
                batch = batch[-self.max_rows:]
        first = len(self._rows)
        self.beginInsertRows(QtCore.QModelIndex(), first, first + len(batch) - 1)
        self._rows.extend(batch)
        self.endInsertRows()
        return len(batch)

    def set_max_rows(self, max_rows: int) -> None:
        self.max_rows = max(1, int(max_rows))
        if len(self._rows) > self.max_rows:
            drop = len(self._rows) - self.max_rows
            self.beginRemoveRows(QtCore.QModelIndex(), 0, drop - 1)
            del self._rows[:drop]
            self.endRemoveRows()

    def clear(self) -> None:
        self.beginResetModel()
        self._rows = []
        self._pending = []
        self.endResetModel()

    def records(self) -> List[Any]:
        return list(self._rows)

    def record(self, row: int) -> Any:
        return self._rows[row]

    @property
    def pending(self) -> int:
        return len(self._pending)

    # -- Qt model API --------------------------------------------------------------------------
    def rowCount(self, parent: Any = QtCore.QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent: Any = QtCore.QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(COLUMNS)

    def headerData(self, section: int, orientation: Any,  # noqa: N802
                   role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole \
                and 0 <= section < len(COLUMNS):
            return tr(COLUMNS[section])
        return None

    def data(self, index: Any, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid() or not 0 <= index.row() < len(self._rows):
            return None
        record = self._rows[index.row()]
        column = index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            if column == 0:
                return time.strftime("%H:%M:%S", time.localtime(record.timestamp))
            if column == 1:
                return tr("kernel") if record.source == "kernel" else tr("syslog")
            if column == 2:
                return priority_name(record.priority)
            if column == 3:
                return record.identifier
            if column == 4:
                return "" if getattr(record, "pid", None) is None else str(record.pid)
            if column == 5:
                return record.message
        elif role == Qt.ItemDataRole.ForegroundRole and column in (2, 5):
            color = PRIORITY_COLORS[record.priority] if 0 <= record.priority < 8 else ""
            if color:
                return QtGui.QBrush(QtGui.QColor(color))
        elif role == Qt.ItemDataRole.ToolTipRole and column == 0:
            return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(record.timestamp))
        elif role == Qt.ItemDataRole.ToolTipRole and column == 5:
            return record.message
        return None


class LogFilterProxy(QtCore.QSortFilterProxyModel):
    """Text/regex, minimum priority and source filters."""

    def __init__(self, parent: Optional["QtCore.QObject"] = None) -> None:
        super().__init__(parent)
        self.text = ""
        self.use_regex = False
        self.min_priority = 7
        self.source = ""                      # "" = all, "kernel", "syslog"
        self._pattern: Optional["re.Pattern[str]"] = None
        self.error = ""

    def set_filters(self, text: str = "", use_regex: bool = False, min_priority: int = 7,
                    source: str = "") -> None:
        # Qt >= 6.10 replaces invalidateFilter() by begin/endFilterChange().
        modern = hasattr(self, "beginFilterChange")
        if modern:
            self.beginFilterChange()
        self.text, self.use_regex = text, use_regex
        self.min_priority, self.source = int(min_priority), source
        self.error = ""
        self._pattern = None
        if text:
            try:
                self._pattern = re.compile(text if use_regex else re.escape(text), re.IGNORECASE)
            except re.error as exc:
                self.error = str(exc)
                self._pattern = re.compile(re.escape(text), re.IGNORECASE)
        if modern:
            self.endFilterChange()
        else:
            self.invalidateFilter()

    def filterAcceptsRow(self, row: int, parent: Any) -> bool:  # noqa: N802 - Qt API
        model = self.sourceModel()
        try:
            record = model.record(row)
        except (AttributeError, IndexError):
            return True
        if record.priority > self.min_priority:
            return False
        if self.source and record.source != self.source:
            return False
        if self._pattern is not None:
            haystack = f"{record.identifier} {record.message}"
            return bool(self._pattern.search(haystack))
        return True


class LogWindow(QtWidgets.QWidget):
    """The log viewer window (filters, pause, auto-scroll, clear, save, problems banner)."""

    def __init__(self, config: AppConfig, on_first_show: Optional[Callable[[], None]] = None,
                 parent: object = None) -> None:
        super().__init__(parent)
        self.setObjectName("SysTrailWindow")
        self.setWindowFlag(Qt.WindowType.Window, True)
        self.resize(1100, 640)
        self._on_first_show = on_first_show
        self._shown_once = False
        self.model = LogTableModel(config.logs.max_lines, self)
        self.proxy = LogFilterProxy(self)
        self.proxy.setSourceModel(self.model)
        self._problems: List[str] = []
        self._build()
        self.apply_config(config)
        self.model.rowsInserted.connect(self._scroll)

    def _build(self) -> None:
        layout = QtWidgets.QVBoxLayout(self)
        self.banner = QtWidgets.QLabel()
        self.banner.setObjectName("Banner")
        self.banner.setWordWrap(True)
        self.banner.hide()
        layout.addWidget(self.banner)
        bar = QtWidgets.QHBoxLayout()
        self.search = QtWidgets.QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filters_changed)
        bar.addWidget(self.search, 1)
        self.regex = QtWidgets.QCheckBox()
        self.regex.toggled.connect(self._filters_changed)
        bar.addWidget(self.regex)
        self.priority = QtWidgets.QComboBox()
        for level, name in enumerate(PRIORITY_NAMES):
            self.priority.addItem(f"≤ {name}", level)
        self.priority.currentIndexChanged.connect(self._filters_changed)
        bar.addWidget(self.priority)
        self.source = QtWidgets.QComboBox()
        self.source.currentIndexChanged.connect(self._filters_changed)
        bar.addWidget(self.source)
        self.pause = QtWidgets.QPushButton()
        self.pause.setCheckable(True)
        self.pause.toggled.connect(self._pause_toggled)
        bar.addWidget(self.pause)
        self.autoscroll = QtWidgets.QCheckBox()
        self.autoscroll.setChecked(True)
        bar.addWidget(self.autoscroll)
        self.clear_button = QtWidgets.QPushButton()
        self.clear_button.clicked.connect(self.model.clear)
        bar.addWidget(self.clear_button)
        self.save_button = QtWidgets.QPushButton()
        self.save_button.clicked.connect(self.save_dialog)
        bar.addWidget(self.save_button)
        layout.addLayout(bar)
        self.table = QtWidgets.QTableView()
        self.table.setModel(self.proxy)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setWordWrap(False)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(20)
        header = self.table.horizontalHeader()
        header.setStretchLastSection(True)
        for column, width in enumerate((70, 60, 70, 140, 60)):
            self.table.setColumnWidth(column, width)
        layout.addWidget(self.table, 1)
        self.status = QtWidgets.QLabel()
        self.status.setObjectName("Muted")
        layout.addWidget(self.status)
        self.model.rowsInserted.connect(self._update_status)
        self.model.rowsRemoved.connect(self._update_status)
        self.model.modelReset.connect(self._update_status)

    def retranslate(self) -> None:
        self.setWindowTitle(tr("Kernel and system logs"))
        self.search.setPlaceholderText(tr("Filter messages…"))
        self.regex.setText(tr("Regex"))
        current = self.source.currentData()
        self.source.blockSignals(True)
        self.source.clear()
        for text, data in ((tr("All sources"), ""), (tr("kernel"), "kernel"),
                           (tr("syslog"), "syslog")):
            self.source.addItem(text, data)
        self.source.setCurrentIndex(max(0, self.source.findData(current or "")))
        self.source.blockSignals(False)
        self.pause.setText(tr("Resume") if self.pause.isChecked() else tr("Pause"))
        self.autoscroll.setText(tr("Auto-scroll"))
        self.clear_button.setText(tr("Clear"))
        self.save_button.setText(tr("Save…"))
        self._update_status()

    def apply_config(self, config: AppConfig) -> None:
        apply_theme(self, resolve_theme(config.theme))
        self.model.set_max_rows(config.logs.max_lines)
        self.priority.blockSignals(True)
        self.priority.setCurrentIndex(config.logs.min_priority)
        self.priority.blockSignals(False)
        self.retranslate()
        self._filters_changed()

    # -- feeding -------------------------------------------------------------------------------
    def add_record(self, record: Any) -> None:
        self.model.enqueue(record)

    def add_problem(self, source: str, message: str) -> None:
        """Show a problem (missing permission, unavailable journal...) in the banner."""
        text = f"{source}: {message}"
        if text in self._problems:
            return
        self._problems.append(text)
        hint = ""
        lowered = message.lower()
        if "permission" in lowered or "denied" in lowered:
            hint = "\n" + tr("Hint: add your user to the 'adm' or 'systemd-journal' group "
                             "(then log out and back in) to read the system logs.")
        self.banner.setText("\n".join(self._problems[-4:]) + hint)
        self.banner.show()

    # -- slots ---------------------------------------------------------------------------------
    def showEvent(self, event: Any) -> None:  # noqa: N802 - Qt API
        super().showEvent(event)
        if not self._shown_once:
            self._shown_once = True
            if self._on_first_show is not None:
                self._on_first_show()

    def _filters_changed(self, *_args: Any) -> None:
        self.proxy.set_filters(self.search.text(), self.regex.isChecked(),
                               self.priority.currentData() if self.priority.count() else 7,
                               self.source.currentData() or "")
        self.search.setToolTip(tr("Invalid regular expression: {error}", error=self.proxy.error)
                               if self.proxy.error else "")
        self._update_status()

    def _pause_toggled(self, paused: bool) -> None:
        self.model.paused = paused
        self.pause.setText(tr("Resume") if paused else tr("Pause"))
        if not paused:
            self.model.flush()

    def _scroll(self, *_args: Any) -> None:
        if self.autoscroll.isChecked():
            self.table.scrollToBottom()

    def _update_status(self, *_args: Any) -> None:
        self.status.setText(tr("{shown} of {total} lines", shown=self.proxy.rowCount(),
                               total=self.model.rowCount()))

    def visible_text(self) -> str:
        rows = []
        for row in range(self.proxy.rowCount()):
            source_row = self.proxy.mapToSource(self.proxy.index(row, 0)).row()
            rows.append(format_record(self.model.record(source_row)))
        return "\n".join(rows) + ("\n" if rows else "")

    def save_to(self, path: str) -> None:
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(self.visible_text())

    def save_dialog(self) -> None:
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, tr("Save logs"), "systrail-logs.txt", tr("Text files (*.txt *.log)"))
        if not path:
            return
        try:
            self.save_to(path)
        except OSError as exc:
            QtWidgets.QMessageBox.critical(self, tr("Save logs"),
                                           tr("Cannot write {path}: {error}", path=path,
                                              error=exc.strerror or str(exc)))
