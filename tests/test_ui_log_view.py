"""Tests of systrail.ui.log_view (batched model, filters, window)."""

from __future__ import annotations

from ui_helpers import NOW, FakeRecord, require_qt

require_qt()

import pytest  # noqa: E402

from systrail.config.schema import AppConfig  # noqa: E402
from systrail.ui.log_view import (LogFilterProxy, LogTableModel, LogWindow,  # noqa: E402
                                  format_record)
from ui_helpers import qapp  # noqa: E402,F401

pytestmark = pytest.mark.usefixtures("qapp")


def rec(i=0, source="syslog", priority=6, ident="sshd", msg=None, pid=42):
    return FakeRecord(NOW + i, source, priority, ident, msg or f"message {i}", pid)


def test_inserts_are_batched():
    model = LogTableModel(100)
    model.timer.stop()
    inserts = []
    model.rowsInserted.connect(lambda parent, first, last: inserts.append((first, last)))
    for i in range(50):
        model.enqueue(rec(i))
    assert model.rowCount() == 0 and model.pending == 50
    assert model.flush() == 50
    assert inserts == [(0, 49)] and model.rowCount() == 50
    assert model.flush() == 0


def test_max_rows_drops_oldest():
    model = LogTableModel(10)
    model.timer.stop()
    for i in range(8):
        model.enqueue(rec(i))
    model.flush()
    for i in range(8, 15):
        model.enqueue(rec(i))
    model.flush()
    assert model.rowCount() == 10
    assert model.record(0).message == "message 5" and model.record(9).message == "message 14"


def test_huge_burst_keeps_newest_only():
    model = LogTableModel(5)
    model.timer.stop()
    for i in range(100):
        model.enqueue(rec(i))
    model.flush()
    assert [r.message for r in model.records()] == [f"message {i}" for i in range(95, 100)]


def test_paused_model_defers_and_shrink():
    model = LogTableModel(100)
    model.timer.stop()
    model.paused = True
    model.enqueue(rec())
    assert model.flush() == 0
    model.paused = False
    assert model.flush() == 1
    for i in range(10):
        model.enqueue(rec(i))
    model.flush()
    model.set_max_rows(3)
    assert model.rowCount() == 3
    model.clear()
    assert model.rowCount() == 0


def test_model_display_and_colors():
    from systrail.ui.qt import QtCore
    model = LogTableModel()
    model.timer.stop()
    model.enqueue(rec(source="kernel", priority=3, ident="kernel", msg="oops", pid=None))
    model.flush()
    data = [model.data(model.index(0, c)) for c in range(model.columnCount())]
    assert data[1] == "kernel" and data[2] == "err" and data[4] == "" and data[5] == "oops"
    brush = model.data(model.index(0, 5), QtCore.Qt.ItemDataRole.ForegroundRole)
    assert brush is not None
    assert model.headerData(0, QtCore.Qt.Orientation.Horizontal) == "Time"


def proxy_with(records):
    model = LogTableModel()
    model.timer.stop()
    for r in records:
        model.enqueue(r)
    model.flush()
    proxy = LogFilterProxy()
    proxy.setSourceModel(model)
    return proxy


def test_filters_priority_source_text_regex():
    proxy = proxy_with([rec(0, "kernel", 3, "kernel", "usb disconnect"),
                        rec(1, "syslog", 6, "sshd", "Accepted password"),
                        rec(2, "syslog", 7, "cron", "debug detail")])
    proxy.set_filters(min_priority=6)
    assert proxy.rowCount() == 2
    proxy.set_filters(source="kernel")
    assert proxy.rowCount() == 1
    proxy.set_filters(text="SSHD")
    assert proxy.rowCount() == 1
    proxy.set_filters(text="usb|cron", use_regex=True)
    assert proxy.rowCount() == 2
    proxy.set_filters(text="usb|cron")
    assert proxy.rowCount() == 0
    proxy.set_filters(text="([", use_regex=True)
    assert proxy.error and proxy.rowCount() == 0


def test_format_record():
    line = format_record(rec(msg="hello", pid=7))
    assert line.endswith("sshd[7]: hello") and " info " in line


def test_window_feed_filter_save(tmp_path):
    started = []
    window = LogWindow(AppConfig(), on_first_show=lambda: started.append(1))
    window.show()
    window.show()
    assert started == [1]
    window.add_record(rec(0, msg="alpha"))
    window.add_record(rec(1, msg="beta"))
    window.model.flush()
    window.search.setText("beta")
    assert window.proxy.rowCount() == 1
    path = tmp_path / "out.log"
    window.save_to(str(path))
    assert path.read_text().count("\n") == 1 and "beta" in path.read_text()
    assert "1 of 2" in window.status.text()
    window.close()


def test_window_pause_and_problem_banner():
    window = LogWindow(AppConfig())
    window.pause.setChecked(True)
    window.add_record(rec())
    window.model.flush()
    assert window.model.rowCount() == 0
    window.pause.setChecked(False)
    assert window.model.rowCount() == 1
    window.add_problem("journal", "Permission denied")
    window.add_problem("journal", "Permission denied")
    assert "adm" in window.banner.text() and window.banner.text().count("Permission") == 1


def test_window_min_priority_from_config():
    config = AppConfig()
    config.logs.min_priority = 4
    config.logs.max_lines = 300
    window = LogWindow(config)
    assert window.proxy.min_priority == 4 and window.model.max_rows == 300
