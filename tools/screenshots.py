#!/usr/bin/env python3
"""Generate the documentation screenshots of the SysTrail user interface (offscreen).

The windows are the real SysTrail widgets, fed with synthetic but realistic data, so the
screenshots can be regenerated on any machine (no tray host, no display, no specific hardware)
and never reveal information about the machine that builds the documentation:

* a :class:`~systrail.core.history.History` filled with 15 minutes of plausible signals (CPU
  bursts, slowly growing memory, disk and network bursts, temperatures following the load...);
* a temporary configuration (``XDG_CONFIG_HOME`` points to a temporary directory, nothing is
  read from or written to the user's configuration);
* the hardware/OS inventory of a fixture tree of the test suite (``tests/fixtures/inventory``)
  with a fake command runner;
* hand-written kernel log and syslog records;
* a scripted run of the terminal setup wizard (``wizard.png`` is a capture of its real output
  drawn as a terminal window).

Output (``docs/assets/screenshots/`` by default)::

    tray.png  tray-styles.png  dashboard.png  dashboard-light.png
    settings.png  settings-general.png  settings-tray.png  settings-alerts.png  settings-logs.png
    logs.png  inventory.png  wizard.png

Usage::

    .venv/bin/python tools/screenshots.py [--output DIR] [--scale 2]

Exit codes: 0 success, 1 no Qt binding, 2 usage error.
SPDX-License-Identifier: MIT
"""

from __future__ import annotations

import argparse
import math
import os
import random
import sys
import tempfile
from pathlib import Path
from typing import Callable, Dict, List

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# Isolate everything from the user's session before SysTrail or Qt is imported.
_TMP = tempfile.mkdtemp(prefix="systrail-shots-")
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["XDG_CONFIG_HOME"] = os.path.join(_TMP, "config")
os.environ["XDG_RUNTIME_DIR"] = os.path.join(_TMP, "run")
os.environ["XDG_DATA_HOME"] = os.path.join(_TMP, "data")
os.environ.pop("GTK_THEME", None)
os.makedirs(os.environ["XDG_RUNTIME_DIR"], mode=0o700, exist_ok=True)

NOW = 1_797_754_800.0          # fixed instant: reproducible images
STEP = 2.0                     # polling interval of the synthetic history
POINTS = 450                   # 15 minutes of history
HOSTNAME = "workstation"


# --------------------------------------------------------------------------------------------
# Synthetic signals
# --------------------------------------------------------------------------------------------

def _smooth_noise(seed: int, count: int, inertia: float = 0.85) -> List[float]:
    """Correlated noise in [-1, 1] (first-order low-pass filtered white noise)."""
    rng = random.Random(seed)
    value, out = 0.0, []
    for _ in range(count):
        value = inertia * value + (1 - inertia) * rng.uniform(-1, 1) * 3
        out.append(max(-1.0, min(1.0, value)))
    return out


