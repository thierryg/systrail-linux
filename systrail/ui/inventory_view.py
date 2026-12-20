"""System inventory window: the hardware and OS map as a searchable tree.

The inventory (:func:`systrail.inventory.collect_inventory`) runs external tools and reads many
files, so it is built in a worker thread; the result comes back to the GUI thread through a
queued signal. Node titles are English vocabulary translated with ``tr()``; values are data and
are never translated. Export uses :func:`systrail.inventory.export_inventory` (JSON, Markdown,
HTML, text) with a local fallback, both injectable for tests.
"""

from __future__ import annotations

import json
import logging
import threading
from typing import Any, Callable, Dict, List, Optional

from systrail.config.schema import AppConfig
from systrail.i18n import tr
from systrail.ui.qt import QtCore, QtWidgets, Signal
from systrail.ui.theme import apply_theme, resolve_theme

log = logging.getLogger(__name__)
Qt = QtCore.Qt

FORMATS = (("json", "JSON (*.json)", ".json"), ("markdown", "Markdown (*.md)", ".md"),
           ("html", "HTML (*.html)", ".html"), ("text", "Text (*.txt)", ".txt"))

Collector = Callable[[], Any]
Exporter = Callable[[Any, str], str]


def _node_dict(node: Any) -> Dict[str, Any]:
    data: Dict[str, Any] = {"title": node.title}
    if node.value:
        data["value"] = node.value
    if node.children:
        data["children"] = [_node_dict(c) for c in node.children]
    return data


def fallback_export(node: Any, fmt: str) -> str:
    """Minimal exporter working on any duck-typed node (title, value, children)."""
    if fmt == "json":
        return json.dumps(_node_dict(node), indent=2, ensure_ascii=False) + "\n"
    lines: List[str] = []

    def walk(n: Any, depth: int) -> None:
        text = f"{n.title}: {n.value}" if n.value else n.title
        if fmt == "markdown":
            lines.append(("#" * min(6, depth + 1) + " " + n.title) if n.children and not n.value
                         else "  " * max(0, depth - 1) + f"- **{n.title}**"
                         + (f": {n.value}" if n.value else ""))
        elif fmt == "html":
            from html import escape
            lines.append("<li>" + escape(text) + ("<ul>" if n.children else "</li>"))
        else:
            lines.append("  " * depth + text)
        for child in n.children:
            walk(child, depth + 1)
        if fmt == "html" and n.children:
            lines.append("</ul></li>")

    walk(node, 0)
    if fmt == "html":
        return "<!DOCTYPE html><html><body><ul>" + "".join(lines) + "</ul></body></html>\n"
    return "\n".join(lines) + "\n"


def default_exporter(node: Any, fmt: str) -> str:
    """Official exporter when the inventory package is installed, else the fallback."""
    try:
        from systrail.inventory import export_inventory
    except ImportError:
        return fallback_export(node, fmt)
    return export_inventory(node, fmt)


def default_collector() -> Any:
    from systrail.inventory import collect_inventory
    return collect_inventory()


def populate_tree(tree: "QtWidgets.QTreeWidget", root: Any) -> int:
    """Fill ``tree`` with ``root`` and its descendants; return the number of items."""
    tree.clear()
    count = 0

    def add(parent: Any, node: Any) -> None:
        nonlocal count
        item = QtWidgets.QTreeWidgetItem([tr(node.title), str(node.value or "")])
        item.setData(0, Qt.ItemDataRole.UserRole, node.title)
        if node.value:
            item.setToolTip(1, str(node.value))
        if parent is None:
            tree.addTopLevelItem(item)
        else:
            parent.addChild(item)
        count += 1
        for child in node.children:
            add(item, child)

    add(None, root)
    tree.expandToDepth(1)
    return count


def apply_filter(tree: "QtWidgets.QTreeWidget", text: str) -> int:
    """Hide items not matching ``text`` (title or value) unless a descendant matches.

    Returns the number of matching items. Matching items' ancestors are expanded.
    """
    needle = text.strip().lower()
    matches = 0

    def visit(item: Any) -> bool:
        nonlocal matches
        own = not needle or needle in item.text(0).lower() or needle in item.text(1).lower() \
            or needle in str(item.data(0, Qt.ItemDataRole.UserRole) or "").lower()
        if own and needle:
            matches += 1
        child_match = False
        for i in range(item.childCount()):
            child_match = visit(item.child(i)) or child_match
        visible = own or child_match
        item.setHidden(not visible)
        if needle and child_match:
            item.setExpanded(True)
        return visible

    for i in range(tree.topLevelItemCount()):
        visit(tree.topLevelItem(i))
    return matches


