"""Desktop notifications (Freedesktop ``org.freedesktop.Notifications``).

Implementations, tried in this order by :func:`create_notifier` (Chain of Responsibility +
Factory, with a Null Object at the end):

1. :class:`JeepneyNotifier` - pure Python D-Bus client (``jeepney`` module), no child process;
2. :class:`DBusNotifier` - ``gdbus call --session ... Notify`` (GLib, present on every desktop);
3. :class:`NotifySendNotifier` - ``notify-send`` (libnotify-bin / libnotify);
4. :class:`NullNotifier` - does nothing, logs at debug level.

The Qt UI may add its own notifier (``QSystemTrayIcon.showMessage``) as a further fallback.
"""

from __future__ import annotations

import abc
import importlib
import logging
import os
from typing import Any, Callable, List, Mapping, Optional

from systrail import APP_NAME
from systrail.collectors.base import CommandRunner
from systrail.config.schema import NotificationConfig
from systrail.errors import AlertError, CommandError

log = logging.getLogger(__name__)

BUS_NAME = "org.freedesktop.Notifications"
OBJECT_PATH = "/org/freedesktop/Notifications"
INTERFACE = "org.freedesktop.Notifications"
URGENCY_LEVELS = {"low": 0, "normal": 1, "critical": 2}


def urgency_level(urgency: str) -> int:
    """Map an urgency name to the byte of the ``urgency`` hint (unknown -> normal)."""
    return URGENCY_LEVELS.get(urgency, 1)


def gvariant_string(text: str) -> str:
    """Quote ``text`` as a GVariant text-format string literal (``'...'``).

    Backslashes and single quotes are escaped, as well as control characters (``\\n``,
    ``\\t``... or ``\\uXXXX``), so that the argument parsed by ``gdbus`` is exactly ``text``.
    Non-ASCII characters are kept as UTF-8 (GVariant text format is UTF-8).
    """
    out = ["'"]
    for char in text:
        code = ord(char)
        if char == "\\":
            out.append("\\\\")
        elif char == "'":
            out.append("\\'")
        elif char == "\n":
            out.append("\\n")
        elif char == "\t":
            out.append("\\t")
        elif char == "\r":
            out.append("\\r")
        elif code < 0x20 or code == 0x7F:
            out.append(f"\\u{code:04x}")
        else:
            out.append(char)
    out.append("'")
    return "".join(out)


def session_bus_available(env: Optional[Mapping[str, str]] = None) -> bool:
    """True when a D-Bus session bus address is known (variable or ``$XDG_RUNTIME_DIR/bus``)."""
    env = env if env is not None else os.environ
    if env.get("DBUS_SESSION_BUS_ADDRESS"):
        return True
    runtime = env.get("XDG_RUNTIME_DIR", "")
    return bool(runtime) and os.path.exists(os.path.join(runtime, "bus"))


class Notifier(abc.ABC):
    """Shows a desktop notification (Strategy)."""

    name = "notifier"

    @abc.abstractmethod
    def notify(self, title: str, body: str, urgency: str = "normal", timeout_ms: int = 8000,
               icon: str = "") -> None:
        """Show a notification.

        Raises:
            AlertError: the notification could not be delivered.
        """


class NullNotifier(Notifier):
    """Null Object: used when no notification service is reachable."""

    name = "null"

    def __init__(self) -> None:
        self.sent: List[tuple] = []

    def notify(self, title: str, body: str, urgency: str = "normal", timeout_ms: int = 8000,
               icon: str = "") -> None:
        log.debug("notification dropped (no notifier): %s - %s", title, body)
        self.sent.append((title, body, urgency, timeout_ms, icon))


class DBusNotifier(Notifier):
    """Calls ``Notify`` through ``gdbus call --session`` (arguments in GVariant text format)."""

    name = "gdbus"

    def __init__(self, runner: Optional[CommandRunner] = None, app_name: str = APP_NAME) -> None:
        self.runner = runner or CommandRunner()
        self.app_name = app_name

    def command(self, title: str, body: str, urgency: str = "normal", timeout_ms: int = 8000,
                icon: str = "") -> List[str]:
        """Return the exact ``gdbus`` argument list for a notification."""
        return ["gdbus", "call", "--session", "--dest", BUS_NAME, "--object-path", OBJECT_PATH,
                "--method", f"{INTERFACE}.Notify",
                gvariant_string(self.app_name), "uint32 0", gvariant_string(icon),
                gvariant_string(title), gvariant_string(body), "@as []",
                "{'urgency': <byte %d>}" % urgency_level(urgency), "int32 %d" % int(timeout_ms)]

    @classmethod
    def probe(cls, runner: CommandRunner, env: Optional[Mapping[str, str]] = None) -> bool:
        """True when ``gdbus`` is installed and a session bus exists."""
        return runner.which("gdbus") is not None and session_bus_available(env)

    def notify(self, title: str, body: str, urgency: str = "normal", timeout_ms: int = 8000,
               icon: str = "") -> None:
        try:
            self.runner.run(self.command(title, body, urgency, timeout_ms, icon), timeout=5.0)
        except CommandError as exc:
            raise AlertError(f"notification failed: {exc}") from None


