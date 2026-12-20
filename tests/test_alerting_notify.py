"""Tests of systrail.alerting.notify (command lines, GVariant escaping, notifier selection)."""

from __future__ import annotations

import types

import pytest

from systrail.alerting.notify import (DBusNotifier, JeepneyNotifier, NotifySendNotifier,
                                      NullNotifier, create_notifier, gvariant_string,
                                      session_bus_available, urgency_level)
from systrail.collectors.base import FakeRunner
from systrail.config.schema import NotificationConfig
from systrail.errors import AlertError, CommandError

BUS_ENV = {"DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/1000/bus"}


@pytest.mark.parametrize("text, expected", [
    ("plain", "'plain'"),
    ("it's", r"'it\'s'"),
    ('say "hi"', "'say \"hi\"'"),
    ("back\\slash", r"'back\\slash'"),
    ("two\nlines", r"'two\nlines'"),
    ("tab\there\r", r"'tab\there\r'"),
    ("bell\x07", r"'bell\u0007'"),
    ("température 92 °C — 日本語", "'température 92 °C — 日本語'"),
    ("", "''"),
])
def test_gvariant_string_escaping(text, expected):
    assert gvariant_string(text) == expected


def test_gvariant_string_round_trip_with_glib():
    gi = pytest.importorskip("gi")
    try:
        gi.require_version("GLib", "2.0")
        from gi.repository import GLib
    except (ImportError, ValueError):
        pytest.skip("GLib introspection not available")
    for text in ["it's \\ \"x\"\n\tend\x01", "unicode ✓ 한국어", "'"]:
        assert GLib.Variant.parse(None, gvariant_string(text), None, None).get_string() == text


@pytest.mark.parametrize("name, level", [("low", 0), ("normal", 1), ("critical", 2), ("bad", 1)])
def test_urgency_level(name, level):
    assert urgency_level(name) == level


def test_gdbus_command_is_exact():
    notifier = DBusNotifier(FakeRunner())
    assert notifier.command("Title's", "Body\nline", "critical", 5000, "dialog-warning") == [
        "gdbus", "call", "--session", "--dest", "org.freedesktop.Notifications",
        "--object-path", "/org/freedesktop/Notifications",
        "--method", "org.freedesktop.Notifications.Notify",
        "'SysTrail'", "uint32 0", "'dialog-warning'", r"'Title\'s'", r"'Body\nline'",
        "@as []", "{'urgency': <byte 2>}", "int32 5000"]


def test_gdbus_notify_runs_command_and_wraps_errors():
    runner = FakeRunner({"gdbus": "(uint32 7,)\n"})
    DBusNotifier(runner).notify("t", "b")
    assert runner.calls[0][0] == "gdbus" and runner.calls[0][-1] == "int32 8000"
    failing = FakeRunner({"gdbus": CommandError("gdbus: exit status 1")})
    with pytest.raises(AlertError):
        DBusNotifier(failing).notify("t", "b")


def test_notify_send_command():
    notifier = NotifySendNotifier(FakeRunner())
    assert notifier.command("-title", "body", "low", 3000, "dialog-information") == [
        "notify-send", "-a", "SysTrail", "-u", "low", "-t", "3000", "-i", "dialog-information",
        "--", "-title", "body"]
    assert notifier.command("t", "b", "weird", 1, "") == [
        "notify-send", "-a", "SysTrail", "-u", "normal", "-t", "1", "--", "t", "b"]


def test_notify_send_errors_are_wrapped():
    with pytest.raises(AlertError):
        NotifySendNotifier(FakeRunner({"notify-send": CommandError("x")})).notify("t", "b")
    runner = FakeRunner({"notify-send": ""})
    NotifySendNotifier(runner).notify("t", "b", "critical")
    assert runner.calls[0][4] == "critical"


