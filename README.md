# SysTrail

**A professional Linux system tray monitor.** SysTrail draws live mini graphs of your system
metrics directly in the system tray, opens a Grafana-like dashboard, maps the hardware and the
operating system, follows the kernel log and syslog in real time, and raises threshold alerts as
desktop notifications, soft beeps or synthesized speech (Piper, Kokoro or espeak-ng).

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue)
![Platform: Linux](https://img.shields.io/badge/platform-Linux-lightgrey)

---

## Table of contents

- [Features](#features)
- [Screenshots](#screenshots)
- [Supported platforms](#supported-platforms)
- [Quick start](#quick-start)
- [Installation](#installation)
- [Starting SysTrail](#starting-systrail)
- [Uninstallation](#uninstallation)
- [Configuration](#configuration)
- [Command-line usage](#command-line-usage)
- [Text-to-speech setup](#text-to-speech-setup)
- [Temperature and power monitoring](#temperature-and-power-monitoring)
- [Desktop applets](#desktop-applets)
- [Development](#development)
- [Architecture documentation](#architecture-documentation)
- [License](#license)

## Features

- **Metrics in the tray itself**: each tray icon is a live mini panel (time series with area
  fill, level bar, gauge or value), one or two series per icon (disk read/write, network in/out,
  CPU/GPU temperature), with the threshold line and blinking on alert.
- **Live curves in the desktop panel**: the GNOME Shell extension (GNOME 40 to 49), the KDE
  Plasma 6 widget and the XFCE genmon script draw one wide mini panel per indicator (curve,
  threshold, value, alert border) directly in the panel, and the duplicate tray icons hide
  themselves while the applet runs (`tray.native_applet`).
- **46 metrics** in 10 families, each one individually enabled or disabled, with its own color
  and threshold:

  | Family | Metrics |
  |---|---|
  | CPU | usage, I/O wait, steal, frequency, temperature, load 1/5/15, throttling, context switches, interrupts |
  | GPU | usage, memory, temperature, power (NVIDIA, AMD, Intel) |
  | Memory | usage, available, swap, dirty pages |
  | Disk I/O | read, write, IOPS, busy time |
  | Network | in, out, errors and drops, TCP connections |
  | Filesystems | usage and inode usage of the fullest local filesystem |
  | Pressure (PSI) | CPU, memory, I/O stall time |
  | Sensors | highest temperature, drive temperature, fan speed |
  | Power | battery level, battery draw, CPU package power (RAPL), platform power, total power, energy |
  | System | processes, threads, zombies, open files, uptime |

- **Grafana-like dashboard**: grid of time series, gauges, stat and bar gauge panels,
  configurable at any time from the settings dialog (changes apply live, no restart);
  organized in tabs (overview, CPU and memory, storage and network, temperature and power,
  system; editable); responsive: columns adapt to the window width.
- **Metric curves in the tray** (optional): a popup with one sparkline per metric, opened from
  the tray menu, a left click or `systrail curves`.
- **Hardware and OS map**: CPU, memory, motherboard/BIOS, GPUs, disks, network interfaces,
  USB/PCI devices, distribution, kernel, desktop and display server; export as text, JSON,
  Markdown or HTML.
- **Real-time logs**: kernel log and syslog from journald, `/var/log/{syslog,messages,kern.log}`
  or `/dev/kmsg`, with priority filtering.
- **Threshold alerts** per metric (above/below, duration, hysteresis, cooldown, custom message),
  each with its own outputs:
  - desktop notification with a message,
  - soft beep (sine tone with fade in/out, can be disabled),
  - voice with **Kokoro** or **Piper** neural TTS (offline), espeak-ng as a fallback.
- **11 languages**: English (default), Français, Deutsch, Nederlands, Español, Português,
  Bahasa Indonesia, 繁體中文, 日本語, Русский, 한국어.
- **Robust**: standard library only for collection, typed and validated configuration, atomic
  writes, graceful degradation when a sensor or tool is missing, hundreds of unit tests.

## Screenshots

### SysTrail

The dashboard, with its tabs and live panels:

![SysTrail dashboard](docs/assets/screenshots/dashboard.png)

The tray indicators:

![Tray indicators](docs/assets/screenshots/tray.png)

### Configurator

The settings dialog, *Metrics* page: enabled metrics, colors, thresholds and alert outputs:

![Settings dialog, metrics page](docs/assets/screenshots/settings.png)

### Other views

| View | File |
|---|---|
| Dashboard, light theme | [`dashboard-light.png`](docs/assets/screenshots/dashboard-light.png) |
| Metric curves popup (tray) | [`curves-popup.png`](docs/assets/screenshots/curves-popup.png) |
| Settings: general, tray, alerts, logs | [`settings-general.png`](docs/assets/screenshots/settings-general.png), [`settings-tray.png`](docs/assets/screenshots/settings-tray.png), [`settings-alerts.png`](docs/assets/screenshots/settings-alerts.png), [`settings-logs.png`](docs/assets/screenshots/settings-logs.png) |
| Hardware and OS inventory | [`inventory.png`](docs/assets/screenshots/inventory.png) |
| Kernel log and syslog viewer | [`logs.png`](docs/assets/screenshots/logs.png) |
| Setup wizard (terminal) | [`wizard.png`](docs/assets/screenshots/wizard.png) |

Except for the curves popup, `tools/screenshots.py` generates these images with sample data.

## Supported platforms

### Distributions

| Distribution | Versions tested | Package manager | Qt binding installed |
|---|---|---|---|
| Debian | 12, 13 | apt | `python3-pyqt5` (12), `python3-pyside6.*` (13+) |
| Ubuntu (and derivatives: Pop!_OS, Zorin, elementary) | 22.04, 24.04 | apt | `python3-pyqt5` (22.04), `python3-pyside6.*` (24.04+) |
| Linux Mint | 21, 22 | apt | `python3-pyqt5` (21), `python3-pyside6.*` (22+) |
| Fedora | 39, 40, 41 | dnf | `python3-pyside6` |
| RHEL, Rocky Linux, AlmaLinux, CentOS Stream | 8, 9 | dnf (+ EPEL) | `python3-qt5` from EPEL, or PySide6 from PyPI |
| Gentoo | rolling | emerge | `dev-python/pyqt5` |

Other distributions work with a manual installation (`pip install .` and a Qt binding); the
installer accepts `--distro ID` to treat a compatible distribution as a supported one.

### Desktop environments

| Desktop | Tray icons | Extra applet installed by `install.sh` |
|---|---|---|
| GNOME 40+ | via the AppIndicator extension (installed and enabled) | GNOME Shell extension `systrail@systrail.local` (ES modules for 45-49, legacy for 40-44) |
| KDE Plasma 6 | native (StatusNotifierItem) | Plasma widget `org.systrail.monitor` |
| KDE Plasma 5 | native (StatusNotifierItem) | none: the widget needs Plasma 6, the installer skips it with a message |
| XFCE 4.16+ | native | Generic Monitor (genmon) script `systrail-genmon` |
| LXDE | native (lxpanel system tray) | none needed |
| Cinnamon, MATE, LXQt, Budgie | native | none |

### Display servers

| Display server | Status |
|---|---|
| X11 (Xorg) | supported (XEmbed and StatusNotifierItem trays) |
| Wayland (GNOME/Mutter, KWin, wlroots with a SNI tray such as Waybar) | supported (StatusNotifierItem) |
| XWayland | supported |

## Quick start

```bash
git clone <repository-url> systrail-linux
cd systrail-linux
./install.sh            # detects your system, asks a few questions, installs and starts SysTrail
```

Unattended installation with your own indicators and colors:

```bash
./install.sh --non-interactive --no-voices \
    --metrics cpu,memory,network,temperature,power \
    --colors cpu=#3b82f6,memory=orange,temperature=red
```

## Installation

`install.sh` performs, in order (every step can be skipped, see `./install.sh --help`):

0. **Default language**: the very first question lists the 11 languages by their native names
   (answer with a number or a code; the default comes from your locale). Every later message,
   the yes/no hints (`[Y/n]`, `[O/n]` in French, `[J/n]` in German, `[S/n]` in Spanish...) and the accepted answers
   (`y`, `yes`, `o`, `oui`, `j`, `ja`...) follow that language. `--language CODE`, `--yes` and
   `--non-interactive` skip the question. `uninstall.sh` speaks the language saved in
   `~/.config/systrail/config.json` (or your locale, or `--language CODE`).
1. **Detection** of the distribution (`/etc/os-release` `ID` and `ID_LIKE`), the desktop
   environment (`XDG_CURRENT_DESKTOP`) and the display server (`XDG_SESSION_TYPE`), with a
   summary. Unsupported distributions are refused politely (override with `--distro`).
2. **Distribution packages** (listed first, installed with `sudo` after confirmation): Python 3
   and venv, a Qt binding, libnotify tools, audio players, espeak-ng, pciutils, usbutils,
   iproute2, the disk tools (baobab, ncdu, bleachbit), and the desktop-specific package (AppIndicator extension on GNOME, genmon plugin on
   XFCE). On RHEL-like systems, EPEL can be enabled (CRB/PowerTools too) or Qt is taken from
   PyPI. Only packages that were *not* installed before are recorded for the uninstaller.
3. **Sensor access** (optional, default *no*): read access to the RAPL energy counters for the
   CPU power metrics, and the `drivetemp` module for SATA drive temperatures (see
   [Temperature and power monitoring](#temperature-and-power-monitoring)).
4. **Application** in user space: virtual environment `~/.local/share/systrail/venv` built with
   the distribution interpreter `/usr/bin/python3` (never a Linuxbrew/pyenv/conda `python3`
   found first in `PATH`; override with `--python PATH` or `SYSTRAIL_PYTHON`; a venv built by
   another interpreter is rebuilt), `--system-site-packages` so the distribution's Qt is used,
   `pip install -U pip "setuptools>=61" wheel`, `pip install` of the project, then checks: Qt
   really works (`QtGui`/`QtWidgets` imported and an offscreen `QApplication` created; the
   missing system libraries are named otherwise; PySide6-Essentials from PyPI as a fallback),
   `import systrail, systrail.cli` and the installed version. Then `~/.local/bin/systrail`, the
   launcher `~/.local/bin/systrail-start`, the application menu entry, icon and manual page.
5. **Desktop applet** for the detected desktop (see [Desktop applets](#desktop-applets)). On
   GNOME the extension matching `gnome-shell --version` is copied and verified (✓/✗:
   `metadata.json`, uuid, `extension.js`, your GNOME version listed), then *Enable the SysTrail
   GNOME extension (live curves in the top bar)? [Y/n]* (`--gnome-extension=yes|no`). A fresh
   copy is enabled through `gsettings` (recorded and reverted by `uninstall.sh`; you are asked
   before allowing user extensions if they are disabled), its state is checked (`ACTIVE`, or the
   journal command to run on `ERROR`/`OUT OF DATE`) and, once SysTrail runs, its heartbeat
   proves that it draws the curves. On Wayland it becomes active at the next login. When the
   extension cannot run, the tray icons stay. On KDE the Plasma widget is verified with
   `kpackagetool6 --list`.
6. **Voices** (optional): the installer first shows which engine would speak the chosen language
   (Piper voice, Kokoro voice or espeak-ng) and asks *Use Français for spoken alerts? [O/n]*;
   answering *no* opens the language menu (`--voice-language CODE` answers it). The Piper voice
   and the Kokoro voice name (`ff_siwis` for French...) of that language are then installed.
7. **Setup wizard**: tray indicators, colors, alert outputs (the language questions are already
   answered and passed with `--language` and `--voice-language`).
8. **Autostart** at login (`~/.config/autostart/systrail.desktop`, default *yes*, runs
   `systrail-start --quiet`), or a systemd user unit with `--systemd`.
9. **Start now** (default *yes*) through the launcher (see
   [Starting SysTrail](#starting-systrail)): on GNOME/X11 the shell is reloaded so that the
   extension just installed shows up, the RAPL group just granted is activated with `sg`, the
   process is started detached (log `~/.local/state/systrail/systrail.log`) and checked to be
   still alive after 3 s (the end of the log is printed otherwise). On Wayland, KDE and XFCE the
   remaining manual step is printed instead.

Main options:

| Option | Effect |
|---|---|
| `-n`, `--dry-run` | print every action without executing anything (no sudo, pip or network) |
| `-y`, `--yes` | accept every default answer |
| `--non-interactive` | no question at all (implies `--yes`), non-interactive wizard |
| `--language CODE` | interface language (en, fr, de, nl, es, pt, id, zh-Hant, ja, ru, ko); skips the first question |
| `--voice-language CODE` | language of the spoken alerts (default: the interface language) |
| `--metrics LIST`, `--colors LIST` | wizard answers for unattended installs |
| `--python PATH` | interpreter of the virtual environment (default `/usr/bin/python3`) |
| `--no-packages`, `--no-applet`, `--no-voices` | skip a step |
| `--gnome-extension=yes\|no` | enable the SysTrail GNOME extension without asking (default: ask, yes with `--yes`) |
| `--piper`, `--kokoro` | install the voices without asking |
| `--rapl-access`, `--drivetemp` | grant sensor access without asking (see below) |
| `--autostart` / `--no-autostart`, `--systemd` | login startup |
| `--start` / `--no-start` | start at the end |
| `--prefix DIR` | installation prefix (default `~/.local`) |
| `--system` | system-wide install under `/usr/local` (files written with sudo; configuration, voices and autostart stay per user) |

Every action is recorded in the **install manifest** `~/.local/share/systrail/install-manifest`
(`~/.local/share/systrail/install-manifest-system` for `--system`), one `kind:argument` per line:

```text
# SysTrail install manifest v1
# mode: user prefix=/home/alice/.local
pkg:apt:espeak-ng
venv:/home/alice/.local/share/systrail/venv
file:/home/alice/.local/bin/systrail
gnome-ext:systrail@systrail.local
autostart:/home/alice/.config/autostart/systrail.desktop
udev:/etc/udev/rules.d/70-systrail-rapl.rules
```

Alternative build systems: `make install` (delegates to `install.sh`) and CMake (packaging):

```bash
cmake -S . -B build -DCMAKE_INSTALL_PREFIX=/usr/local -DPython3_EXECUTABLE=/usr/bin/python3
cmake --build build && ctest --test-dir build --output-on-failure
sudo cmake --install build        # sources + launcher; -DSYSTRAIL_USE_PIP=ON to use pip --prefix
```

## Starting SysTrail

Once installed, start (or bring back) SysTrail at any time with the launcher, also available as
`./load-and-start-systrail.sh` in the source directory:

```bash
systrail-start                # load the desktop integration if needed, then start detached
systrail-start --dashboard    # start, or open the dashboard of the running instance
systrail-start --restart      # stop the running instance and start again
systrail-start --restart --dashboard   # the same, then open the dashboard (after an update)
systrail-start --dry-run      # print the plan without doing anything
systrail-start --yes          # also re-enable a disabled GNOME extension without asking
```

It locates the installation, checks that the virtual environment can import SysTrail, checks the
session (`DISPLAY`/`WAYLAND_DISPLAY`, `XDG_RUNTIME_DIR`), loads the GNOME extension (reloading
GNOME Shell on X11 only; `--no-shell-reload` skips it; on Wayland it prints that you must log out
once), reminds you to load `drivetemp` (`--sudo` loads it), opens the dashboard when SysTrail
already runs (or `--settings`), starts it with the `systrail` group active (`sg`) when the RAPL
membership is not effective yet, rotates the log and verifies the process is still alive.
Other options: `--foreground`, `--language CODE`, `--quiet`, `--prefix DIR`. The XDG autostart
entry runs `systrail-start --quiet` (falling back to `systrail run` when the launcher is
missing).

### After an update: `systrail-start --restart --dashboard`

A running SysTrail keeps the code it was started with. New files on disk (after
`./install.sh` or a package update) are used only once it restarts: if a new tab or button does
not appear, run this command. It stops the running instance, starts the installed version in
the background and opens its dashboard.

- **Kept**: the configuration, the dashboard layout and the last tab used.
- **Lost**: the curves drawn so far, because the metric history is only in memory.
- Without `--restart`, a running instance is not replaced: only its dashboard opens.
- Without `--dashboard`, SysTrail restarts in the tray and no window opens.
- Add `--dry-run` to see what would be done.

`./install.sh` restarts the running instance itself when you answer yes to "Start SysTrail
now?". Details and troubleshooting:
[chapter 15](docs/15-installation-and-packaging.md#restarting-after-an-update).

## Uninstallation

```bash
./uninstall.sh              # asks before deleting your configuration and packages
./uninstall.sh --dry-run    # show what would be removed
./uninstall.sh --yes --purge --remove-packages   # remove everything, including packages
```

The uninstaller reads the manifest (or cleans the default paths when there is none), stops the
running instance, disables and removes the GNOME extension, the Plasma widget and the genmon
script, removes the autostart entry or systemd unit, the launcher, icon, wrapper, virtual
environment, voices and state, reverts the sensor access (udev rule, group membership, group,
`modules-load.d` entry), then asks:

- whether to delete `~/.config/systrail` (default *no*; `--purge` or `--keep-config`),
- whether to remove the distribution packages added by the installer (default *no*;
  `--remove-packages`). Packages that were already installed are never removed.

Running it twice is harmless.

## Configuration

The configuration is a JSON file, `~/.config/systrail/config.json` (`$SYSTRAIL_CONFIG` or
`--config` to use another one). It is validated on load: unknown keys are ignored and invalid
values fall back to their defaults with a warning, so a hand-edited file never prevents SysTrail
from starting. Everything can be changed **at any time** from the tray menu (*Settings*) or the
command line; the running tray applies changes immediately.

| Section | Content |
|---|---|
| `metrics.<key>` | `enabled`, `color` (`#rrggbb`), `threshold` (`enabled`, `comparator` `>`/`<`, `value`, `duration_s`, `cooldown_s`, `hysteresis`, `message`, `actions` {`notify`, `beep`, `voice`}) |
| `tray` | `indicators` (id, label, 1-2 metrics, style `graph`/`bar`/`gauge`/`text`), icon size, time window |
| `dashboard` | panels (`timeseries`, `gauge`, `stat`, `bargauge`), columns, time range |
| `notifications`, `beep`, `voice` | alert outputs (urgency, tone frequency/volume, TTS engine and voice files) |
| `logs` | kernel/syslog sources, files, minimum priority, backlog |
| `language`, `theme`, `interval_s` | general settings |

```bash
systrail config show
systrail config set metrics.cpu.temperature.threshold.value 85
systrail config set beep.enabled false
systrail wizard                      # interactive setup at any time
```

## Command-line usage

```text
systrail [run|dashboard|curves|settings|inventory|metrics|logs|config|wizard|doctor] [options]
```

| Command | Description |
|---|---|
| `run` (default) | start the system tray |
| `dashboard` | open the dashboard window (in the running instance if any) |
| `curves` | open the tray metric curves popup (in the running instance if any) |
| `settings` | open the settings dialog (in the running instance if any) |
| `inventory` | print or export the hardware/OS map (`-f text\|json\|markdown\|html`, `-o FILE`); `--window` opens the inventory window instead |
| `metrics` | print the current metrics once, or continuously with `-w` (`--json`, metric keys) |
| `logs` | print the kernel log and syslog, `-f` to follow; `--window` opens the log viewer window instead |
| `config` | show, get, set or reset settings; a running tray applies the change at once (file watcher and `reload-config` message) |
| `wizard` | interactive setup; `--non-interactive --metrics ... --colors ... --language ...` |
| `doctor` | diagnose the environment (Qt binding, tray support, sensors, TTS engines) |

Global options: `--config FILE`, `--lang CODE` (for this session only, including the tray started
by `run`; the saved language is unchanged), `-v`/`-vv`, `--version`. Exit codes: 0 success,
1 runtime error, 2 usage error, 130 interrupted.

## Text-to-speech setup

Voice alerts use the first available engine (`voice.engine = "auto"`): Piper, then Kokoro, then
espeak-ng. All engines run **offline**.

| Engine | Installed by | Files |
|---|---|---|
| Piper | `./install.sh --piper` (`pip install piper-tts` in the venv) | `~/.local/share/systrail/voices/piper/<voice>.onnx` + `.onnx.json` from [rhasspy/piper-voices](https://huggingface.co/rhasspy/piper-voices) |
| Kokoro | `./install.sh --kokoro` (`pip install kokoro-onnx soundfile`, ~330 MB) | `~/.local/share/systrail/voices/kokoro/kokoro-v1.0.onnx`, `voices-v1.0.bin` from the [kokoro-onnx releases](https://github.com/thewh1teagle/kokoro-onnx/releases) |
| espeak-ng | distribution package | none |

The spoken language is `voice.language` (*Settings > Alerts > Voice language*; `auto`, the
default, follows the interface language), so French alerts are read by a French voice:

- Piper: a configured model of another language (read from its `.onnx.json`
  `language.code`, else from its file name) is replaced by a downloaded model of the spoken
  language (`pt` accepts `pt_BR`/`pt_PT`, `zh-Hant` accepts `zh_TW`/`zh_CN`). When there is
  none, *Settings > Alerts* shows a warning and a **Download voice for Français** button
  (background download into `voices/piper/` with progress and cancel; the Piper model field is
  then filled in).
- Kokoro: the voice name must match the language (`a`/`b` English, `f` French, `e` Spanish,
  `p` Portuguese, `j` Japanese, `z` Mandarin); otherwise the language default is used
  (`ff_siwis`, `ef_dora`, `pf_dora`, `jf_alpha`, `zf_xiaobei`, `af_heart`).
- espeak-ng speaks every supported language.

Piper voice selected for each language (the same table is used by the installer and by the
settings download button; downloads are verified: SHA-256 from Hugging Face when advertised in
the installer, non-empty files, valid JSON configuration):

| Language | Piper voice | Notes |
|---|---|---|
| English | `en_US-lessac-medium` | |
| Français | `fr_FR-siwis-medium` | |
| Deutsch | `de_DE-thorsten-medium` | |
| Nederlands | `nl_NL-mls-medium` | |
| Español | `es_ES-davefx-medium` | |
| Português | `pt_BR-faber-medium` | |
| 繁體中文 | `zh_CN-huayan-medium` | Mandarin voice (Piper has no Taiwanese voice) |
| Русский | `ru_RU-irina-medium` | |
| Bahasa Indonesia, 日本語, 한국어 | none | Kokoro (Japanese) or espeak-ng |

Test the outputs from *Settings > Alerts* (test buttons) or `systrail doctor`.

## Temperature and power monitoring

- **Temperatures** are read directly from hwmon and thermal zones (CPU package, GPUs, NVMe,
  chipset, fans); no `lm-sensors` is needed. SATA/SAS drives need the `drivetemp` kernel
  module: `./install.sh --drivetemp` loads it and persists it in
  `/etc/modules-load.d/systrail-drivetemp.conf`.
- **Power**: battery draw, GPU power (NVIDIA/AMD), and CPU package/DRAM power from the RAPL
  energy counters. Since the PLATYPUS fix (CVE-2020-8694/8695), `energy_uj` is readable by root
  only. `./install.sh --rapl-access` creates the `systrail` group, adds you to it and installs
  `/etc/udev/rules.d/70-systrail-rapl.rules`, which makes the counters group-readable (effective
  at the next login).

  > **Security note**: fine-grained energy readings can leak information through a power side
  > channel. Granting access is acceptable on a single-user workstation; it is not recommended
  > on shared, multi-user or multi-tenant hosts.

## Desktop applets

| Desktop | Applet | Manual installation |
|---|---|---|
| GNOME 45-49 | `systrail/applets/gnome/systrail@systrail.local` | copy to `~/.local/share/gnome-shell/extensions/`, `gnome-extensions enable systrail@systrail.local`, log out/in on Wayland |
| GNOME 40-44 | `systrail/applets/gnome/legacy/systrail@systrail.local` | same as above |
| KDE Plasma 6 | `systrail/applets/kde/org.systrail.monitor` | `kpackagetool6 --type Plasma/Applet --install <dir>`, then *Add Widgets... > SysTrail* (Plasma 5 is not supported by the widget; use the tray icons) |
| XFCE | `systrail/applets/xfce/systrail-genmon` | *Panel > Add New Items... > Generic Monitor*, command `~/.local/bin/systrail-genmon`, period 2 s |

The applets draw live curves (one mini panel per indicator) and send a heartbeat; with
`tray.native_applet = auto` (default) SysTrail hides its tray icons while an applet is active.
See [docs/12](docs/12-desktop-integration.md#panel-applets).

The applets read the live state file `$XDG_RUNTIME_DIR/systrail/state.json` written by the
running tray, so they cost nothing when SysTrail is not running.

## Development

```bash
make help          # list the targets
make test          # unit tests (pytest), PYTEST_ARGS="-k wizard -vv"
make coverage      # coverage report in htmlcov/
make lint          # compileall, pyflakes, bash -n, shellcheck
make run           # start the tray from the source tree
make dry-run       # what install.sh would do on this machine
make docs          # build docs/SysTrail-Architecture.pdf
make dist          # sdist / wheel
```

Requirements for development: Python >= 3.9, pytest, a Qt binding (PySide6, PyQt6 or PyQt5)
for the UI tests (they are skipped otherwise), and optionally shellcheck. See
[CONTRIBUTING.md](CONTRIBUTING.md) for the coding rules.

## Architecture documentation

The architecture (layers, components, class diagrams, sequence diagrams, threading model,
data flows) is documented in [`docs/`](docs/) as Markdown with Mermaid diagrams, and assembled
into **[`docs/SysTrail-Architecture.pdf`](docs/SysTrail-Architecture.pdf)** by
`python3 tools/md2pdf.py` (`make docs`). Start with the [index](docs/00-index.md).

| Chapter | Content |
|---|---|
| [01 Overview](docs/01-overview.md) | Goals, features, requirements traceability |
| [02 Architecture](docs/02-architecture.md) | Layers, components, deployment, threading model |
| [03 Class diagrams](docs/03-class-diagrams.md) · [04 Sequence diagrams](docs/04-sequence-diagrams.md) · [05 State machines](docs/05-state-machines.md) · [06 Design patterns](docs/06-design-patterns.md) | Detailed design |
| [07 Metrics](docs/07-metrics-reference.md) · [08 Alerting](docs/08-alerting.md) · [09 Logs](docs/09-logs.md) · [10 Inventory](docs/10-inventory.md) | Subsystems |
| [11 User interface](docs/11-user-interface.md) · [12 Desktop integration](docs/12-desktop-integration.md) · [13 Configuration](docs/13-configuration-reference.md) · [14 Internationalization](docs/14-internationalization.md) | User-facing parts |
| [15 Installation](docs/15-installation-and-packaging.md) · [16 Testing](docs/16-testing.md) · [17 Robustness](docs/17-error-handling-and-robustness.md) · [90 Glossary](docs/90-glossary.md) | Operations and quality |

Helper scripts: `tools/gen_doc_tables.py` regenerates the metric and configuration tables from
the code (`--check` for CI), `tools/screenshots.py` renders the screenshots off screen, and
`tools/check_links.py` verifies every relative link and anchor.

## License

SysTrail is released under the [MIT License](LICENSE).
