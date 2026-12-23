"""Composition root of the tray application.

:func:`run_tray` builds the ``QApplication``, enforces a single instance, wires the back end
(collectors, :class:`~systrail.core.engine.MonitorEngine`, alerting, log follower, state file)
to the front end (tray icons, windows) through the event bus and the Qt bridge, and runs the
event loop until *Quit*, SIGINT or SIGTERM.

Data flow at each poll (engine thread -> GUI thread)::

    MonitorEngine.poll_once -> bus SAMPLES -> AlertPipeline (thresholds -> bus ALERT, dispatcher)
                                           -> StateFileWriter (applets)
                                           -> QtBridge.samples (queued) -> TrayController.refresh
                                                                       -> DashboardWindow.refresh

Configuration changes (settings dialog, menu toggles, dashboard edits) are saved through the
``ConfigStore``; its listener publishes ``Topic.CONFIG`` and :meth:`SysTrailApp.apply_config`
reconfigures everything live. Changes made by another process (``systrail config set``, a text
editor) are picked up by :class:`~systrail.ui.configwatch.ConfigWatcher` and by the
``reload-config`` single-instance command: :meth:`SysTrailApp.reload_config` re-reads the file
and applies it when its content differs from the configuration last applied (the tray's own
saves are therefore ignored). The module stays thin: the work is delegated to
:class:`~systrail.ui.tray.TrayController`, :class:`WindowManager` and
:class:`~systrail.ui.services.Services`.
"""

from __future__ import annotations

import logging
import os
import signal
import sys
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from systrail import APP_COPYRIGHT, APP_ID, APP_LICENSE, APP_NAME, APP_URL, __version__
from systrail.config.schema import AppConfig, DashboardConfig
from systrail.core.bus import EventBus, Topic
from systrail.core.engine import MonitorEngine
from systrail.core.history import History
from systrail.errors import SysTrailError
from systrail.i18n import set_language, tr, translator
from systrail.ui.alertstate import AlertTracker
from systrail.ui.appletwatch import NativeAppletWatcher, icons_visible_at_start
from systrail.ui.bridge import QtBridge
from systrail.ui.configwatch import ConfigWatcher
from systrail.ui.qt import QtCore, QtGui, QtWidgets, Signal, binding_info, exec_
from systrail.ui.qt_i18n import install_qt_translator
from systrail.ui.services import AlertPipeline, Services
from systrail.ui.statefile import StateFileWriter
from systrail.ui.tray import MenuActions, TrayController

log = logging.getLogger(__name__)
Qt = QtCore.Qt

RESOURCES = Path(__file__).resolve().parent.parent / "resources"
TRAY_WAIT_S = 30


def app_icon() -> "QtGui.QIcon":
    """The application icon (SVG, with a rendered fallback when the SVG plugin is missing)."""
    icon = QtGui.QIcon(str(RESOURCES / "systrail.svg"))
    if icon.isNull() or not icon.availableSizes() and icon.pixmap(64, 64).isNull():
        from systrail.ui.render import IconModel, IconRenderer
        from systrail.ui.series import Series
        from systrail.core.model import Unit
        pts = [(float(i), 40 + 30 * ((i * 7) % 5) / 4) for i in range(12)]
        model = IconModel("graph", "", [Series("x", "", "#3b82f6", Unit.PERCENT, pts,
                                               maximum=100)], size=64, window_s=11, now=11,
                          show_value=False)
        icon = QtGui.QIcon(IconRenderer().render_pixmap(model))
    return icon


def tray_hint(env: Optional[Dict[str, str]] = None) -> str:
    """Desktop-specific advice when no system tray is available."""
    env = env if env is not None else dict(os.environ)
    desktop = env.get("XDG_CURRENT_DESKTOP", "").lower()
    if "gnome" in desktop or "ubuntu" in desktop:
        return tr("GNOME has no system tray by default: install and enable the "
                  "'AppIndicator and KStatusNotifierItem Support' extension "
                  "(gnome-shell-extension-appindicator), or the SysTrail GNOME extension.")
    if "lxde" in desktop:
        return tr("Add the 'System Tray' plugin to an LXDE panel.")
    if "xfce" in desktop:
        return tr("Add the 'Status Tray Plugin' (or 'Notification Area') to an XFCE panel.")
    if "kde" in desktop:
        return tr("Enable 'Status and Notifications' in the Plasma system tray settings.")
    return tr("Start a panel providing a system tray (StatusNotifierItem or XEmbed).")