def test_session_bus_detection(tmp_path):
    assert session_bus_available(BUS_ENV)
    assert not session_bus_available({})
    assert not session_bus_available({"XDG_RUNTIME_DIR": str(tmp_path)})
    (tmp_path / "bus").write_text("")
    assert session_bus_available({"XDG_RUNTIME_DIR": str(tmp_path)})


class FakeJeepney:
    """Fake ``jeepney`` and ``jeepney.io.blocking`` modules recording the call."""

    def __init__(self, fail=None):
        self.calls = []
        self.fail = fail
        recorder = self

        class Connection:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def send_and_get_reply(self, message, timeout=None):
                if recorder.fail:
                    raise recorder.fail
                recorder.calls.append(("send", message, timeout))
                return types.SimpleNamespace(header=types.SimpleNamespace(message_type="ret"),
                                             body=(1,))

        self.jeepney = types.SimpleNamespace(
            DBusAddress=lambda path, bus_name, interface: ("addr", path, bus_name, interface),
            new_method_call=lambda addr, method, sig, body: ("msg", addr, method, sig, body),
            MessageType=types.SimpleNamespace(error="err"))
        self.blocking = types.SimpleNamespace(
            open_dbus_connection=lambda bus: (recorder.calls.append(("open", bus)), Connection())[1])

    def load(self, name):
        if name == "jeepney":
            return self.jeepney
        if name == "jeepney.io.blocking":
            return self.blocking
        raise ImportError(name)


def test_jeepney_notifier_builds_the_dbus_call():
    fake = FakeJeepney()
    JeepneyNotifier(module_loader=fake.load).notify("T", "B", "critical", 4000, "icon")
    assert fake.calls[0] == ("open", "SESSION")
    _, message, timeout = fake.calls[1]
    assert message[2:4] == ("Notify", "susssasa{sv}i")
    assert message[4] == ("SysTrail", 0, "icon", "T", "B", [], {"urgency": ("y", 2)}, 4000)
    assert message[1][1:] == ("/org/freedesktop/Notifications", "org.freedesktop.Notifications",
                              "org.freedesktop.Notifications")


def test_jeepney_failures_are_wrapped():
    fake = FakeJeepney(fail=ConnectionRefusedError("no bus"))
    with pytest.raises(AlertError, match="ConnectionRefusedError"):
        JeepneyNotifier(module_loader=fake.load).notify("T", "B")


def test_jeepney_probe():
    fake = FakeJeepney()
    assert JeepneyNotifier.probe(BUS_ENV, fake.load)
    assert not JeepneyNotifier.probe({}, fake.load)

    def missing(name):
        raise ImportError(name)

    assert not JeepneyNotifier.probe(BUS_ENV, missing)


def _missing(name):
    raise ImportError(name)


def test_create_notifier_chain():
    cfg = NotificationConfig()
    both = FakeRunner({"gdbus": "", "notify-send": ""})
    assert isinstance(create_notifier(cfg, both, BUS_ENV, module_loader=FakeJeepney().load),
                      JeepneyNotifier)
    assert isinstance(create_notifier(cfg, both, BUS_ENV, module_loader=_missing), DBusNotifier)
    assert isinstance(create_notifier(cfg, both, BUS_ENV, use_python_dbus=False), DBusNotifier)
    # No session bus: gdbus cannot work, notify-send may still find one by itself.
    assert isinstance(create_notifier(cfg, both, {}, module_loader=_missing), NotifySendNotifier)
    assert isinstance(create_notifier(cfg, FakeRunner({"notify-send": ""}), BUS_ENV,
                                      module_loader=_missing), NotifySendNotifier)
    assert isinstance(create_notifier(cfg, FakeRunner({}), BUS_ENV, module_loader=_missing),
                      NullNotifier)


def test_null_notifier_records():
    notifier = NullNotifier()
    notifier.notify("t", "b", "low", 1, "i")
    assert notifier.sent == [("t", "b", "low", 1, "i")]
