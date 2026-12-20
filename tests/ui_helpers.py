"""Shared helpers of the UI tests (Qt application, fake history, fake tray icons, fake nodes)."""

from __future__ import annotations

import math
import os
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def require_qt() -> Any:
    """Import the Qt compatibility layer or skip the calling test module."""
    try:
        from systrail.ui import qt
    except Exception as exc:  # noqa: BLE001 - QtUnavailableError or a broken binding
        pytest.skip(f"no usable Qt binding: {exc}", allow_module_level=True)
    return qt


@pytest.fixture(scope="session")
def qapp() -> Any:
    qt = require_qt()
    app = qt.QtWidgets.QApplication.instance() or qt.QtWidgets.QApplication([])
    return app


def process_events(times: int = 3) -> None:
    from systrail.ui.qt import QtWidgets
    for _ in range(times):
        QtWidgets.QApplication.processEvents()


NOW = 1_800_000_000.0


def make_history(keys: Optional[List[str]] = None, points: int = 60, step: float = 2.0,
                 now: float = NOW, value: Any = None, size: int = 900) -> Any:
    """History filled with sine waves (or ``value(key, i)``) ending at ``now``."""
    from systrail.core import catalog
    from systrail.core.history import History
    from systrail.core.model import Sample

    keys = keys or catalog.keys()
    history = History(size)
    for i in range(points):
        t = now - (points - 1 - i) * step
        samples = {}
        for key in keys:
            if value is not None:
                v = value(key, i)
            else:
                spec = catalog.get_spec(key)
                top = spec.maximum or 1000.0
                v = top * (0.5 + 0.3 * math.sin(i / 5.0))
            details = {"a": v * 0.5, "b": v * 0.8} if key == "filesystem.usage" else {}
            samples[key] = Sample(key, float(v), t, details)
        history.add_poll(samples)
    return history


class FakeSignal:
    def __init__(self) -> None:
        self.slots: List[Any] = []

    def connect(self, slot: Any) -> None:
        self.slots.append(slot)

    def emit(self, *args: Any) -> None:
        for slot in self.slots:
            slot(*args)


class FakeTrayIcon:
    """Records what the controller does with a tray icon."""

    created = 0

    def __init__(self) -> None:
        FakeTrayIcon.created += 1
        self.serial = FakeTrayIcon.created
        self.icon = None
        self.tooltip = ""
        self.menu = None
        self.visible = False
        self.deleted = False
        self.messages: List[tuple] = []
        self.activated = FakeSignal()

    def setIcon(self, icon: Any) -> None:  # noqa: N802
        self.icon = icon

    def setToolTip(self, text: str) -> None:  # noqa: N802
        self.tooltip = text

    def setContextMenu(self, menu: Any) -> None:  # noqa: N802
        self.menu = menu

    def show(self) -> None:
        self.visible = True

    def hide(self) -> None:
        self.visible = False

    def deleteLater(self) -> None:  # noqa: N802
        self.deleted = True

    def showMessage(self, *args: Any) -> None:  # noqa: N802
        self.messages.append(args)


@dataclass
class FakeNode:
    """InventoryNode look-alike."""

    title: str
    value: str = ""
    children: List["FakeNode"] = field(default_factory=list)

    def add(self, title: str, value: object = "") -> "FakeNode":
        node = FakeNode(title, "" if value is None else str(value))
        self.children.append(node)
        return node


def sample_inventory() -> FakeNode:
    root = FakeNode("System")
    cpu = root.add("Processor")
    cpu.add("Model", "AMD Ryzen 7 5800X")
    cpu.add("Cores", 8)
    mem = root.add("Memory")
    mem.add("Total", "31.3 GiB")
    os_node = root.add("Operating system")
    os_node.add("Distribution", "Ubuntu 22.04.5 LTS")
    return root


@dataclass
class FakeRecord:
    """LogRecord look-alike."""

    timestamp: float
    source: str
    priority: int
    identifier: str
    message: str
    pid: Optional[int] = None
    host: str = ""


@dataclass
class FakeAlert:
    key: str
    state: Any
    value: float = 95.0
    limit: float = 90.0
    comparator: str = ">"
    timestamp: float = NOW
    message: str = "CPU usage is 95 % (limit 90 %)"


def pixel_colors(image: Any) -> Dict[str, int]:
    """Histogram of opaque pixel colors (``#rrggbb`` -> count)."""
    from systrail.ui.qt import QtGui
    counts: Dict[str, int] = {}
    for y in range(image.height()):
        for x in range(image.width()):
            c = QtGui.QColor(image.pixel(x, y))
            if QtGui.qAlpha(image.pixel(x, y)) > 200:
                counts[c.name()] = counts.get(c.name(), 0) + 1
    return counts


def has_color_near(image: Any, target: str, tolerance: int = 40, minimum: int = 3,
                   region: Optional[tuple] = None) -> bool:
    """True when at least ``minimum`` opaque pixels are within ``tolerance`` of ``target``."""
    from systrail.ui.qt import QtGui
    t = QtGui.QColor(target)
    x0, y0, x1, y1 = region or (0, 0, image.width(), image.height())
    found = 0
    for y in range(y0, y1):
        for x in range(x0, x1):
            rgb = image.pixel(x, y)
            if QtGui.qAlpha(rgb) < 150:
                continue
            c = QtGui.QColor(rgb)
            if (abs(c.red() - t.red()) + abs(c.green() - t.green())
                    + abs(c.blue() - t.blue())) <= tolerance:
                found += 1
                if found >= minimum:
                    return True
    return False