class QtNotifier(QtCore.QObject):
    """Notifier fallback using tray balloon messages (when no D-Bus notification service).

    ``notify`` is called from the alert dispatcher's worker thread; the queued signal moves the
    call to the GUI thread where the tray icon may be used.
    """

    requested = Signal(str, str, str, int)
    available = True

    def __init__(self, tray: Optional[TrayController] = None,
                 parent: Optional["QtCore.QObject"] = None) -> None:
        super().__init__(parent)
        self.tray = tray
        self.requested.connect(self._show)

    def notify(self, title: str, body: str, urgency: str = "normal", timeout_ms: int = 8000,
               icon: str = "") -> None:
        self.requested.emit(title, body, urgency, int(timeout_ms))

    def _show(self, title: str, body: str, urgency: str, timeout_ms: int) -> None:
        if self.tray is not None:
            self.tray.show_message(title, body, urgency, timeout_ms)


class WindowManager:
    """Creates the windows lazily and keeps one instance of each."""

    def __init__(self, app: "SysTrailApp") -> None:
        self.app = app
        self.dashboard: Any = None
        self.inventory: Any = None
        self.logs: Any = None
        self.settings: Any = None
        self.curves: Any = None

    @staticmethod
    def _raise(window: Any) -> None:
        window.show()
        window.setWindowState(window.windowState() & ~Qt.WindowState.WindowMinimized)
        window.raise_()
        window.activateWindow()

    def open_dashboard(self) -> None:
        if self.dashboard is None:
            from systrail.ui.dashboard import DashboardWindow
            a = self.app
            self.dashboard = DashboardWindow(a.config, a.history, now=a.clock_time,
                                             alert_keys=a.tracker.keys,
                                             on_change=a.save_dashboard, on_about=a.about)
            self.dashboard.setWindowIcon(app_icon())
        self._raise(self.dashboard)
        self.dashboard.refresh(force=True)

    def _curves_popup(self) -> Any:
        if self.curves is None:
            from systrail.ui.popup import CurvesPopup
            a = self.app
            self.curves = CurvesPopup(a.config, a.history, now=a.clock_time,
                                      available=a.available_keys)
            self.curves.dashboard_requested.connect(self.open_dashboard)
            self.curves.settings_requested.connect(self.open_settings)
        return self.curves

    def open_curves(self, anchor: Any = None) -> None:
        """Toggle the tray "metric curves" popup (next to the tray icon or the cursor)."""
        self._curves_popup().toggle_at(anchor)

    def open_inventory(self) -> None:
        if self.inventory is None:
            from systrail.ui.inventory_view import InventoryWindow
            self.inventory = InventoryWindow(self.app.config)
            self.inventory.setWindowIcon(app_icon())
            self.inventory.refresh()
        self._raise(self.inventory)

    def open_logs(self) -> None:
        if self.logs is None:
            from systrail.ui.log_view import LogWindow
            self.logs = LogWindow(self.app.config, on_first_show=self.app.start_logs)
            self.logs.setWindowIcon(app_icon())
        self._raise(self.logs)

    def open_settings(self) -> None:
        if self.settings is not None and self.settings.isVisible():
            self._raise(self.settings)
            return
        from systrail.ui.settings import SettingsDialog
        a = self.app
        self.settings = SettingsDialog(a.config, on_apply=a.store.save, on_test=a.test_alert,
                                       tts_engines=a.services.tts_engines,
                                       unavailable=a.unavailable)
        self.settings.setWindowIcon(app_icon())
        self.settings.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.settings.finished.connect(self._settings_closed)
        self._raise(self.settings)

    def _settings_closed(self, _result: int) -> None:
        self.settings = None

    def open(self, name: str) -> None:
        {"dashboard": self.open_dashboard, "curves": self.open_curves,
         "inventory": self.open_inventory,
         "logs": self.open_logs, "settings": self.open_settings}.get(name, self.open_dashboard)()

    def apply_config(self, config: AppConfig) -> None:
        for window in (self.dashboard, self.inventory, self.logs, self.curves):
            if window is not None:
                window.apply_config(config)

    def refresh(self, samples: Any = None) -> None:
        if self.dashboard is not None:
            self.dashboard.refresh(samples)
        if self.curves is not None:
            self.curves.refresh(samples)

    def close_all(self) -> None:
        for window in (self.dashboard, self.inventory, self.logs, self.settings, self.curves):
            if window is not None:
                window.close()