class InventoryWindow(QtWidgets.QWidget):
    """Tree view of the inventory with search, refresh, export and copy."""

    loaded = Signal(object)
    failed = Signal(str)

    def __init__(self, config: AppConfig, collector: Optional[Collector] = None,
                 exporter: Optional[Exporter] = None, parent: object = None) -> None:
        super().__init__(parent)
        self.setObjectName("SysTrailWindow")
        self.setWindowFlag(Qt.WindowType.Window, True)
        self.resize(900, 700)
        self._collector = collector or default_collector
        self._exporter = exporter or default_exporter
        self.root: Any = None
        self._worker: Optional[threading.Thread] = None
        self.loaded.connect(self.set_root)
        self.failed.connect(self._show_error)
        self._build()
        self.apply_config(config)

    def _build(self) -> None:
        layout = QtWidgets.QVBoxLayout(self)
        bar = QtWidgets.QHBoxLayout()
        self.search = QtWidgets.QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda text: apply_filter(self.tree, text))
        bar.addWidget(self.search, 1)
        self.expand_button = QtWidgets.QPushButton()
        self.collapse_button = QtWidgets.QPushButton()
        self.refresh_button = QtWidgets.QPushButton()
        self.copy_button = QtWidgets.QPushButton()
        self.export_button = QtWidgets.QPushButton()
        for button in (self.expand_button, self.collapse_button, self.refresh_button,
                       self.copy_button, self.export_button):
            bar.addWidget(button)
        layout.addLayout(bar)
        self.tree = QtWidgets.QTreeWidget()
        self.tree.setColumnCount(2)
        self.tree.setAlternatingRowColors(True)
        self.tree.setUniformRowHeights(True)
        self.tree.header().setStretchLastSection(True)
        self.tree.setColumnWidth(0, 300)
        layout.addWidget(self.tree, 1)
        self.status = QtWidgets.QLabel()
        self.status.setObjectName("Muted")
        layout.addWidget(self.status)
        self.expand_button.clicked.connect(self.tree.expandAll)
        self.collapse_button.clicked.connect(self.tree.collapseAll)
        self.refresh_button.clicked.connect(self.refresh)
        self.copy_button.clicked.connect(self.copy_to_clipboard)
        self.export_button.clicked.connect(self.export_dialog)

    def retranslate(self) -> None:
        self.setWindowTitle(tr("System inventory"))
        self.search.setPlaceholderText(tr("Search…"))
        self.expand_button.setText(tr("Expand all"))
        self.collapse_button.setText(tr("Collapse all"))
        self.refresh_button.setText(tr("Refresh"))
        self.copy_button.setText(tr("Copy"))
        self.export_button.setText(tr("Export…"))
        self.tree.setHeaderLabels([tr("Item"), tr("Value")])
        if self.root is not None:
            self.set_root(self.root)

    def apply_config(self, config: AppConfig) -> None:
        apply_theme(self, resolve_theme(config.theme))
        self.retranslate()

    # -- loading -------------------------------------------------------------------------------
    @property
    def busy(self) -> bool:
        return bool(self._worker and self._worker.is_alive())

    def refresh(self) -> None:
        """Collect the inventory in a worker thread (no-op if one is running)."""
        if self.busy:
            return
        self.refresh_button.setEnabled(False)
        self.status.setText(tr("Collecting the system inventory…"))
        self._worker = threading.Thread(target=self._collect, name="systrail-inventory",
                                        daemon=True)
        self._worker.start()

    def _collect(self) -> None:
        try:
            root = self._collector()
        except Exception as exc:  # noqa: BLE001 - reported in the window, never fatal
            log.exception("inventory failed")
            self.failed.emit(str(exc))
            return
        self.loaded.emit(root)

    def wait(self, timeout: float = 10.0) -> None:
        """Wait for the worker (tests)."""
        if self._worker:
            self._worker.join(timeout)

    def set_root(self, root: Any) -> None:
        self.root = root
        count = populate_tree(self.tree, root)
        apply_filter(self.tree, self.search.text())
        self.refresh_button.setEnabled(True)
        self.status.setText(tr("{count} items", count=count))

    def _show_error(self, message: str) -> None:
        self.refresh_button.setEnabled(True)
        self.status.setText(tr("Inventory failed: {error}", error=message))

    # -- export --------------------------------------------------------------------------------
    def export_text(self, fmt: str) -> str:
        if self.root is None:
            return ""
        return self._exporter(self.root, fmt)

    def copy_to_clipboard(self) -> None:
        text = self.export_text("text")
        if text:
            QtWidgets.QApplication.clipboard().setText(text)
            self.status.setText(tr("Copied to the clipboard"))

    def export_to(self, path: str, fmt: str) -> None:
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(self.export_text(fmt))

    def export_dialog(self) -> None:
        if self.root is None:
            return
        filters = ";;".join(f for _, f, _ in FORMATS)
        path, chosen = QtWidgets.QFileDialog.getSaveFileName(
            self, tr("Export inventory"), "systrail-inventory.json", filters)
        if not path:
            return
        fmt, _, ext = next((x for x in FORMATS if x[1] == chosen), FORMATS[0])
        if not path.endswith(ext):
            path += ext
        try:
            self.export_to(path, fmt)
            self.status.setText(tr("Exported to {path}", path=path))
        except Exception as exc:  # noqa: BLE001 - OSError or exporter error, shown to the user
            QtWidgets.QMessageBox.critical(self, tr("Export inventory"), str(exc))
