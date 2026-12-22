"""System tray: one live mini-panel icon per enabled indicator, and the shared context menu.

:class:`TrayController` keeps the set of ``QSystemTrayIcon`` objects in sync with
``config.tray.indicators`` (add, remove, reorder at any time, without restart) and repaints every
icon at each poll through :class:`~systrail.ui.render.IconRenderer`. The icon objects come from
an injectable factory so that the controller logic is unit tested with fakes. The icons use the
light or dark palette chosen from ``config.theme`` (``auto`` follows the desktop color scheme,
see :func:`icon_theme`) and are repainted when the desktop scheme or palette changes.

:class:`TrayMenuBuilder` (Builder pattern) produces the single context menu shared by all icons:
Dashboard, Inventory, Logs, Settings, Indicators (checkable, toggles are saved at once),
Pause/Resume, About, Quit. The menu calls back through a :class:`MenuActions` object (Command
pattern: each entry is bound to one callable), keeping the builder free of application logic.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional

from systrail import APP_NAME
from systrail.config.schema import AppConfig, IndicatorConfig
from systrail.core.units import format_value
from systrail.i18n import tr
from systrail.ui.qt import QtCore, QtGui, QtWidgets
from systrail.ui.render import IconModel, IconRenderer, theme_for_panel
from systrail.ui.series import Series, build_series, top_details
from systrail.ui.theme import Theme, resolve_theme

log = logging.getLogger(__name__)
Qt = QtCore.Qt

BLINK_MS = 600


def _noop(*_args: Any) -> None:
    """Default action: do nothing (Null Object for unbound menu entries)."""


@dataclass
class MenuActions:
    """Callbacks bound to the menu entries (Command pattern)."""

    open_dashboard: Callable[[], None] = _noop
    open_inventory: Callable[[], None] = _noop
    open_logs: Callable[[], None] = _noop
    open_settings: Callable[[], None] = _noop
    open_curves: Callable[..., None] = _noop        # optional anchor: tray icon geometry
    toggle_indicator: Callable[[str, bool], None] = _noop
    toggle_pause: Callable[[], None] = _noop
    about: Callable[[], None] = _noop
    quit: Callable[[], None] = _noop


class TrayMenuBuilder:
    """Builds the context menu shared by every tray icon (Builder pattern)."""

    def __init__(self, actions: MenuActions) -> None:
        self.actions = actions

    def build(self, config: AppConfig, paused: bool = False,
              menu: Optional["QtWidgets.QMenu"] = None) -> "QtWidgets.QMenu":
        """Fill ``menu`` (cleared first) or a new menu; return it."""
        if menu is None:
            menu = QtWidgets.QMenu()
        menu.clear()
        a = self.actions
        self._add(menu, tr("Dashboard"), a.open_dashboard, "dashboard").setFont(self._bold(menu))
        self._add(menu, tr("Metric curves"), a.open_curves, "curves")
        self._add(menu, tr("System inventory"), a.open_inventory, "inventory")
        self._add(menu, tr("Kernel and system logs"), a.open_logs, "logs")
        menu.addSeparator()
        sub = menu.addMenu(tr("Indicators"))
        sub.setObjectName("indicators")
        for ind in config.tray.indicators:
            action = sub.addAction(self._indicator_text(ind))
            action.setObjectName(f"indicator:{ind.id}")
            action.setCheckable(True)
            action.setChecked(ind.enabled)
            # Deferred: the handler saves the config, which rebuilds this very menu; deleting
            # an action from inside its own signal emission would be unsafe.
            action.toggled.connect(lambda checked, ident=ind.id: QtCore.QTimer.singleShot(
                0, lambda: a.toggle_indicator(ident, checked)))
        self._add(menu, tr("Settings…"), a.open_settings, "settings")
        self._add(menu, tr("Resume monitoring") if paused else tr("Pause monitoring"),
                  a.toggle_pause, "pause")
        menu.addSeparator()
        self._add(menu, tr("About {app}", app=APP_NAME), a.about, "about")
        self._add(menu, tr("Quit"), a.quit, "quit")
        return menu

    @staticmethod
    def _indicator_text(ind: IndicatorConfig) -> str:
        from systrail.core import catalog
        names = ", ".join(tr(catalog.get_spec(k).label) for k in ind.metrics)
        return f"{ind.label} — {names}"

    @staticmethod
    def _bold(menu: "QtWidgets.QMenu") -> "QtGui.QFont":
        font = QtGui.QFont(menu.font())
        font.setBold(True)
        return font

    @staticmethod
    def _add(menu: "QtWidgets.QMenu", text: str, slot: Callable[[], None],
             name: str) -> "QtWidgets.QAction":
        action = menu.addAction(text)
        action.setObjectName(name)
        action.triggered.connect(lambda _checked=False: QtCore.QTimer.singleShot(0, slot))
        return action


def tooltip_text(indicator: IndicatorConfig, series: List[Series], window_s: float,
                 alerts: Optional[Dict[str, str]] = None) -> str:
    """Plain-text tooltip of one indicator: values, min/avg/max of the window, top details."""
    lines = [f"{APP_NAME} — {indicator.label}"]
    alerts = alerts or {}
    for s in series:
        value = format_value(s.last, s.unit) if s.last is not None else "—"
        lines.append(f"{s.label}: {value}")
        if s.values:
            lines.append("  " + tr("min {min} · avg {avg} · max {max} ({window} s)",
                                   min=format_value(s.minimum, s.unit),
                                   avg=format_value(s.average, s.unit),
                                   max=format_value(s.peak, s.unit), window=int(window_s)))
        details = top_details(s.details, 4)
        if details:
            lines.append("  " + "  ".join(f"{name} {format_value(v, s.unit)}"
                                          for name, v in details))
        if s.key in alerts:
            lines.append("⚠ " + alerts[s.key])
    return "\n".join(lines)


def default_icon_factory() -> "QtWidgets.QSystemTrayIcon":
    return QtWidgets.QSystemTrayIcon()


def icon_theme(requested: str = "auto") -> Theme:
    """Palette of the tray icons for ``config.theme``.

    ``light`` and ``dark`` are explicit. ``auto`` follows the desktop color scheme: no tray
    protocol exposes the panel background, and panels usually follow the desktop scheme
    (:func:`~systrail.ui.theme.resolve_theme` defaults to dark when nothing tells).
    """
    return theme_for_panel(resolve_theme(requested).dark)


class TrayController(QtCore.QObject):
    """Owns the tray icons and keeps them in sync with the configuration and the samples."""

    def __init__(self, config: AppConfig, history: Any, actions: MenuActions,
                 icon_factory: Optional[Callable[[], Any]] = None,
                 renderer: Optional[IconRenderer] = None,
                 now: Optional[Callable[[], float]] = None,
                 alerts: Optional[Callable[[], Dict[str, str]]] = None,
                 parent: Optional["QtCore.QObject"] = None, hidden: bool = False) -> None:
        super().__init__(parent)
        self.config = config.copy()
        self.history = history
        self.actions = actions
        self._factory = icon_factory or default_icon_factory
        self.renderer = renderer or IconRenderer()
        self._now = now or time.time
        self._alerts = alerts or (lambda: {})
        self.icons: Dict[str, Any] = {}
        self._order: List[str] = []
        self.paused = False
        self.blink_on = True
        # True while a native panel applet draws the indicators (see systrail.ui.appletwatch):
        # the icons then stay created but hidden, so showing them again is instantaneous.
        # Set before the first icon is created: icons shown then hidden at once can stay as
        # frozen ghosts in the GNOME AppIndicator extension.
        self.hidden = bool(hidden)
        self.menu_builder = TrayMenuBuilder(actions)
        self.menu = self.menu_builder.build(self.config, self.paused)
        self._blink = QtCore.QTimer(self)
        self._blink.setInterval(BLINK_MS)
        self._blink.timeout.connect(self._toggle_blink)
        self.theme: Theme = icon_theme(self.config.theme)
        self._watch_desktop_theme()
        self.sync_icons()

    # -- theme ---------------------------------------------------------------------------------
    def _watch_desktop_theme(self) -> None:
        """Repaint when the desktop switches between light and dark (``auto`` theme).

        Qt >= 6.5 signals ``QStyleHints.colorSchemeChanged``; every version sends an
        ``ApplicationPaletteChange`` event to the application object.
        """
        app = QtCore.QCoreApplication.instance()
        if app is None:
            return
        hints = QtGui.QGuiApplication.styleHints() if isinstance(app, QtGui.QGuiApplication) \
            else None
        signal = getattr(hints, "colorSchemeChanged", None)
        if signal is not None:
            signal.connect(self._on_scheme_changed)     # bound method: dropped with self
        app.installEventFilter(self)

    def _on_scheme_changed(self, *_args: Any) -> None:
        self.on_theme_changed()

    def eventFilter(self, watched: Any, event: Any) -> bool:  # noqa: N802 - Qt API name
        try:
            if event.type() == QtCore.QEvent.Type.ApplicationPaletteChange \
                    and watched is QtCore.QCoreApplication.instance():
                QtCore.QTimer.singleShot(0, self.on_theme_changed)
        except (AttributeError, RuntimeError):     # during interpreter shutdown
            pass
        return False

    def on_theme_changed(self) -> bool:
        """Re-resolve the icon palette; repaint and return True when it changed."""
        theme = icon_theme(self.config.theme)
        if theme == self.theme:
            return False
        self.theme = theme
        self.refresh()
        return True

    # -- icons ---------------------------------------------------------------------------------
    def enabled_indicators(self) -> List[IndicatorConfig]:
        return [i for i in self.config.tray.indicators if i.enabled]

    def sync_icons(self) -> None:
        """Create/remove icons so that they match the enabled indicators, in order.

        Tray hosts place icons in creation order, so a reorder (not a mere removal) recreates
        every icon to keep the configured order.
        """
        wanted = [i.id for i in self.enabled_indicators()]
        if wanted == self._order:
            self.refresh()
            return
        removal_only = [i for i in self._order if i in wanted] == wanted
        if not removal_only:
            for ident in list(self._order):
                self._remove_icon(ident)
        else:
            for ident in [i for i in self._order if i not in wanted]:
                self._remove_icon(ident)
        for ident in wanted:
            if ident not in self.icons:
                self.icons[ident] = self._create_icon(ident)
        self._order = wanted
        self.refresh()

    def _create_icon(self, ident: str) -> Any:
        icon = self._factory()
        icon.setContextMenu(self.menu)
        try:
            icon.activated.connect(self._activated)
        except AttributeError:                 # fakes without signals
            pass
        if hasattr(icon, "setIcon"):
            # Qt refuses to show an icon-less tray item; a transparent placeholder is replaced
            # by the rendered panel in the refresh() that follows.
            blank = QtGui.QPixmap(16, 16)
            blank.fill(QtGui.QColor(0, 0, 0, 0))
            icon.setIcon(QtGui.QIcon(blank))
        if not self.hidden:
            icon.show()
        return icon

    def _remove_icon(self, ident: str) -> None:
        icon = self.icons.pop(ident, None)
        if icon is not None:
            icon.hide()
            if hasattr(icon, "setContextMenu"):
                icon.setContextMenu(None)
            if hasattr(icon, "deleteLater"):
                icon.deleteLater()
        if ident in self._order:
            self._order.remove(ident)

    def _activated(self, reason: Any) -> None:
        trigger = QtWidgets.QSystemTrayIcon.ActivationReason
        if reason == trigger.Trigger and self.config.tray.click_action == "curves":
            self.actions.open_curves(self._sender_geometry())
        elif reason in (trigger.Trigger, trigger.DoubleClick):
            self.actions.open_dashboard()
        elif reason == trigger.MiddleClick:
            self.actions.open_settings()

    def _sender_geometry(self) -> Optional["QtCore.QRect"]:
        """Geometry of the clicked tray icon when the tray host reports one (XEmbed)."""
        icon = self.sender()
        try:
            rect = icon.geometry() if icon is not None else None
        except (AttributeError, RuntimeError):
            return None
        return rect if rect is not None and rect.isValid() and not rect.isEmpty() else None

    # -- rendering -----------------------------------------------------------------------------
    def model_for(self, indicator: IndicatorConfig, now: float,
                  alert_keys: Optional[Dict[str, str]] = None) -> IconModel:
        tray = self.config.tray
        start = now - tray.window_s
        series = [build_series(self.history, self.config, key, start) for key in indicator.metrics]
        alert_keys = alert_keys or {}
        return IconModel(style=indicator.style, label=indicator.label, series=series,
                         size=tray.icon_size, window_s=tray.window_s, now=now,
                         show_value=indicator.show_value, show_threshold=tray.show_threshold,
                         alert=any(k in alert_keys for k in indicator.metrics),
                         blink_on=self.blink_on, paused=self.paused, theme=self.theme)

    def refresh(self, samples: Any = None) -> None:
        """Repaint every icon and tooltip (called at each poll and on blink ticks)."""
        now = self._now()
        alerts = dict(self._alerts())
        any_alert = False
        for indicator in self.enabled_indicators():
            icon = self.icons.get(indicator.id)
            if icon is None:
                continue
            try:
                model = self.model_for(indicator, now, alerts)
                any_alert = any_alert or model.alert
                icon.setIcon(QtGui.QIcon(self.renderer.render_pixmap(model)))
                icon.setToolTip(tooltip_text(indicator, model.series, model.window_s, alerts))
            except Exception:  # noqa: BLE001 - one bad indicator must not freeze the others
                log.exception("cannot render indicator %s", indicator.id)
        self._update_blink(any_alert)

    def _update_blink(self, any_alert: bool) -> None:
        if any_alert and self.config.tray.blink_on_alert and not self.paused:
            if not self._blink.isActive():
                self._blink.start()
        else:
            if self._blink.isActive():
                self._blink.stop()
            self.blink_on = True

    def _toggle_blink(self) -> None:
        self.blink_on = not self.blink_on
        self.refresh()

    # -- configuration and state -----------------------------------------------------------------
    def update_config(self, config: AppConfig) -> None:
        """Apply a new configuration live (indicators, styles, sizes, language)."""
        self.config = config.copy()
        self.theme = icon_theme(self.config.theme)
        self.rebuild_menu()
        self.sync_icons()

    def rebuild_menu(self) -> None:
        self.menu_builder.build(self.config, self.paused, self.menu)

    def set_hidden(self, hidden: bool) -> bool:
        """Hide (or show again) every tray icon; return True when the visibility changed.

        Used to avoid duplicates while a native panel applet shows the same indicators.
        """
        hidden = bool(hidden)
        if hidden == self.hidden:
            return False
        self.hidden = hidden
        for ident in self._order:
            icon = self.icons.get(ident)
            if icon is not None:
                (icon.hide if hidden else icon.show)()
        log.info("tray icons %s", "hidden (native panel applet active)" if hidden else "shown")
        return True

    def set_paused(self, paused: bool) -> None:
        self.paused = bool(paused)
        self.rebuild_menu()
        self.refresh()

    def show_message(self, title: str, body: str, urgency: str = "normal",
                     timeout_ms: int = 8000) -> bool:
        """Balloon message through the first tray icon (fallback notifier); False if none."""
        if not self._order or self.hidden:
            return False
        icon = self.icons[self._order[0]]
        kinds = QtWidgets.QSystemTrayIcon.MessageIcon
        kind = kinds.Critical if urgency == "critical" else kinds.Information
        icon.showMessage(title, body, kind, int(timeout_ms))
        return True

    def close(self) -> None:
        """Hide and delete every icon (shutdown)."""
        self._blink.stop()
        app = QtCore.QCoreApplication.instance()
        if app is not None:
            app.removeEventFilter(self)
        for ident in list(self._order):
            self._remove_icon(ident)
