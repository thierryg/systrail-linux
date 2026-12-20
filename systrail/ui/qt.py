"""Qt binding compatibility layer: PySide6, PyQt6 or PyQt5, whichever is installed.

Every UI module imports Qt only from here::

    from systrail.ui.qt import QtCore, QtGui, QtWidgets, Signal, Slot, exec_

Rules that keep the code portable across the three bindings:

* use fully scoped enums (``QtCore.Qt.AlignmentFlag.AlignCenter``), valid in PyQt5 >= 5.11,
  PyQt6 and PySide6;
* use :data:`Signal` / :data:`Slot` (PyQt's ``pyqtSignal`` is aliased);
* call :func:`exec_` instead of ``exec()``/``exec_()``.

The preferred binding can be forced with ``SYSTRAIL_QT=pyside6|pyqt6|pyqt5``.
"""

from __future__ import annotations

import importlib
import os
from typing import Any, List, Tuple

from systrail.errors import SysTrailError


class QtUnavailableError(SysTrailError):
    """No supported Qt binding is installed."""


_ORDER: Tuple[str, ...] = ("PySide6", "PyQt6", "PyQt5")


def _candidates() -> List[str]:
    forced = os.environ.get("SYSTRAIL_QT", "").lower()
    order = list(_ORDER)
    for name in _ORDER:
        if name.lower() == forced:
            order.remove(name)
            order.insert(0, name)
    return order


def _load() -> Tuple[str, Any, Any, Any]:
    errors = []
    for name in _candidates():
        try:
            core = importlib.import_module(f"{name}.QtCore")
            gui = importlib.import_module(f"{name}.QtGui")
            widgets = importlib.import_module(f"{name}.QtWidgets")
            return name, core, gui, widgets
        except ImportError as exc:
            errors.append(f"{name}: {exc}")
    raise QtUnavailableError("no Qt binding found (install PySide6, PyQt6 or PyQt5): "
                             + "; ".join(errors))


BINDING, QtCore, QtGui, QtWidgets = _load()

if BINDING == "PySide6":
    Signal = QtCore.Signal
    Slot = QtCore.Slot
else:
    Signal = QtCore.pyqtSignal
    Slot = QtCore.pyqtSlot

QT_VERSION: str = QtCore.qVersion()


def exec_(obj: Any, *args: Any) -> Any:
    """Run ``obj.exec()`` (Qt 6) or ``obj.exec_()`` (PyQt5)."""
    method = getattr(obj, "exec", None) or getattr(obj, "exec_")
    return method(*args)


def binding_info() -> str:
    return f"{BINDING} (Qt {QT_VERSION})"