class NotifySendNotifier(Notifier):
    """Runs ``notify-send -a SysTrail -u <urgency> -t <ms> [-i icon] -- title body``."""

    name = "notify-send"

    def __init__(self, runner: Optional[CommandRunner] = None, app_name: str = APP_NAME) -> None:
        self.runner = runner or CommandRunner()
        self.app_name = app_name

    def command(self, title: str, body: str, urgency: str = "normal", timeout_ms: int = 8000,
                icon: str = "") -> List[str]:
        """Return the exact ``notify-send`` argument list (``--`` protects titles like ``-x``)."""
        if urgency not in URGENCY_LEVELS:
            urgency = "normal"
        args = ["notify-send", "-a", self.app_name, "-u", urgency, "-t", str(int(timeout_ms))]
        if icon:
            args += ["-i", icon]
        return args + ["--", title, body]

    @classmethod
    def probe(cls, runner: CommandRunner, env: Optional[Mapping[str, str]] = None) -> bool:
        """True when ``notify-send`` is installed."""
        return runner.which("notify-send") is not None

    def notify(self, title: str, body: str, urgency: str = "normal", timeout_ms: int = 8000,
               icon: str = "") -> None:
        try:
            self.runner.run(self.command(title, body, urgency, timeout_ms, icon), timeout=5.0)
        except CommandError as exc:
            raise AlertError(f"notification failed: {exc}") from None


class JeepneyNotifier(Notifier):
    """Calls ``Notify`` with the pure Python ``jeepney`` D-Bus library (no child process).

    Args:
        module_loader: Imports a module by name (tests inject fakes).
    """

    name = "jeepney"
    SIGNATURE = "susssasa{sv}i"

    def __init__(self, app_name: str = APP_NAME,
                 module_loader: Callable[[str], Any] = importlib.import_module) -> None:
        self.app_name = app_name
        self._load = module_loader

    @classmethod
    def probe(cls, env: Optional[Mapping[str, str]] = None,
              module_loader: Callable[[str], Any] = importlib.import_module) -> bool:
        """True when ``jeepney`` is importable and a session bus exists."""
        if not session_bus_available(env):
            return False
        try:
            module_loader("jeepney")
            module_loader("jeepney.io.blocking")
        except ImportError:
            return False
        return True

    def body(self, title: str, body: str, urgency: str, timeout_ms: int, icon: str) -> tuple:
        """D-Bus arguments of ``Notify`` matching :attr:`SIGNATURE`."""
        return (self.app_name, 0, icon, title, body, [],
                {"urgency": ("y", urgency_level(urgency))}, int(timeout_ms))

    def notify(self, title: str, body: str, urgency: str = "normal", timeout_ms: int = 8000,
               icon: str = "") -> None:
        try:
            jeepney = self._load("jeepney")
            blocking = self._load("jeepney.io.blocking")
            address = jeepney.DBusAddress(OBJECT_PATH, bus_name=BUS_NAME, interface=INTERFACE)
            message = jeepney.new_method_call(address, "Notify", self.SIGNATURE,
                                              self.body(title, body, urgency, timeout_ms, icon))
            with blocking.open_dbus_connection(bus="SESSION") as connection:
                reply = connection.send_and_get_reply(message, timeout=5.0)
            error_type = getattr(getattr(jeepney, "MessageType", None), "error", None)
            if error_type is not None and getattr(getattr(reply, "header", None),
                                                  "message_type", None) == error_type:
                raise AlertError(f"notification refused: {reply.body!r}")
        except AlertError:
            raise
        # jeepney raises many unrelated types (OSError, DBusErrorResponse, TimeoutError...).
        except Exception as exc:  # noqa: BLE001 - third-party library boundary
            raise AlertError(f"notification failed: {type(exc).__name__}: {exc}") from None


def create_notifier(cfg: Optional[NotificationConfig] = None,
                    runner: Optional[CommandRunner] = None,
                    env: Optional[Mapping[str, str]] = None, use_python_dbus: bool = True,
                    module_loader: Callable[[str], Any] = importlib.import_module) -> Notifier:
    """Return the first usable notifier (Factory + Chain of Responsibility).

    ``cfg`` is accepted for symmetry with the other factories; the enable switch, urgency and
    timeout are applied by the dispatcher at each call, not here.
    """
    runner = runner or CommandRunner()
    if use_python_dbus and JeepneyNotifier.probe(env, module_loader):
        return JeepneyNotifier(module_loader=module_loader)
    if DBusNotifier.probe(runner, env):
        return DBusNotifier(runner)
    if NotifySendNotifier.probe(runner, env):
        return NotifySendNotifier(runner)
    log.info("no desktop notification service found; notifications are disabled")
    return NullNotifier()
