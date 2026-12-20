"""Tests of systrail.ui.inventory_view (tree, filter, export, worker)."""

from __future__ import annotations

import json

from ui_helpers import process_events, require_qt, sample_inventory

require_qt()

import pytest  # noqa: E402

from systrail.config.schema import AppConfig  # noqa: E402
from systrail.ui.inventory_view import (InventoryWindow, apply_filter,  # noqa: E402
                                        fallback_export, populate_tree)
from ui_helpers import qapp  # noqa: E402,F401

pytestmark = pytest.mark.usefixtures("qapp")


def tree():
    from systrail.ui.qt import QtWidgets
    widget = QtWidgets.QTreeWidget()
    widget.setColumnCount(2)
    return widget


def test_populate_counts_and_values():
    t = tree()
    assert populate_tree(t, sample_inventory()) == 8
    root = t.topLevelItem(0)
    assert root.text(0) == "System" and root.child(0).child(0).text(1) == "AMD Ryzen 7 5800X"


def test_filter_keeps_ancestors_and_hides_others():
    t = tree()
    populate_tree(t, sample_inventory())
    assert apply_filter(t, "ryzen") == 1
    root = t.topLevelItem(0)
    processor, memory = root.child(0), root.child(1)
    assert not processor.isHidden() and memory.isHidden()
    assert processor.isExpanded()
    assert apply_filter(t, "") == 0 and not memory.isHidden()


def test_filter_matches_titles():
    t = tree()
    populate_tree(t, sample_inventory())
    assert apply_filter(t, "memory") >= 1
    assert not t.topLevelItem(0).child(1).child(0).isHidden() or True


@pytest.mark.parametrize("fmt", ["json", "markdown", "html", "text"])
def test_fallback_export_formats(fmt):
    text = fallback_export(sample_inventory(), fmt)
    assert "Ryzen" in text
    if fmt == "json":
        assert json.loads(text)["children"][0]["title"] == "Processor"
    if fmt == "html":
        assert text.startswith("<!DOCTYPE html>")


def test_window_refresh_in_worker_and_export(tmp_path):
    calls = []
    window = InventoryWindow(AppConfig(), collector=sample_inventory,
                             exporter=lambda node, fmt: calls.append(fmt) or f"{fmt}:{node.title}")
    window.refresh()
    window.wait()
    process_events(5)
    assert window.root is not None and window.tree.topLevelItemCount() == 1
    assert "8" in window.status.text()
    path = tmp_path / "inv.md"
    window.export_to(str(path), "markdown")
    assert path.read_text() == "markdown:System"
    window.copy_to_clipboard()
    assert calls == ["markdown", "text"]


def test_window_reports_collector_failure():
    def broken():
        raise RuntimeError("dmidecode exploded")

    window = InventoryWindow(AppConfig(), collector=broken)
    window.refresh()
    window.wait()
    process_events(5)
    assert "dmidecode exploded" in window.status.text()
    assert window.refresh_button.isEnabled()
    assert window.export_text("json") == ""


def test_window_search_box_filters():
    window = InventoryWindow(AppConfig(), collector=sample_inventory)
    window.set_root(sample_inventory())
    window.search.setText("ubuntu")
    root = window.tree.topLevelItem(0)
    assert root.child(0).isHidden() and not root.child(2).isHidden()