def _bursts(seed: int, count: int, rate: float, length: int) -> List[float]:
    """0/1 activity pattern with random bursts of about ``length`` samples."""
    rng = random.Random(seed)
    out, left = [], 0
    for _ in range(count):
        if left == 0 and rng.random() < rate:
            left = rng.randint(length // 2, length * 2)
        out.append(1.0 if left else 0.0)
        left = max(0, left - 1)
    return out


def signals(count: int) -> Dict[str, List[float]]:
    """Plausible values of every catalog metric over ``count`` polls."""
    t = list(range(count))
    load = _bursts(1, count, 0.02, 25)
    noise = _smooth_noise(2, count)
    cpu = [min(100.0, 8 + 6 * (1 + noise[i]) + 62 * load[i] * (0.8 + 0.2 * math.sin(i / 3)))
           for i in t]
    iowait = [max(0.0, 1.5 + 2.5 * _smooth_noise(3, count)[i] + 6 * _bursts(4, count, 0.01, 10)[i])
              for i in t]
    mem = [41 + 12 * (i / count) + 3 * load[i] + 1.5 * noise[i] for i in t]
    disk_r = [max(0.0, 2e5 + 3e5 * _smooth_noise(5, count)[i]
                  + 9.5e7 * _bursts(6, count, 0.015, 8)[i]) for i in t]
    disk_w = [max(0.0, 6e5 + 5e5 * _smooth_noise(7, count)[i]
                  + 4.2e7 * _bursts(8, count, 0.02, 6)[i]) for i in t]
    net_rx = [max(0.0, 3e4 + 2e4 * _smooth_noise(9, count)[i]
                  + 1.1e7 * _bursts(10, count, 0.012, 18)[i]) for i in t]
    net_tx = [max(0.0, 1.5e4 + 1e4 * _smooth_noise(11, count)[i]
                  + 2.2e6 * _bursts(12, count, 0.01, 12)[i]) for i in t]
    gpu = [max(0.0, min(100.0, 4 + 3 * _smooth_noise(13, count)[i]
                        + 78 * _bursts(14, count, 0.008, 40)[i])) for i in t]
    # Temperatures follow the load with thermal inertia.
    cpu_temp, gpu_temp, temp_c, temp_g = [], [], 45.0, 38.0
    for i in t:
        temp_c += (42 + 0.48 * cpu[i] - temp_c) * 0.08
        temp_g += (36 + 0.45 * gpu[i] - temp_g) * 0.05
        cpu_temp.append(temp_c)
        gpu_temp.append(temp_g)
    power_cpu = [6 + 0.9 * cpu[i] for i in t]
    power_gpu = [9 + 1.6 * gpu[i] for i in t]
    total = [power_cpu[i] + power_gpu[i] + 22 for i in t]
    energy, acc = [], 0.0
    for i in t:
        acc += total[i] * STEP / 3600.0
        energy.append(acc)
    values: Dict[str, List[float]] = {
        "cpu.usage": cpu, "cpu.iowait": iowait,
        "cpu.steal": [0.0] * count,
        "cpu.frequency": [1800 + 28 * cpu[i] for i in t],
        "cpu.temperature": cpu_temp,
        "cpu.load1": [0.6 + 7.5 * sum(load[max(0, i - 30):i + 1]) / 31 for i in t],
        "cpu.load5": [0.8 + 5.0 * sum(load[max(0, i - 150):i + 1]) / 151 for i in t],
        "cpu.load15": [1.0 + 3.5 * sum(load[max(0, i - 450):i + 1]) / 451 for i in t],
        "cpu.throttling": [0.0] * count,
        "cpu.context_switches": [4000 + 90 * cpu[i] for i in t],
        "cpu.interrupts": [2500 + 50 * cpu[i] for i in t],
        "gpu.usage": gpu, "gpu.memory": [22 + 0.3 * gpu[i] for i in t],
        "gpu.temperature": gpu_temp, "gpu.power": power_gpu,
        "memory.usage": mem,
        "memory.available": [(100 - m) / 100 * 32 * 1024 ** 3 for m in mem],
        "memory.swap": [3.0 + 0.002 * i for i in t],
        "memory.dirty": [max(0.0, 4e6 + 2e7 * _bursts(8, count, 0.02, 6)[i]) for i in t],
        "disk.read": disk_r, "disk.write": disk_w,
        "disk.iops": [(disk_r[i] + disk_w[i]) / 65536 for i in t],
        "disk.busy": [min(100.0, (disk_r[i] + disk_w[i]) / 1.6e6) for i in t],
        "network.rx": net_rx, "network.tx": net_tx,
        "network.errors": [0.0] * count,
        "network.connections": [38 + 6 * _smooth_noise(15, count)[i] for i in t],
        "filesystem.usage": [71.4 + 0.001 * i for i in t],
        "filesystem.inodes": [23.0] * count,
        "pressure.cpu": [max(0.0, 0.3 * cpu[i] - 8) for i in t],
        "pressure.memory": [0.0] * count,
        "pressure.io": [max(0.0, iowait[i] * 1.4) for i in t],
        "sensors.temperature": [max(cpu_temp[i], gpu_temp[i]) + 2 for i in t],
        "sensors.disk_temperature": [39 + 4 * (disk_w[i] > 1e7) + 0.002 * i for i in t],
        "sensors.fan": [900 + 18 * cpu_temp[i] for i in t],
        "power.battery": [100.0] * count,
        "power.draw": [0.0] * count,
        "power.cpu": power_cpu,
        "power.platform": [0.0] * count,
        "power.total": total,
        "power.energy": energy,
        "system.processes": [412 + 3 * load[i] for i in t],
        "system.threads": [1890 + 40 * load[i] for i in t],
        "system.zombies": [0.0] * count,
        "system.file_descriptors": [1.2] * count,
        "system.uptime": [86400 * 2 + 3600 * 5 + STEP * i for i in t],
    }
    return values


#: Breakdowns attached to the last sample (tooltips, bar gauges, legends).
DETAILS: Dict[str, Dict[str, float]] = {
    "filesystem.usage": {"/": 71.4, "/home": 58.2, "/boot/efi": 9.6, "/srv/data": 83.1},
    "filesystem.inodes": {"/": 23.0, "/home": 4.1, "/boot/efi": 0.0, "/srv/data": 1.2},
    "network.rx": {"enp5s0": 1.1e7, "wlp4s0": 0.0},
    "disk.read": {"nvme0n1": 9.0e7, "sda": 5.0e6},
}


def make_history():
    from systrail.core.history import History
    from systrail.core.model import Sample

    values = signals(POINTS)
    history = History(900)
    for i in range(POINTS):
        stamp = NOW - (POINTS - 1 - i) * STEP
        last = i == POINTS - 1
        history.add_poll({key: Sample(key, float(series[i]), stamp,
                                      DETAILS.get(key, {}) if last else {})
                          for key, series in values.items()})
    return history


# --------------------------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------------------------

def grab(widget, path: Path, width: int, height: int) -> None:
    """Show ``widget`` offscreen at ``width`` x ``height`` and save it as PNG."""
    from systrail.ui.qt import QtWidgets
    widget.resize(width, height)
    widget.show()
    for _ in range(6):
        QtWidgets.QApplication.processEvents()
    image = widget.grab().toImage()
    if not image.save(str(path)):
        raise SystemExit(f"cannot write {path}")
    print(f"  {path.relative_to(ROOT) if path.is_relative_to(ROOT) else path} "
          f"({image.width()}x{image.height()})")


def base_config():
    from systrail.config.schema import AppConfig
    config = AppConfig()
    config.language = "en"
    config.theme = "dark"
    config.interval_s = STEP
    # Thresholds that make the screenshots tell a story: a CPU alert line, a temperature line.
    config.metric("cpu.usage").threshold.value = 85.0
    config.metric("cpu.load5").enabled = True
    config.metric("cpu.load15").enabled = True
    config.metric("cpu.iowait").enabled = True
    return config


def tray_strip(history, config, path: Path, scale: int) -> None:
    """Default indicators as they appear in a dark panel, plus alert and paused variants."""
    from systrail.ui.qt import QtCore, QtGui
    from systrail.ui.render import IconModel, IconRenderer
    from systrail.ui.series import build_series
    from systrail.ui.theme import DARK

    renderer = IconRenderer()
    size = 64
    icons = []
    for indicator in config.tray.indicators:
        series = [build_series(history, config, key, NOW - config.tray.window_s)
                  for key in indicator.metrics]
        icons.append(renderer.render(IconModel(indicator.style, indicator.label, series, size,
                                               config.tray.window_s, NOW, theme=DARK)))
    cpu = [build_series(history, config, "cpu.usage", NOW - 60)]
    cpu[0].points = [(t, min(100.0, v + 45)) for t, v in cpu[0].points]
    icons.append(renderer.render(IconModel("graph", "CPU", cpu, size, 60, NOW, alert=True)))
    icons.append(renderer.render(IconModel("graph", "RAM",
                                           [build_series(history, config, "memory.usage",
                                                         NOW - 60)], size, 60, NOW,
                                           paused=True)))
    gap, margin = 10, 14
    width = margin * 2 + len(icons) * size + (len(icons) - 1) * gap
    height = size + margin * 2
    image = QtGui.QImage(width * scale, height * scale, QtGui.QImage.Format.Format_ARGB32)
    image.fill(QtGui.QColor("#202124"))
    painter = QtGui.QPainter(image)
    painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform, True)
    for index, icon in enumerate(icons):
        x = margin + index * (size + gap)
        painter.drawImage(QtCore.QRectF(x * scale, margin * scale, size * scale, size * scale),
                          icon)
    painter.end()
    image.save(str(path))
    print(f"  {path.relative_to(ROOT)} ({image.width()}x{image.height()})")


