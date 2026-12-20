"""Tests of systrail.ui.ipc (Qt-free single-instance client)."""

from __future__ import annotations

import os
import socket
import sys
import threading

import pytest

from systrail.ui import ipc


def test_server_name_is_per_user():
    assert ipc.server_name() == f"systrail-{os.getuid()}"
    assert ipc.server_name("-x") == f"systrail-{os.getuid()}-x"


def test_socket_path_follows_tmpdir_like_qt():
    assert ipc.socket_path("n", env={}) == "/tmp/n"
    assert ipc.socket_path("n", env={"TMPDIR": ""}) == "/tmp/n"
    assert ipc.socket_path("n", env={"TMPDIR": "/run/user/1000/"}) == "/run/user/1000/n"
    assert ipc.socket_path("/abs/sock", env={"TMPDIR": "/x"}) == "/abs/sock"
    assert ipc.socket_path(env={}) == f"/tmp/systrail-{os.getuid()}"


def test_commands_include_reload_config():
    assert "reload-config" in ipc.COMMANDS and "dashboard" in ipc.COMMANDS


def test_unknown_command_is_rejected():
    with pytest.raises(ValueError):
        ipc.send_command("rm -rf /")


def test_no_instance_returns_false(tmp_path):
    assert ipc.send_command("reload-config", str(tmp_path / "missing.sock"),
                            timeout_s=0.2) is False


def test_stale_socket_file_returns_false(tmp_path):
    path = tmp_path / "stale.sock"
    path.write_text("")                                  # not a socket at all
    assert ipc.send_command("ping", str(path), timeout_s=0.2) is False


def test_sends_one_line_to_a_listening_socket(tmp_path):
    path = str(tmp_path / "s.sock")
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(path)
    server.listen(1)
    received = []

    def serve():
        conn, _ = server.accept()
        with conn:
            chunks = []
            while True:
                data = conn.recv(64)
                if not data:
                    break
                chunks.append(data)
            received.append(b"".join(chunks))

    thread = threading.Thread(target=serve)
    thread.start()
    try:
        assert ipc.send_command("reload-config", path, timeout_s=2.0)
        thread.join(3.0)
    finally:
        server.close()
    assert received == [b"reload-config\n"]


def test_module_does_not_import_qt():
    import subprocess
    code = ("import sys, systrail.ui.ipc; "
            "bad = [m for m in sys.modules if m.split('.')[0] in "
            "('PySide6', 'PyQt6', 'PyQt5') or m == 'systrail.ui.qt']; print(bad)")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                         check=True, cwd=os.path.dirname(os.path.dirname(__file__)))
    assert out.stdout.strip() == "[]"
