"""Tests of systrail.ui.theme (theme resolution, desktop color scheme detection)."""

from __future__ import annotations

from ui_helpers import require_qt

require_qt()

import pytest  # noqa: E402

from systrail.ui import theme as theme_mod  # noqa: E402
from systrail.ui.theme import DARK, LIGHT, desktop_prefers_dark, resolve_theme  # noqa: E402
from ui_helpers import qapp  # noqa: E402,F401

pytestmark = pytest.mark.usefixtures("qapp")


def test_explicit_themes():
    assert resolve_theme("dark") is DARK and resolve_theme("light") is LIGHT


@pytest.mark.parametrize("gtk, expected", [("Adwaita:dark", True), ("Arc-Dark", True),
                                           ("Adwaita", False)])
def test_gtk_theme_env_wins(gtk, expected, monkeypatch):
    monkeypatch.setattr(theme_mod, "_style_hints_dark", lambda: not expected)
    assert desktop_prefers_dark({"GTK_THEME": gtk}) is expected


def test_style_hints_before_palette(monkeypatch):
    monkeypatch.setattr(theme_mod, "_style_hints_dark", lambda: False)
    monkeypatch.setattr(theme_mod, "_palette_is_dark", lambda: True)
    assert desktop_prefers_dark({}) is False
    assert resolve_theme("auto", {}) is LIGHT


def test_palette_used_when_scheme_unknown(monkeypatch):
    monkeypatch.setattr(theme_mod, "_style_hints_dark", lambda: None)
    monkeypatch.setattr(theme_mod, "_palette_is_dark", lambda: False)
    assert resolve_theme("auto", {}) is LIGHT


def test_default_is_dark_when_nothing_tells(monkeypatch):
    monkeypatch.setattr(theme_mod, "_style_hints_dark", lambda: None)
    monkeypatch.setattr(theme_mod, "_palette_is_dark", lambda: None)
    assert desktop_prefers_dark({}) is None
    assert resolve_theme("auto", {}) is DARK


def test_style_hints_probe_returns_bool_or_none():
    assert theme_mod._style_hints_dark() in (True, False, None)


def test_desktop_palette_captured_before_apply_theme(monkeypatch):
    from systrail.ui.qt import QtWidgets
    monkeypatch.setattr(theme_mod, "_desktop_palette_dark", None)
    monkeypatch.setattr(theme_mod, "_current_palette_dark", lambda: False)
    widget = QtWidgets.QWidget()
    app = QtWidgets.QApplication.instance()
    saved = app.palette()
    try:
        theme_mod.apply_theme(widget, DARK)             # SysTrail's palette replaces the app's
        assert theme_mod._desktop_palette_dark is False
        assert theme_mod._palette_is_dark() is False    # the desktop verdict is remembered
    finally:
        app.setPalette(saved)
        widget.deleteLater()