def styles_strip(history, config, path: Path, scale: int) -> None:
    """The four icon styles (graph, bar, gauge, text) for one and two series, dark and light."""
    from systrail.ui.qt import QtCore, QtGui
    from systrail.ui.render import IconModel, IconRenderer
    from systrail.ui.series import build_series
    from systrail.ui.theme import DARK, LIGHT

    renderer = IconRenderer()
    size, gap, margin = 64, 10, 14
    rows = []
    for theme, background in ((DARK, "#202124"), (LIGHT, "#e8eaed")):
        row = []
        for style in ("graph", "bar", "gauge", "text"):
            for keys, label in ((["cpu.usage"], "CPU"), (["network.rx", "network.tx"], "NET")):
                if style == "gauge" and len(keys) == 2:
                    keys, label = ["cpu.temperature"], "TMP"
                series = [build_series(history, config, key, NOW - 60) for key in keys]
                row.append(renderer.render(IconModel(style, label, series, size, 60, NOW,
                                                     theme=theme)))
        rows.append((background, row))
    columns = len(rows[0][1])
    width = margin * 2 + columns * size + (columns - 1) * gap
    height = len(rows) * (size + margin * 2)
    image = QtGui.QImage(width * scale, height * scale, QtGui.QImage.Format.Format_ARGB32)
    painter = QtGui.QPainter(image)
    painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform, True)
    for r, (background, icons) in enumerate(rows):
        top = r * (size + margin * 2)
        painter.fillRect(QtCore.QRectF(0, top * scale, width * scale, (size + margin * 2) * scale),
                         QtGui.QColor(background))
        for c, icon in enumerate(icons):
            x = margin + c * (size + gap)
            painter.drawImage(QtCore.QRectF(x * scale, (top + margin) * scale, size * scale,
                                            size * scale), icon)
    painter.end()
    image.save(str(path))
    print(f"  {path.relative_to(ROOT)} ({image.width()}x{image.height()})")


