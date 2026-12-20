"""Color themes of the windows and panels (Grafana-inspired dark and light palettes).

:func:`resolve_theme` turns ``config.theme`` (``auto``/``light``/``dark``) into a
:class:`Theme`; ``auto`` follows the desktop, in this order: a ``-dark`` GTK theme name in the
environment, the color scheme reported by the platform (``QStyleHints.colorScheme()``, Qt 6.5
and later), then the lightness of the desktop's Qt palette (captured before SysTrail themes its
own windows, see :func:`apply_theme`). :func:`stylesheet` produces the Qt style sheet applied
to SysTrail's own windows only (never to the whole desktop).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Mapping, Optional


@dataclass(frozen=True)
class Theme:
    """Named colors used by every painter and style sheet."""

    name: str
    background: str
    panel: str
    panel_header: str
    border: str
    text: str
    muted: str
    grid: str
    accent: str
    ok: str
    warning: str
    critical: str
    input: str

    @property
    def dark(self) -> bool:
        return self.name == "dark"


DARK = Theme(name="dark", background="#111217", panel="#181b1f", panel_header="#1f2328",
             border="#2c3235", text="#d8d9da", muted="#8e9297", grid="#262a30",
             accent="#3d71d9", ok="#73bf69", warning="#ff9830", critical="#f2495c",
             input="#0b0c0e")

LIGHT = Theme(name="light", background="#f4f5f5", panel="#ffffff", panel_header="#f7f8fa",
              border="#d8dbe0", text="#24292e", muted="#6e7681", grid="#eceef0",
              accent="#3d71d9", ok="#37872d", warning="#e0752d", critical="#d44a3a",
              input="#ffffff")

THEMES = {"dark": DARK, "light": LIGHT}


def _env_prefers_dark(env: Mapping[str, str]) -> Optional[bool]:
    gtk = env.get("GTK_THEME", "")
    if gtk:
        return gtk.lower().endswith(":dark") or "-dark" in gtk.lower()
    return None


#: Lightness verdict of the desktop palette, captured the first time :func:`apply_theme` replaces
#: the application palette (afterwards the application palette is SysTrail's own).
_desktop_palette_dark: Optional[bool] = None


def _style_hints_dark() -> Optional[bool]:
    """Desktop color scheme from ``QStyleHints.colorScheme()`` (Qt >= 6.5); None if unknown."""
    try:
        from systrail.ui.qt import QtCore, QtGui
    except Exception:  # noqa: BLE001 - no Qt: undecided
        return None
    if QtGui.QGuiApplication.instance() is None:
        return None
    hints = QtGui.QGuiApplication.styleHints()
    scheme_of = getattr(hints, "colorScheme", None)
    schemes = getattr(QtCore.Qt, "ColorScheme", None)
    if scheme_of is None or schemes is None:
        return None
    scheme = scheme_of()
    if scheme == schemes.Dark:
        return True
    if scheme == schemes.Light:
        return False
    return None


def _current_palette_dark() -> Optional[bool]:
    try:
        from systrail.ui.qt import QtGui, QtWidgets
    except Exception:  # noqa: BLE001 - no Qt: undecided
        return None
    app = QtWidgets.QApplication.instance()
    if app is None:
        return None
    color = app.palette().color(QtGui.QPalette.ColorRole.Window)
    return color.lightness() < 128


def _palette_is_dark() -> Optional[bool]:
    if _desktop_palette_dark is not None:
        return _desktop_palette_dark
    return _current_palette_dark()


def desktop_prefers_dark(env: Optional[Mapping[str, str]] = None) -> Optional[bool]:
    """Whether the desktop uses a dark color scheme; None when nothing tells.

    The tray host's background is not exposed by any tray protocol, so the desktop color
    scheme is the best available hint for the icon palette.
    """
    env = env if env is not None else os.environ
    for probe in (lambda: _env_prefers_dark(env), _style_hints_dark, _palette_is_dark):
        verdict = probe()
        if verdict is not None:
            return verdict
    return None


def resolve_theme(requested: str = "auto", env: Optional[Mapping[str, str]] = None) -> Theme:
    """Theme for ``requested``; ``auto`` follows the desktop and defaults to dark (Grafana)."""
    if requested in THEMES:
        return THEMES[requested]
    prefers = desktop_prefers_dark(env)
    if prefers is None:
        prefers = True
    return DARK if prefers else LIGHT


def palette(theme: Theme) -> "object":
    """``QPalette`` of ``theme``.

    Input widgets (spin boxes, combo boxes, line edits, buttons) are themed through the
    palette rather than the style sheet: styling their frame in QSS makes Qt drop the native
    arrows and sub-controls, which looks broken on several styles.
    """
    from systrail.ui.qt import QtGui
    role = QtGui.QPalette.ColorRole
    pal = QtGui.QPalette()
    t = theme
    for r, color in ((role.Window, t.background), (role.WindowText, t.text),
                     (role.Base, t.input), (role.AlternateBase, t.panel_header),
                     (role.Text, t.text), (role.Button, t.panel_header),
                     (role.ButtonText, t.text), (role.Highlight, t.accent),
                     (role.HighlightedText, "#ffffff"), (role.ToolTipBase, t.panel),
                     (role.ToolTipText, t.text), (role.PlaceholderText, t.muted)):
        pal.setColor(r, QtGui.QColor(color))
    group = QtGui.QPalette.ColorGroup.Disabled
    for r in (role.WindowText, role.Text, role.ButtonText):
        pal.setColor(group, r, QtGui.QColor(t.muted))
    return pal


def checked_button_style(theme: Theme) -> str:
    """Style sheet of a toggled-on push button (applied to that button only)."""
    return (f"QPushButton {{ background: {theme.accent}; color: white; border: 1px solid "
            f"{theme.accent}; border-radius: 3px; padding: 4px 12px; }}")


def apply_theme(widget: "object", theme: Theme) -> None:
    """Theme a SysTrail window: palette + style sheet (other applications are untouched).

    The palette is set on the application object: once a widget has a style sheet, Qt derives
    its children's palettes from the application palette, not from the parent's, so a
    per-window palette would be ignored by the input widgets.
    """
    global _desktop_palette_dark
    from systrail.ui.qt import QtWidgets
    pal = palette(theme)
    app = QtWidgets.QApplication.instance()
    if app is not None:
        if _desktop_palette_dark is None:
            _desktop_palette_dark = _current_palette_dark()     # before it is overwritten
        app.setPalette(pal)
    widget.setPalette(pal)
    widget.setStyleSheet(stylesheet(theme))


def stylesheet(theme: Theme) -> str:
    """Qt style sheet for SysTrail windows in ``theme``."""
    t = theme
    return f"""
