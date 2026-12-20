"""Tests of systrail.ui.single (single-instance guard)."""

from __future__ import annotations

import os
import time

from ui_helpers import process_events, require_qt

require_qt()

import pytest  # noqa: E402

from systrail.ui.single import SingleInstance, send_command, server_name  # noqa: E402
from ui_helpers import qapp  # noqa: E402,F401

pytestmark = pytest.mark.usefixtures("qapp")


def unique_name():
    return server_name(f"-test-{os.getpid()}-{time.time_ns()}")


def wait_for(predicate, timeout=3.0):
    deadline = time.time() + timeout
    while not predicate() and time.time() < deadline:
        process_events()
        time.sleep(0.01)
    return predicate()


def test_server_name_is_per_user():
    assert server_name() == f"systrail-{os.getuid()}"


def test_no_instance_means_send_fails():
    assert send_command("dashboard", unique_name(), 200) is False


def test_first_acquires_second_is_refused_and_commands_arrive():
    name = unique_name()
    received = []
    first = SingleInstance(received.append, name)
    assert first.acquire()
    second = SingleInstance(lambda c: None, name)
    assert second.acquire() is False
    assert send_command("settings", name, 1000)
    assert wait_for(lambda: received == ["settings"])
    first.release()


def test_unknown_commands_ignored():
    name = unique_name()
    received = []
    guard = SingleInstance(received.append, name)
    guard.acquire()
    send_command("rm -rf /", name, 1000)
    send_command("logs", name, 1000)
    assert wait_for(lambda: received == ["logs"])
    guard.release()


def test_reload_config_command_is_accepted():
    name = unique_name()
    received = []
    guard = SingleInstance(received.append, name)
    guard.acquire()
    assert send_command("reload-config", name, 1000)
    assert wait_for(lambda: received == ["reload-config"])
    guard.release()


def test_qt_free_client_reaches_the_qt_server():
    """The command line's socket client (no Qt) speaks the QLocalServer protocol."""
    from systrail.ui import ipc

    name = unique_name()
    received = []
    guard = SingleInstance(received.append, name)
    assert guard.acquire()
    assert ipc.send_command("reload-config", name)
    assert wait_for(lambda: received == ["reload-config"])
    guard.release()
    assert ipc.send_command("reload-config", name, timeout_s=0.2) is False