def applet_strip(history, config, path: Path, scale: int) -> None:
    """Live mini panels of the native panel applets, drawn by ``systrail render-panel``.

    The state document is built from the screenshot history (CPU above its threshold, so one
    panel shows the red alert border) and rendered at ``scale`` times the GNOME 42 top bar
    height (26 px panels inside a 32 px bar).
    """
    import json
    import time
    from systrail import cli
    from systrail.ui.alertstate import ActiveAlert
    from systrail.ui.statefile import build_state

    samples = {key: history.latest(key) for key in history.keys()}
    alerts = [ActiveAlert("cpu.temperature", "CPU temperature is high", 88, 85, NOW)]
    cfg = config.copy()
    cfg.metric("cpu.temperature").threshold.enabled = True
    cfg.metric("cpu.temperature").threshold.value = 85.0
    doc = build_state(cfg, samples, alerts, "en", NOW, history=history)
    doc["timestamp"] = time.time()                 # fresh: not greyed
    with tempfile.TemporaryDirectory() as tmp:
        state = Path(tmp) / "state.json"
        state.write_text(json.dumps(doc), encoding="utf-8")
        code = cli.main(["render-panel", "--state", str(state), "--output", str(path),
                         "--width", str(cfg.tray.applet_width * scale),
                         "--height", str(26 * scale)])
    if code != 0:
        raise RuntimeError(f"render-panel failed with exit code {code}")


