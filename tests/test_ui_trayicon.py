"""Tests of systrail.ui.trayicon (hidden icons must release their D-Bus connection)."""

from __future__ import annotations

from ui_helpers import FakeTrayIcon, require_qt

require_qt()

import pytest  # noqa: E402

from systrail.ui import trayicon  # noqa: E402
from systrail.ui.qt import QtGui, QtWidgets  # noqa: E402
from ui_helpers import qapp  # noqa: E402,F401

pytestmark = pytest.mark.usefixtures("qapp")


@pytest.fixture
def bus(monkeypatch):
    """Fake connections: each shown Qt icon opens one, that only an explicit close releases."""
    state = {"open": set(), "next": 1, "qt": []}

    class QtIcon(FakeTrayIcon):
        def __init__(self):
            super().__init__()
            state["qt"].append(self)
            state["open"].add(state["next"])                  # Qt connects before show()
            state["next"] += 1

    monkeypatch.setattr(trayicon.QtWidgets, "QSystemTrayIcon", QtIcon)
    monkeypatch.setattr(trayicon, "_open_connections", lambda: set(state["open"]))
    monkeypatch.setattr(trayicon, "_close_connections",
                        lambda numbers: state["open"].difference_update(numbers))
    return state


def test_hide_closes_only_its_own_connection(bus):
    first, second = trayicon.PanelTrayIcon(), trayicon.PanelTrayIcon()
    first.show()
    second.show()
    assert bus["open"] == {1, 2}
    first.hide()
    assert bus["open"] == {2} and not first.isVisible() and second.isVisible()


def test_show_again_uses_a_new_icon_with_the_remembered_state(bus):
    icon = trayicon.PanelTrayIcon()
    icon.show()
    icon.show()                                               # no double registration
    assert len(bus["qt"]) == 1
    icon.hide()
    picture, menu = QtGui.QIcon(), QtWidgets.QMenu()
    icon.setIcon(picture)
    icon.setToolTip("tip")
    icon.setContextMenu(menu)
    icon.show()
    assert len(bus["qt"]) == 2 and bus["open"] == {2}
    old, new = bus["qt"]
    assert old.deleted and not old.visible and new.visible
    assert new.tooltip == "tip" and new.menu is menu and new.icon is picture


def test_hidden_icon_never_registers_and_forwards_activation(bus):
    icon = trayicon.PanelTrayIcon()
    icon.setToolTip("x")
    icon.hide()
    assert not bus["qt"] and icon.geometry().isEmpty()
    seen = []
    icon.activated.connect(seen.append)
    icon.show()
    bus["qt"][0].activated.emit("reason")
    assert seen == ["reason"]


def test_without_qtdbus(monkeypatch):
    monkeypatch.setattr(trayicon, "QtDBus", None)
    assert trayicon._open_connections() == set() and trayicon.tray_host_present() is None