class SysTrailApp(QtCore.QObject):
    """Owns every long-lived object of the tray application.

    Args:
        store: Configuration repository (:class:`~systrail.config.store.ConfigStore`).
        qapp: The ``QApplication``.
        services: Back-end factory (fakes in tests).
        icon_factory: Tray icon factory (fakes in tests).
        state_writer: State file writer for the desktop applets.
        language: Session language override (``systrail --lang xx run``); takes precedence
            over ``config.language`` until the tray quits and is never saved.
        watch_config: Watch the configuration file for external changes.
    """

    def __init__(self, store: Any, qapp: "QtWidgets.QApplication",
                 services: Optional[Services] = None, icon_factory: Any = None,
                 state_writer: Optional[StateFileWriter] = None,
                 parent: Optional["QtCore.QObject"] = None,
                 language: Optional[str] = None, watch_config: bool = True) -> None:
        super().__init__(parent)
        self.store = store
        self.qapp = qapp
        self.services = services or Services()
        self.config: AppConfig = store.load()
        self._applied = self.config.to_dict()          # last configuration applied (reloads)
        self.language_override = language or None
        self.language = set_language(self.language_override or self.config.language)
        install_qt_translator(self.qapp, self.language)
        self.bus = EventBus()
        self.history = History(self.config.history_size)
        collectors, self.unavailable = self.services.build_collectors()
        self.engine = MonitorEngine(collectors, self.bus, self.history,
                                    interval_s=self.config.interval_s)
        self.engine.set_active_keys(self.config.needed_keys())
        self.tracker = AlertTracker()
        self.notifier = QtNotifier()
        alert_engine, dispatcher = self.services.create_alerting(self.config, self.notifier)
        self.alerts = AlertPipeline(self.bus, alert_engine, dispatcher, self.tracker)
        self.state_writer = state_writer or StateFileWriter()
        self.state_writer.enabled = self.config.state_file
        self.bus.subscribe(Topic.SAMPLES, self._write_state)
        self.bridge = QtBridge(self.bus, self)
        self.windows = WindowManager(self)
        actions = MenuActions(open_dashboard=self.windows.open_dashboard,
                              open_inventory=self.windows.open_inventory,
                              open_logs=self.windows.open_logs,
                              open_settings=self.windows.open_settings,
                              open_curves=self.windows.open_curves,
                              toggle_indicator=self.toggle_indicator,
                              toggle_pause=self.toggle_pause, about=self.about,
                              quit=self.qapp.quit)
        # Native panel applet heartbeat (applet.json next to state.json): hide duplicates, from
        # the very first icon on.
        heartbeat = self.state_writer.path.with_name("applet.json")
        self.tray = TrayController(self.config, self.history, actions, icon_factory=icon_factory,
                                   alerts=self.alert_messages, parent=self,
                                   hidden=not icons_visible_at_start(self.config, heartbeat))
        self.notifier.tray = self.tray
        self.applet_watcher = NativeAppletWatcher(
            self.tray, lambda: self.config, heartbeat, parent=self)
        self.log_follower: Any = None
        self.bridge.samples.connect(self.tray.refresh)
        self.bridge.samples.connect(self.windows.refresh)
        self.bridge.config.connect(self.apply_config)
        self.bridge.log_record.connect(self._log_record)
        self.bridge.status.connect(self._status)
        self.store.add_listener(lambda cfg: self.bus.publish(Topic.CONFIG, cfg))
        self._alert_tests: List[threading.Thread] = []
        self.config_watcher: Optional[ConfigWatcher] = None
        if watch_config and getattr(store, "path", None) is not None:
            self.config_watcher = ConfigWatcher(store.path, self.reload_config, parent=self)
            self.config_watcher.start()
        for warning in self.config.warnings:
            log.warning("configuration: %s", warning)

    # -- helpers used by the windows -----------------------------------------------------------
    def clock_time(self) -> float:
        import time
        return time.time()

    def alert_messages(self) -> Dict[str, str]:
        return {a.key: a.message for a in self.tracker.active()}

    # -- lifecycle -----------------------------------------------------------------------------
    def start(self) -> None:
        self.engine.start()
        self.applet_watcher.start()
        if not QtWidgets.QSystemTrayIcon.isSystemTrayAvailable():
            self._waited = 0
            self._tray_timer = QtCore.QTimer(self)
            self._tray_timer.setInterval(1000)
            self._tray_timer.timeout.connect(self._wait_for_tray)
            self._tray_timer.start()

    def _wait_for_tray(self) -> None:
        """Wait for a tray host started after us (login race), then explain and fall back."""
        self._waited += 1
        if QtWidgets.QSystemTrayIcon.isSystemTrayAvailable():
            self._tray_timer.stop()
            self.tray.close()
            self.tray.sync_icons()
            return
        if self._waited < TRAY_WAIT_S:
            return
        self._tray_timer.stop()
        log.warning("no system tray available")
        QtWidgets.QMessageBox.warning(
            None, APP_NAME, tr("No system tray was found on this desktop.") + "\n\n"
            + tray_hint() + "\n\n" + tr("The dashboard window opens instead; close it and use "
                                        "'systrail dashboard' to reopen it."))
        self.windows.open_dashboard()

    def shutdown(self) -> None:
        """Stop threads and remove the state file (idempotent)."""
        log.info("shutting down")
        if self.config_watcher is not None:
            self.config_watcher.stop()
        self.engine.stop()
        if self.log_follower is not None:
            try:
                self.log_follower.stop()
            except Exception:  # noqa: BLE001 - shutdown must complete
                log.exception("cannot stop the log follower")
            self.log_follower = None
        self.alerts.close()
        for thread in list(self._alert_tests):
            thread.join(2.0)                          # let a test beep/voice finish
        self.bridge.close()
        self.applet_watcher.stop()
        self.tray.close()
        self.windows.close_all()
        self.state_writer.remove()

    # -- engine-thread handlers ----------------------------------------------------------------
    def _write_state(self, samples: Any) -> None:
        config = self.config                              # atomic reference read
        if config.state_file:
            self.state_writer.write(config, samples, self.tracker.active(), self.language,
                                    history=self.history)

    # -- configuration -------------------------------------------------------------------------
    def apply_config(self, config: AppConfig) -> None:
        """Reconfigure everything live after a save (GUI thread)."""
        old = self.config
        self.config = config.copy()
        self._applied = self.config.to_dict()
        try:
            self.engine.set_interval(config.interval_s)
        except ValueError as exc:
            log.warning("%s", exc)
        self.engine.set_active_keys(config.needed_keys())
        if config.history_size != self.history.size:
            self.history.resize(config.history_size)
        self.alerts.update_config(config)
        self.state_writer.enabled = config.state_file
        if not config.state_file:
            self.state_writer.remove()
        if config.language != old.language and not self.language_override:
            self.language = set_language(config.language)
            install_qt_translator(self.qapp, self.language)
        self.tray.update_config(config)
        self.applet_watcher.check()
        self.windows.apply_config(config)
        if config.logs != old.logs and self.log_follower is not None:
            self.restart_logs()

    def reload_config(self) -> bool:
        """Re-read the configuration file and apply it if it changed (external edits).

        Called by the file watcher and by the ``reload-config`` single-instance command. The
        file content is compared with the configuration last applied, so the tray's own saves
        (already applied) and no-op rewrites do nothing. A file that is missing or not valid
        JSON is ignored: the running configuration stays in place until the file is valid.

        Returns:
            True when a new configuration was applied.
        """
        loader = getattr(self.store, "load_existing", None)
        try:
            config = loader() if loader is not None else self.store.load()
        except SysTrailError as exc:
            log.warning("cannot reload the configuration: %s", exc)
            return False
        if config is None or config.to_dict() == self._applied:
            return False
        log.info("configuration changed on disk: applying it")
        self.apply_config(config)
        return True

    def available_keys(self) -> list:
        """Metric keys this machine can produce (unavailable collectors excluded)."""
        return [k for k in self.config.needed_keys() if k not in self.unavailable]

    def handle_command(self, command: str) -> None:
        """Run a command received from another ``systrail`` process (single instance)."""
        if command == "reload-config":
            self.reload_config()
        else:
            self.windows.open(command)

    def save(self, config: AppConfig) -> None:
        try:
            self.store.save(config)
        except SysTrailError as exc:
            log.error("cannot save the configuration: %s", exc)
            self.tray.show_message(APP_NAME, tr("Cannot save the configuration: {error}",
                                                error=str(exc)), "critical")

    def save_dashboard(self, dashboard: DashboardConfig) -> None:
        config = self.config.copy()
        config.dashboard = dashboard
        self.save(config)

    def toggle_indicator(self, ident: str, enabled: bool) -> None:
        config = self.config.copy()
        for indicator in config.tray.indicators:
            if indicator.id == ident:
                indicator.enabled = bool(enabled)
        self.save(config)

    def toggle_pause(self) -> None:
        if self.tray.paused:
            self.engine.start()
            self.tray.set_paused(False)
        else:
            self.engine.stop()
            self.tray.set_paused(True)

    def test_alert(self, action: str, config: AppConfig) -> Optional[threading.Thread]:
        """Settings "Test" buttons: run one output with the edited (maybe unsaved) settings.

        A dedicated, synchronous dispatcher is built from ``config`` (the dialog's current
        values) and run in a short-lived worker thread, then closed when the action has
        completed. The live dispatcher is never touched, so the test cannot use stale settings
        nor speak through a speaker that a configuration restore has closed.

        Returns:
            The worker thread (tests join it), or ``None`` when ``action`` is unknown.
        """
        if action not in ("notify", "beep", "voice"):
            log.warning("unknown alert test action %r", action)
            return None
        dispatcher = self.services.create_test_dispatcher(config.copy(), self.notifier)

        def work() -> None:
            try:
                dispatcher.test(action)
            except Exception:  # noqa: BLE001 - isolation boundary: a test never breaks the tray
                log.exception("alert test %s failed", action)
            finally:
                try:
                    dispatcher.close()
                except Exception:  # noqa: BLE001 - same boundary
                    log.exception("cannot close the test dispatcher")
                try:
                    self._alert_tests.remove(thread)
                except ValueError:
                    pass

        thread = threading.Thread(target=work, name=f"systrail-test-{action}", daemon=True)
        self._alert_tests.append(thread)
        thread.start()
        return thread

    # -- logs ----------------------------------------------------------------------------------
    def start_logs(self) -> None:
        if self.log_follower is not None:
            return
        self.log_follower = self.services.create_log_follower(
            self.config, on_record=lambda r: self.bus.publish(Topic.LOG, r),
            on_error=self._log_error)
        if self.log_follower is not None:
            self.log_follower.start()

    def restart_logs(self) -> None:
        if self.log_follower is not None:
            self.log_follower.stop()
            self.log_follower = None
        self.start_logs()

    def _log_error(self, source: str, message: str) -> None:
        from systrail.core.engine import StatusEvent
        self.bus.publish(Topic.STATUS, StatusEvent(f"log:{source}", False, message))

    def _log_record(self, record: Any) -> None:
        if self.windows.logs is not None:
            self.windows.logs.add_record(record)

    def _status(self, event: Any) -> None:
        component = str(getattr(event, "component", ""))
        if component.startswith("log:") and self.windows.logs is not None and not event.ok:
            self.windows.logs.add_problem(component[4:], event.message)

    # -- about ---------------------------------------------------------------------------------
    def diagnostics(self) -> List[str]:
        """Lines describing degraded components (About box, ``doctor``-like)."""
        lines = [f"{name}: {message}" for name, message in sorted(self.engine.failing().items())]
        reasons: Dict[str, List[str]] = {}
        for key, reason in sorted(self.unavailable.items()):
            reasons.setdefault(reason, []).append(key)
        lines.extend(f"{', '.join(keys)}: {reason}" for reason, keys in reasons.items())
        return lines

    def about_text(self) -> str:
        """Rich text of the About box: version, license, repository, paths and diagnostics."""
        details = self.diagnostics()
        summary = tr("Linux system tray monitor: live metrics, thresholds and alerts, "
                     "hardware inventory, kernel and system logs.")
        text = (f"<h3>{APP_NAME} {__version__}</h3><p>{summary}</p>"
                f"<p>{binding_info()} · Python {sys.version.split()[0]}<br>"
                f"{tr('Configuration')}: {self.store.path}<br>"
                f"{tr('State file')}: {self.state_writer.path}</p>"
                f"<p>{tr('License')}: {APP_LICENSE}<br>{APP_COPYRIGHT}<br>"
                f"{tr('Git repository')}: <a href=\"{APP_URL}\">{APP_URL}</a></p>")
        if details:
            from html import escape
            text += (f"<p><b>{tr('Diagnostics')}</b><br>"
                     + "<br>".join(escape(line) for line in details[:12]) + "</p>")
        return text

    def about(self) -> None:
        QtWidgets.QMessageBox.about(None, tr("About {app}", app=APP_NAME), self.about_text())