def fixture_inventory():
    """Inventory of a test fixture machine (no information about the build host)."""
    from systrail.collectors.base import FakeRunner, SysFS
    from systrail.inventory import collect_inventory

    class Uname:
        sysname, nodename, release = "Linux", HOSTNAME, "6.8.0-49-generic"
        version, machine = "#49-Ubuntu SMP PREEMPT_DYNAMIC", "x86_64"

    class Statvfs:
        f_blocks, f_bfree, f_bavail, f_frsize, f_bsize = 244_190_646, 70_000_000, 57_000_000, 4096, 4096
        f_files, f_ffree = 15_269_888, 11_800_000

    env = {"XDG_CURRENT_DESKTOP": "ubuntu:GNOME", "XDG_SESSION_TYPE": "wayland",
           "HOME": "/home/user"}
    fixture = ROOT / "tests" / "fixtures" / "inventory" / "dell-precision"
    return collect_inventory(SysFS(str(fixture)), FakeRunner({}), env,
                             uname=lambda: Uname(), statvfs=lambda _path: Statvfs())


def log_records() -> List[object]:
    from systrail.logs.model import LogRecord
    lines = [
        (0, "kernel", 6, "kernel", "Linux version 6.8.0-49-generic (buildd@lcy02-amd64-103)", None),
        (1, "kernel", 6, "kernel", "nvme nvme0: 16/0/0 default/read/poll queues", None),
        (2, "kernel", 4, "kernel", "ACPI Warning: SystemIO range 0x0000000000000B00-0x0000000000000B08 conflicts with OpRegion", None),
        (5, "syslog", 6, "systemd", "Started session-2.scope - Session 2 of User alice.", 1),
        (6, "syslog", 5, "gdm-password]", "gkr-pam: unlocked login keyring", 2214),
        (9, "syslog", 6, "NetworkManager", "<info>  [1797754600.1234] device (enp5s0): state change: ip-config -> ip-check", 1032),
        (12, "kernel", 6, "kernel", "e1000e 0000:00:1f.6 enp5s0: NIC Link is Up 1000 Mbps Full Duplex, Flow Control: Rx/Tx", None),
        (15, "syslog", 6, "systemd-resolved", "enp5s0: Bus client set DNS server list to: 192.168.1.1", 811),
        (21, "syslog", 4, "pulseaudio", "W: [pulseaudio] module-alsa-card.c: Failed to find a working profile.", 2290),
        (26, "syslog", 6, "systemd", "Starting packagekit.service - PackageKit Daemon...", 1),
        (27, "syslog", 6, "PackageKit", "daemon start", 4051),
        (31, "syslog", 3, "systemd", "fwupd-refresh.service: Main process exited, code=exited, status=1/FAILURE", 1),
        (32, "syslog", 4, "systemd", "fwupd-refresh.service: Failed with result 'exit-code'.", 1),
        (40, "kernel", 4, "kernel", "usb 3-2: device descriptor read/64, error -71", None),
        (41, "kernel", 6, "kernel", "usb 3-2: new high-speed USB device number 7 using xhci_hcd", None),
        (42, "kernel", 6, "kernel", "usb-storage 3-2:1.0: USB Mass Storage device detected", None),
        (43, "kernel", 5, "kernel", "sd 6:0:0:0: [sdb] 62521344 512-byte logical blocks: (32.0 GB/29.8 GiB)", None),
        (44, "syslog", 6, "udisksd", "Mounted /dev/sdb1 at /media/alice/USB on behalf of uid 1000", 1290),
        (52, "syslog", 6, "systrail", "collector energy: RAPL energy counters readable by root only", 5120),
        (58, "kernel", 3, "kernel", "nvidia-modeset: ERROR: GPU:0: Idling display engine timed out: 0x0000c67d", None),
        (61, "syslog", 6, "CRON", "(root) CMD (command -v debian-sa1 > /dev/null && debian-sa1 1 1)", 6123),
        (66, "kernel", 4, "kernel", "CPU3: Core temperature above threshold, cpu clock throttled (total events = 1)", None),
        (66, "kernel", 6, "kernel", "CPU3: Core temperature/speed normal", None),
        (72, "syslog", 6, "gnome-shell", "Window manager warning: Overwriting existing binding of keysym 31 with keysym 31", 2401),
        (80, "syslog", 2, "kernel", "Out of memory: Killed process 7781 (stress-ng) total-vm:9876543kB", None),
        (81, "syslog", 6, "systemd", "user@1000.service: A process of this unit has been killed by the OOM killer.", 1),
    ]
    base = NOW - 90
    return [LogRecord(base + dt, src, prio, ident, msg, pid, HOSTNAME)
            for dt, src, prio, ident, msg, pid in lines]