QWidget#SysTrailWindow, QDialog#SysTrailWindow {{ background: {t.background}; color: {t.text}; }}
QWidget#SysTrailWindow QLabel, QDialog#SysTrailWindow QLabel {{ color: {t.text}; }}
QWidget#SysTrailWindow QToolBar {{ background: {t.panel}; border: none;
    border-bottom: 1px solid {t.border}; spacing: 6px; padding: 4px; }}
QScrollArea, QScrollArea > QWidget > QWidget {{ background: {t.background}; border: none; }}
QTabWidget::pane {{ border: 1px solid {t.border}; background: {t.panel}; }}
QTabBar::tab {{ background: {t.panel_header}; color: {t.muted}; padding: 6px 14px;
    border: 1px solid {t.border}; border-bottom: none; }}
QTabBar::tab:selected {{ background: {t.panel}; color: {t.text};
    border-top: 2px solid {t.accent}; }}
QTableView, QTreeView, QListView, QTableWidget, QTreeWidget, QListWidget {{
    background: {t.panel}; alternate-background-color: {t.panel_header}; color: {t.text};
    gridline-color: {t.border}; border: 1px solid {t.border};
    selection-background-color: {t.accent}; selection-color: white; }}
QHeaderView::section {{ background: {t.panel_header}; color: {t.muted};
    border: none; border-right: 1px solid {t.border}; border-bottom: 1px solid {t.border};
    padding: 4px; }}
QGroupBox {{ border: 1px solid {t.border}; border-radius: 4px; margin-top: 14px;
    padding-top: 6px; color: {t.text}; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 8px; padding: 0 4px; color: {t.muted}; }}
QCheckBox, QRadioButton {{ color: {t.text}; }}
QScrollBar:vertical {{ background: {t.background}; width: 10px; margin: 0; }}
QScrollBar::handle:vertical {{ background: {t.border}; border-radius: 4px; min-height: 30px; }}
QScrollBar:horizontal {{ background: {t.background}; height: 10px; margin: 0; }}
QScrollBar::handle:horizontal {{ background: {t.border}; border-radius: 4px; min-width: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}
QLabel#Banner {{ background: {t.warning}; color: black; padding: 6px; border-radius: 3px; }}
QLabel#Muted {{ color: {t.muted}; }}
"""
