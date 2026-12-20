"""Qt user interface: tray indicators, dashboard, settings, inventory and log windows.

Only this package imports Qt (through :mod:`systrail.ui.qt`). The modules :mod:`series`,
:mod:`statefile`, :mod:`alertstate`, :mod:`dashmodel`, :mod:`labels` and :mod:`services` are
toolkit independent and importable without any Qt binding. Entry point: :func:`systrail.ui.app.run_tray`.
"""

from __future__ import annotations