def wizard_capture(path: Path) -> None:
    """Run the terminal wizard with scripted answers and draw its output as a terminal."""
    from systrail.config.schema import AppConfig
    from systrail.ui.qt import QtCore, QtGui
    from systrail.wizard import FallbackPlatform, Wizard

    answers = iter(["", "cpu,memory,disk,network,temperature,power", "", "orange"])
    lines: List[str] = ["$ systrail wizard"]

    def ask(prompt: str) -> str:
        answer = next(answers, "")
        lines.append(prompt + answer)
        return answer

    platform = FallbackPlatform(distro_name="Ubuntu 24.04.1 LTS", desktop="gnome",
                                session_type="wayland")
    Wizard(AppConfig(), platform, ask, lines.append).run()
    lines.append("Configuration saved: /home/user/.config/systrail/config.json")
    # Keep the screenshot readable: show the default indicators, elide the single metrics.
    shown: List[str] = []
    skipped = 0
    for line in lines:
        if line.startswith("  [ ] ") and not line.startswith("  [ ]  8."):
            skipped += 1
            continue
        if line.startswith("  [ ]  8."):
            shown.append(line)
            continue
        if skipped:
            shown.append(f"  ... {skipped} more single metrics ...")
            skipped = 0
        shown.append(line)
    font = QtGui.QFont("DejaVu Sans Mono")
    font.setStyleHint(QtGui.QFont.StyleHint.Monospace)
    font.setPixelSize(15)
    metrics = QtGui.QFontMetrics(font)
    line_h = metrics.height() + 2
    width = max(metrics.horizontalAdvance(line) for line in shown) + 48
    height = line_h * len(shown) + 64
    image = QtGui.QImage(width, height, QtGui.QImage.Format.Format_ARGB32)
    image.fill(QtGui.QColor("#1e1f22"))
    painter = QtGui.QPainter(image)
    painter.setRenderHint(QtGui.QPainter.RenderHint.TextAntialiasing, True)
    painter.fillRect(QtCore.QRectF(0, 0, width, 30), QtGui.QColor("#2b2d31"))
    for i, color in enumerate(("#ff5f57", "#febc2e", "#28c840")):
        painter.setBrush(QtGui.QColor(color))
        painter.setPen(QtCore.Qt.PenStyle.NoPen)
        painter.drawEllipse(QtCore.QPointF(18 + i * 20, 15), 6, 6)
    painter.setPen(QtGui.QColor("#c8ccd4"))
    painter.drawText(QtCore.QRectF(0, 0, width, 30), QtCore.Qt.AlignmentFlag.AlignCenter,
                     "Terminal")
    painter.setFont(font)
    y = 30 + 16 + metrics.ascent()
    for line in shown:
        color = "#e6e6e6"
        if line.startswith("[") and "/5]" in line[:6]:
            color = "#5794f2"
        elif line.startswith("$"):
            color = "#73bf69"
        elif line.startswith("  [x]"):
            color = "#fade2a"
        painter.setPen(QtGui.QColor(color))
        painter.drawText(24, y, line)
        y += line_h
    painter.end()
    image.save(str(path))
    print(f"  {path.relative_to(ROOT)} ({image.width()}x{image.height()})")