def _install_signal_handlers(qapp: "QtWidgets.QApplication") -> "QtCore.QTimer":
    """Quit cleanly on SIGINT/SIGTERM.

    Python runs signal handlers only when the interpreter gets control; a periodic no-op timer
    gives it that chance while Qt's C++ event loop is running.
    """
    def handler(signum: int, _frame: Any) -> None:
        log.info("signal %d received, quitting", signum)
        qapp.quit()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, handler)
        except (ValueError, OSError):            # not in the main thread
            pass
    timer = QtCore.QTimer()
    timer.setInterval(300)
    timer.timeout.connect(lambda: None)
    timer.start()
    return timer


def run_tray(store: Any, argv: Optional[Sequence[str]] = None,
             open_window: Optional[str] = None, language: Optional[str] = None) -> int:
    """Run the tray application until it quits; return the process exit code.

    ``open_window`` (``dashboard``, ``settings``, ``inventory``, ``logs``) opens a window at
    start-up; when another instance runs, the request is forwarded to it and 0 is returned.
    ``language`` overrides ``config.language`` for this session only (``--lang``).
    """
    from systrail.ui.single import SingleInstance, send_command

    qapp = QtWidgets.QApplication.instance() or QtWidgets.QApplication(
        list(argv) if argv is not None else sys.argv[:1])
    qapp.setQuitOnLastWindowClosed(False)
    qapp.setApplicationName(APP_ID)
    qapp.setApplicationDisplayName(APP_NAME)
    qapp.setApplicationVersion(__version__)
    if hasattr(qapp, "setDesktopFileName"):
        qapp.setDesktopFileName(APP_ID)
    qapp.setWindowIcon(app_icon())

    holder: Dict[str, Any] = {}
    guard = SingleInstance(lambda command: holder["app"].handle_command(command))
    if not guard.acquire():
        send_command(open_window or "dashboard")
        log.info("%s is already running: request forwarded", APP_NAME)
        return 0
    try:
        app = SysTrailApp(store, qapp, language=language)
    except SysTrailError as exc:
        log.error("%s", exc)
        QtWidgets.QMessageBox.critical(None, APP_NAME, str(exc))
        guard.release()
        return 1
    holder["app"] = app
    translator().on_change(lambda _code: app.tray.rebuild_menu())
    timer = _install_signal_handlers(qapp)
    app.start()
    if open_window:
        QtCore.QTimer.singleShot(0, lambda: app.windows.open(open_window))
    try:
        code = exec_(qapp)
    finally:
        timer.stop()
        app.shutdown()
        guard.release()
    return int(code or 0)
