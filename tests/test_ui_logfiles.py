"""System logs tab of the dashboard: discovery of /var/log files and live view."""

from __future__ import annotations

import os
import time

from ui_helpers import NOW, make_history, require_qt

require_qt()

import pytest  # noqa: E402

from systrail.collectors.base import SysFS  # noqa: E402
from systrail.config.schema import AppConfig  # noqa: E402
from systrail.logs.files import RawFileSource, discover_log_files  # noqa: E402
from systrail.logs.sources import FileTailSource  # noqa: E402
from systrail.ui.dashboard import LOGS_TAB, DashboardWindow  # noqa: E402
from systrail.ui.qt import QtCore, QtWidgets  # noqa: E402
from ui_helpers import qapp  # noqa: E402,F401

pytestmark = pytest.mark.usefixtures("qapp")


@pytest.fixture
def root(tmp_path):
    logs = tmp_path / "var" / "log"
    (logs / "apt").mkdir(parents=True)
    for name in ("syslog", "kern.log", "dpkg.log", "Xorg.0.log", "apt/history.log",
                 # left out: rotated, compressed, binary
                 "syslog.1", "kern.log.1", "dnf.log.2.gz", "app-20261201.log", "wtmp", "lastlog"):
        (logs / name).write_text(f"first line of {name}\n")
    return tmp_path


def wait_for(condition, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        QtWidgets.QApplication.processEvents()
        if condition():
            return True
        time.sleep(0.01)
    return False


def open_logs(root, config=None, changes=None):
    win = DashboardWindow(config or AppConfig(), make_history(), now=lambda: NOW,
                          log_fs=SysFS(str(root)),
                          on_change=changes.append if changes is not None else None)
    win.show()
    win.tab_bar.setCurrentIndex(win.tab_bar.count() - 1)
    return win


def lines(win):
    win.logs_view.viewer.model.flush()
    return win.logs_view.viewer.visible_text().splitlines()


def test_discovery_order_and_exclusions(root):
    found = discover_log_files(SysFS(str(root)))
    assert [f.label for f in found] == ["syslog", "kern.log", "apt/history.log", "dpkg.log",
                                        "Xorg.0.log"]
    assert found[0].path == "/var/log/syslog"
    assert discover_log_files(SysFS(str(root / "nowhere"))) == []


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read everything")
def test_unreadable_file_is_listed_but_disabled(root):
    (root / "var/log/syslog").chmod(0)
    win = open_logs(root)
    item = win.logs_view.list.item(0)
    assert item.text() == "syslog" and not item.flags() & QtCore.Qt.ItemFlag.ItemIsEnabled
    assert "root" in item.toolTip()
    assert win.logs_view.current_path == "/var/log/kern.log"
    win.close()


def test_raw_lines_keep_their_text_and_priority():
    source = RawFileSource("/x")
    line = "2026-12-22 08:09:01 status error \x1b[0m pkg"
    record = source._parse(line)
    assert record.message == line.replace("\x1b", " ") and record.priority == 3
    assert source._parse("\n") is None


def test_backlog_is_bounded_without_newlines(tmp_path, monkeypatch):
    monkeypatch.setattr(FileTailSource, "BLOCK", 10)
    monkeypatch.setattr(FileTailSource, "MAX_BACKLOG", 50)
    path = tmp_path / "x.log"
    path.write_text("a" * 1000)
    assert FileTailSource(str(path)).backlog(5) == []


def test_live_follow_and_file_change(root):
    win = open_logs(root)
    assert win.logs_shown and not win.scroll.isVisible() and win.logs_view.isVisible()
    assert wait_for(lambda: lines(win) == ["first line of syslog"])
    with open(root / "var/log/syslog", "a") as handle:
        handle.write("a new line\n")
    assert wait_for(lambda: lines(win) == ["first line of syslog", "a new line"])
    win.logs_view.list.setCurrentRow(3)
    assert wait_for(lambda: lines(win) == ["first line of dpkg.log"])
    win.close()


def test_records_of_the_previous_file_are_dropped(root):
    win = open_logs(root)
    view = win.logs_view
    old = view._serial
    view.list.setCurrentRow(1)
    view._add_record(old, RawFileSource("/x")._parse("stale"))
    assert wait_for(lambda: lines(win) == ["first line of kern.log"])
    win.close()


def test_following_only_while_visible(root):
    changes = []
    win = open_logs(root, changes=changes)
    view = win.logs_view
    assert view.following and not win.edit_button.isEnabled()
    win.tab_bar.setCurrentIndex(0)                 # same panels tab as before
    assert not view.following and win.scroll.isVisible() and win.edit_button.isEnabled()
    win.cycle_tab(-1)
    assert win.logs_shown and view.following
    win.tab_bar.setCurrentIndex(2)
    assert not win.logs_shown and win.current_tab == "storage-network"
    win.show_logs()
    win.close()
    assert not view.following
    win.show()
    assert view.following
    win.close()
    assert all(LOGS_TAB not in [t.id for t in c.tabs] for c in changes)


def test_new_file_appears_and_selection_is_kept(root):
    win = open_logs(root)
    view = win.logs_view
    view.list.setCurrentRow(1)
    (root / "var/log/auth.log").write_text("x\n")
    view.rescan()
    assert [view.list.item(i).text() for i in range(3)] == ["syslog", "kern.log", "auth.log"]
    assert view.current_path == "/var/log/kern.log" and view.list.currentRow() == 1
    win.close()


def test_no_log_file(tmp_path):
    win = open_logs(tmp_path)
    assert "No log file found" in win.logs_view.viewer.banner.text()
    assert not win.logs_view.following
    win.close()


def test_config_change_keeps_the_logs_tab(root):
    win = open_logs(root)
    config = AppConfig()
    config.theme = "light"
    win.apply_config(config)
    assert win.logs_shown and win.tab_bar.currentIndex() == win.tab_bar.count() - 1
    assert win.logs_view.following
    win.close()


def test_logs_tab_leaves_the_bar_in_edit_mode(root):
    win = open_logs(root)
    win.tab_bar.setCurrentIndex(0)
    win.edit_button.setChecked(True)
    ids = [win.tab_bar.tabData(i) for i in range(win.tab_bar.count())]
    assert LOGS_TAB not in ids
    win.add_tab("Mine")
    assert win.tab_bar.count() == 6
    win.edit_button.setChecked(False)
    assert win.tab_bar.count() == 7 and win.tab_bar.tabData(6) == LOGS_TAB
    assert win.current_tab == "mine" and win.tab_bar.currentIndex() == 5
    win.close()