# --------------------------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------------------------

def main(argv: List[str] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output", type=Path, default=ROOT / "docs" / "assets" / "screenshots")
    parser.add_argument("--scale", type=int, default=2, help="zoom factor of the icon strips")
    args = parser.parse_args(argv)
    out: Path = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)

    try:
        from systrail.ui.qt import QtWidgets, binding_info
    except Exception as exc:  # noqa: BLE001 - QtUnavailableError: explain and stop
        print(f"error: {exc}", file=sys.stderr)
        return 1
    import socket
    socket.gethostname = lambda: HOSTNAME          # the dashboard title shows the host name

    from systrail.i18n import set_language
    set_language("en")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([sys.argv[0]])
    app.setStyle("Fusion")
    from systrail.ui.qt import QtCore
    QtCore.QLocale.setDefault(QtCore.QLocale(QtCore.QLocale.Language.English,
                                             QtCore.QLocale.Country.UnitedStates))
    print(f"Qt binding: {binding_info()} — writing to {out}")

    history = make_history()
    config = base_config()

    tray_strip(history, config, out / "tray.png", args.scale)
    styles_strip(history, config, out / "tray-styles.png", args.scale)
    applet_strip(history, config, out / "applet-curves.png", args.scale)

    from systrail.ui.dashboard import DashboardWindow
    alerts: Callable[[], List[str]] = lambda: ["cpu.usage"]  # noqa: E731
    for theme, name in (("dark", "dashboard.png"), ("light", "dashboard-light.png")):
        cfg = config.copy()
        cfg.theme = theme
        window = DashboardWindow(cfg, history, now=lambda: NOW, alert_keys=alerts)
        grab(window, out / name, 1400, 1330)
        window.close()

    from systrail.ui.settings import SettingsDialog
    unavailable = {"power.cpu": "RAPL energy counters are readable by root only; run the "
                                "installer option --rapl-access to grant read access",
                   "power.battery": "not supported by this hardware or kernel",
                   "power.draw": "not supported by this hardware or kernel"}
    dialog = SettingsDialog(config, tts_engines=lambda: ["piper", "espeak"],
                            unavailable=unavailable)
    for index, name in ((1, "settings.png"), (0, "settings-general.png"),
                        (2, "settings-tray.png"), (3, "settings-alerts.png"),
                        (4, "settings-logs.png")):
        dialog.tabs.setCurrentIndex(index)
        grab(dialog, out / name, 1400 if index == 1 else 1000, 760 if index == 1 else 700)
    dialog.close()

    from systrail.ui.log_view import LogWindow
    logs = LogWindow(config)
    logs.add_problem("file:/var/log/syslog", "Cannot read /var/log/syslog. Add yourself to the "
                                             "adm or systemd-journal group to read the system log")
    for record in log_records():
        logs.add_record(record)
    logs.model.flush()
    view = logs.findChild(QtWidgets.QTableView)
    if view is not None:
        for column in range(5):
            view.resizeColumnToContents(column)
    grab(logs, out / "logs.png", 1240, 640)
    logs.close()

    from systrail.ui.inventory_view import InventoryWindow
    root = fixture_inventory()
    inventory = InventoryWindow(config, collector=lambda: root)
    inventory.set_root(root)
    tree = inventory.findChild(QtWidgets.QTreeWidget)
    if tree is not None:
        tree.collapseAll()
        for i in range(tree.topLevelItemCount()):
            top = tree.topLevelItem(i)
            top.setExpanded(True)
            for j in range(top.childCount()):
                section = top.child(j)
                section.setExpanded(section.text(0) in ("Operating system", "Processor"))
    grab(inventory, out / "inventory.png", 1000, 760)
    inventory.close()

    wizard_capture(out / "wizard.png")
    return 0


if __name__ == "__main__":
    sys.exit(main())
