"""Dashboard "System logs" tab: the files of ``/var/log``, followed live.

The list on the left shows the log files found on this machine; the selected one is followed by
a :class:`~systrail.logs.follower.LogFollower` (one thread) only while the tab is visible.
Table, filters, pause and save come from :class:`~systrail.ui.log_view.LogWindow`.
"""

from __future__ import annotations

from typing import Any, List, Optional

from systrail.collectors.base import SysFS
from systrail.config.schema import AppConfig
from systrail.i18n import tr
from systrail.logs.files import LOG_DIR, LogFile, RawFileSource, discover_log_files
from systrail.logs.follower import LogFollower
from systrail.ui.log_view import LogWindow
from systrail.ui.qt import QtCore, QtGui, QtWidgets, Signal

Qt = QtCore.Qt

MIN_BACKLOG = 1000                  # lines loaded when a file is opened
RESCAN_MS = 10000                   # new files (first message, package installed...)
MESSAGE_COLUMN = 5


class LogFileViewer(LogWindow):
    """The log table embedded in the tab: raw lines, no time/source/identifier columns."""

    def __init__(self, config: AppConfig, parent: object = None) -> None:
        super().__init__(config, parent=parent)
        self.setWindowFlag(Qt.WindowType.Window, False)
        self.source.hide()
        for column in range(MESSAGE_COLUMN):
            self.table.setColumnHidden(column, True)
        self.table.horizontalHeader().hide()
        self.table.setFont(QtGui.QFontDatabase.systemFont(
            QtGui.QFontDatabase.SystemFont.FixedFont))

    def reset(self) -> None:
        """Forget the previous file (rows, pause, problems)."""
        self.pause.setChecked(False)
        self.model.clear()
        self._problems.clear()
        self.banner.hide()

    def visible_text(self) -> str:
        """The visible lines exactly as shown (no reconstructed time stamp)."""
        return "".join(self.proxy.index(row, MESSAGE_COLUMN).data() + "\n"
                       for row in range(self.proxy.rowCount()))


class LogFilesView(QtWidgets.QSplitter):
    """List of log files and live viewer of the selected one."""

    # Emitted by the follower thread; queued to the GUI thread. The first argument identifies
    # the follower, so records still in the queue after a file change are dropped.
    _record = Signal(int, object)
    _problem = Signal(int, str, str)

    def __init__(self, config: AppConfig, fs: Optional[SysFS] = None,
                 parent: object = None) -> None:
        super().__init__(parent)
        self._config = config
        self._fs = fs or SysFS()
        self._files: List[LogFile] = []
        self._path = ""
        self._serial = 0
        self._follower: Optional[LogFollower] = None
        self.list = QtWidgets.QListWidget()
        self.viewer = LogFileViewer(config, self)
        self.addWidget(self.list)
        self.addWidget(self.viewer)
        self.setStretchFactor(1, 1)
        self.setSizes([220, 1000])
        self._record.connect(self._add_record)
        self._problem.connect(self._add_problem)
        self.list.currentItemChanged.connect(self._selected)
        self._rescan = QtCore.QTimer(self)
        self._rescan.setInterval(RESCAN_MS)
        self._rescan.timeout.connect(self.rescan)

    @property
    def current_path(self) -> str:
        return self._path

    @property
    def following(self) -> bool:
        return self._follower is not None

    def apply_config(self, config: AppConfig) -> None:
        self._config = config
        self.viewer.apply_config(config)
        self._fill()

    # -- file list -----------------------------------------------------------------------------
    def rescan(self) -> None:
        """Update the list when files appeared, vanished or changed access."""
        files = discover_log_files(self._fs)
        if files != self._files or not files:
            self._files = files
            self._fill()

    def _fill(self) -> None:
        self.list.blockSignals(True)
        self.list.clear()
        for item in self._files:
            row = QtWidgets.QListWidgetItem(item.label)
            row.setData(Qt.ItemDataRole.UserRole, item.path)
            tip = item.path
            if not item.readable:
                row.setFlags(row.flags() & ~Qt.ItemFlag.ItemIsEnabled)
                row.setForeground(self.palette().color(QtGui.QPalette.ColorRole.PlaceholderText))
                tip += "\n" + (tr("Readable by the {group} group", group=item.group)
                               if item.group and item.group != "root"
                               else tr("Readable only by root"))
            row.setToolTip(tip)
            self.list.addItem(row)
        readable = [f.path for f in self._files if f.readable]
        # A file missing for a moment (rotation) stays selected: its follower waits for it.
        path = self._path or (readable[0] if readable else "")
        for index, item in enumerate(self._files):
            if item.path == path:
                self.list.setCurrentRow(index)
        self.list.blockSignals(False)
        if not self._files:
            self.viewer.add_problem(LOG_DIR, tr("No log file found"))
        if path != self._path:
            self.open(path)

    def _selected(self, item: Any, _previous: Any = None) -> None:
        if item is not None and item.flags() & Qt.ItemFlag.ItemIsEnabled:
            self.open(item.data(Qt.ItemDataRole.UserRole))

    # -- following -----------------------------------------------------------------------------
    def open(self, path: str) -> None:
        """Show the end of ``path`` and follow it."""
        self.stop()
        self._path = path
        self.viewer.reset()
        if not path or not self.isVisible():
            return
        serial = self._serial
        logs = self._config.logs
        self._follower = LogFollower(
            [RawFileSource(path, fs=self._fs)],
            on_record=lambda record: self._record.emit(serial, record),
            on_error=lambda name, message: self._problem.emit(serial, name, message),
            backlog=min(max(logs.backlog, MIN_BACKLOG), logs.max_lines))
        self._follower.start()

    def stop(self) -> None:
        self._serial += 1
        if self._follower is not None:
            self._follower.stop(timeout=1.0)
            self._follower = None

    def _add_record(self, serial: int, record: Any) -> None:
        if serial == self._serial:
            self.viewer.add_record(record)

    def _add_problem(self, serial: int, source: str, message: str) -> None:
        if serial == self._serial:
            self.viewer.add_problem(source, message)

    def showEvent(self, event: Any) -> None:  # noqa: N802 - Qt API
        super().showEvent(event)
        if event.spontaneous():     # restored by the window manager: never stopped
            return
        self._rescan.start()
        self.rescan()
        if not self.following:
            self.open(self._path)

    def hideEvent(self, event: Any) -> None:  # noqa: N802 - Qt API
        super().hideEvent(event)
        if not event.spontaneous():
            self._rescan.stop()
            self.stop()
