# 01. Overview and Requirements

## Purpose

A system engineer who watches a workstation or a lab machine usually opens several tools:
`htop`, `iotop`, `nvidia-smi`, `sensors`, `journalctl -f`, `dmesg -w`, `powertop`. SysTrail
puts the essentials **in the system tray itself**. Each tray icon is a live mini panel (graph,
bar, gauge or value) for one or two metrics. Threshold alerts warn the user even when no
window is open. One click opens a Grafana-like dashboard, a live log viewer or a full hardware
and OS inventory.

![Default tray indicators](assets/screenshots/tray.png)

*Default indicators (CPU, GPU, RAM, disk I/O, network, temperatures, power), then a CPU icon
in alert (red border) and a paused icon.*

## Goals and non-goals

| Goals | Non-goals |
|---|---|
| Live metrics **in the tray icons**, readable at a glance | A metrics database or long-term storage (the history is an in-memory ring buffer) |
| Configuration at any time, applied live without restart | Remote monitoring of other hosts |
| Professional coverage: CPU, GPU, memory, disks, network, filesystems, PSI, temperatures, fans, power, energy, processes | Replacing Prometheus/Grafana in a data center |
| Per-metric thresholds with notification, soft beep and voice | Running as root (SysTrail runs in the user session) |
| Live kernel log and syslog | Log shipping or log indexing |
| Hardware and OS inventory with export | Asset management database |
| Work on the common desktops, display servers and distributions | Windows, macOS, BSD |
| Degrade gracefully: a missing sensor, tool or permission never stops the application | |

## Feature summary

| Area | Features |
|---|---|
| Tray | One icon per indicator (7 by default). Styles `graph`, `bar`, `gauge`, `text`. One or two series per icon, threshold line, current value, red blinking border on alert, pause overlay, rich tooltip, context menu |
| Metrics | 46 metrics in 10 families, polled every 2 s by default (0.5–3600 s). Only the metrics that are enabled or displayed are collected |
| Dashboard | Grafana-like grid: `timeseries`, `gauge`, `stat`, `bargauge` panels; time ranges from 1 min up to the history span; add, edit, move, resize and remove panels; dark and light themes |
| Alerting | Comparator `>`/`<`, value, hold time, hysteresis, cooldown reminders, custom message. Outputs: desktop notification (D-Bus), soft beep (synthesized WAV), voice (Piper, Kokoro or eSpeak NG). Every output can be switched per metric and globally |
| Logs | systemd journal (`journalctl -o json`), classic files (`/var/log/syslog`, `/var/log/messages`, `/var/log/kern.log`) and `/dev/kmsg`. Backlog, live follow, rotation, filters (text, regex, priority, source, identifier), pause, save |
| Inventory | OS, machine (DMI), processor, memory, graphics, storage, network, PCI, USB, sensors, power (batteries, RAPL, P-state, platform profile, ASPM), kernel. Export to JSON, text, Markdown, HTML |
| Desktop | GNOME (AppIndicator extension plus a SysTrail Shell extension), KDE Plasma (plasmoid), XFCE (genmon script), LXDE (tray); X11 and Wayland |
| i18n | English (default), French, German, Dutch, Spanish, Portuguese, Indonesian, Traditional Chinese, Japanese, Russian, Korean |
| Operations | `install.sh` and `uninstall.sh` with a manifest, setup wizard, `systrail doctor`, `systrail config get/set`, systemd user unit or XDG autostart, `make`, CMake |

## Requirements traceability

This table maps each user requirement to the modules that implement it and the tests that check
it. Module paths are relative to the `systrail/` package unless they start with a top-level
directory.

| # | Requirement | Implementation | Tests | Chapter |
|---|---|---|---|---|
| R1 | Metrics **in the tray itself**, Grafana-like | `ui/tray.py` (`TrayController`: one `QSystemTrayIcon` per indicator), `ui/render.py` (`IconRenderer`: smooth area graph, bar, gauge, text), `ui/series.py` | `test_ui_tray.py`, `test_ui_render.py`, `test_ui_series.py` | [11](11-user-interface.md#tray-rendering-pipeline) |
| R2 | Configurable **at any time** | `ui/settings.py` (`SettingsDialog`, Apply without closing), `config/store.py` (listeners), `ui/app.py` (`SysTrailApp.apply_config`), tray menu toggles, dashboard edit mode. `systrail config set` edits the file and a running tray applies it at once (`ui/configwatch.py`, `reload-config` command; see [chapter 13](13-configuration-reference.md#command-line-access)) | `test_ui_settings.py`, `test_ui_app.py`, `test_config.py`, `test_cli.py` | [04](04-sequence-diagrams.md#live-configuration-change) |
| R3 | CPU, GPU, RAM, I/O, network in/out metrics, each enabled separately | `collectors/cpu.py`, `gpu.py`, `memory.py`, `disk.py`, `network.py`; `MetricConfig.enabled`; `AppConfig.needed_keys()`; `MonitorEngine.set_active_keys()` | `test_collectors_*.py`, `test_core_engine.py` | [07](07-metrics-reference.md) |
| R4 | "As many metrics as possible" for professional supervision | 46 metrics: load, iowait, steal, frequency, throttling, context switches, interrupts, VRAM, swap, dirty pages, IOPS, disk busy, network errors, TCP connections, filesystem space and inodes, PSI, fans, processes, threads, zombies, file descriptors, uptime (`core/catalog.py`, 14 collector modules) | `test_collectors_registry.py` (catalog/collector consistency) | [07](07-metrics-reference.md#metric-catalog) |
| R5 | Temperature and power consumption tracking | `collectors/thermal.py` (CPU package, hottest sensor, drives, fans, throttling), `collectors/energy.py` (RAPL package/psys, `power.total`, energy in Wh), `collectors/power.py` (battery), `collectors/gpu.py` (GPU temperature and power) | `test_collectors_thermal.py`, `test_collectors_energy.py`, `test_collectors_power.py`, `test_collectors_gpu.py` | [07](07-metrics-reference.md#temperatures-and-fans), [07](07-metrics-reference.md#power-and-energy) |
| R6 | Per-metric color | `MetricConfig.color`, `ColorButton` (`ui/settings.py`), wizard `--colors` | `test_config.py`, `test_ui_settings.py`, `test_wizard.py` | [13](13-configuration-reference.md) |
| R7 | Per-metric configurable threshold | `ThresholdConfig` (comparator, value, duration, hysteresis, cooldown, message), `alerting/engine.py` (State pattern) | `test_alerting_engine.py` | [08](08-alerting.md) |
| R8 | Notification with a message | `alerting/notify.py` (Jeepney → `gdbus` → `notify-send` → Qt balloon), `alerting/messages.py` (templates with `{label}`, `{value}`, `{limit}`) | `test_alerting_notify.py`, `test_alerting_messages.py` | [08](08-alerting.md#desktop-notifications) |
| R9 | Soft beep on breach (can be disabled) | `alerting/audio.py` (sine tone with Hann fade, WAV), `alerting/beep.py` (`SoftBeeper`), `BeepConfig.enabled`, per-metric `actions.beep` | `test_alerting_audio.py`, `test_alerting_beep.py` | [08](08-alerting.md#soft-beep) |
| R10 | Voice with Kokoro or Piper TTS | `alerting/tts.py` (`PiperSpeaker`, `KokoroSpeaker`, `EspeakSpeaker` fallback, `SerializedSpeaker`), `scripts/lib/voices.sh` (model download) | `test_alerting_tts.py` | [08](08-alerting.md#text-to-speech) |
| R11 | Read the kernel log and syslog/messages in real time | `logs/sources.py` (`JournalSource`, `FileTailSource`, `KmsgSource`), `logs/follower.py`, `ui/log_view.py` | `test_logs_*.py`, `test_ui_log_view.py` | [09](09-logs.md) |
| R12 | Hardware and OS map of the distribution | `inventory/` (12 providers, Composite tree, 4 exporters), `ui/inventory_view.py`, `systrail inventory` | `test_inventory_*.py`, `test_ui_inventory_view.py` | [10](10-inventory.md) |
| R13 | Languages: en (default), fr, de, nl, es, pt, id, zh-Hant, ja, ru, ko | `i18n/__init__.py` (`Translator`), `i18n/locales/*.json`, `tools/extract_strings.py` | `test_i18n.py`, `test_i18n_catalogs.py` (completeness and placeholders) | [14](14-internationalization.md) |
| R14 | Desktops GNOME, XFCE, LXDE, KDE, with graphical applets for some | `platform/desktop.py`, `platform/tray.py`, `applets/gnome`, `applets/kde`, `applets/xfce`, `ui/statefile.py` | `test_platform_desktop.py`, `test_platform_tray.py`, `test_ui_applets.py`, `test_ui_statefile.py` | [12](12-desktop-integration.md) |
| R15 | X11 and Wayland | Qt (`xcb` or `wayland` QPA), StatusNotifierItem or XEmbed through Qt, `detect_session_type()` | `test_platform_desktop.py` | [12](12-desktop-integration.md#display-servers) |
| R16 | Distributions Debian, Ubuntu, Mint, Fedora, RHEL, Gentoo | `platform/osrelease.py` (parser chain), `scripts/lib/packages.sh` (package map), `install.sh` | `test_platform_osrelease.py`, `test_install_scripts.py` (os-release fixtures for every distribution) | [15](15-installation-and-packaging.md#distribution-support) |
| R17 | Installer: dependencies per distribution | `install.sh` `step_packages`, `scripts/lib/packages.sh` (`PKG_MAP`, EPEL on RHEL) | `test_install_scripts.py` | [15](15-installation-and-packaging.md#installer) |
| R18 | Installer: ask to start at boot | `install.sh` `step_autostart` (XDG autostart entry or `--systemd` user unit) | `test_install_scripts.py` | [15](15-installation-and-packaging.md#autostart) |
| R19 | Installer: ask to start at the end | `install.sh` `step_start` | `test_install_scripts.py` | [15](15-installation-and-packaging.md#installer) |
| R20 | Installer: choose metrics and colors | `install.sh` `step_wizard` → `systrail wizard` (`wizard.py`), or `--metrics`, `--colors` | `test_wizard.py`, `test_install_scripts.py` | [15](15-installation-and-packaging.md#setup-wizard) |
| R21 | Installer: detect the distribution and the running desktop | `install.sh` `detect_platform` (`os_release_get`, `normalize_distro`, `XDG_CURRENT_DESKTOP`) | `test_install_scripts.py` | [15](15-installation-and-packaging.md#installer) |
| R22 | Uninstaller removes every installer action | `uninstall.sh` replays the install manifest in reverse | `test_install_scripts.py` | [15](15-installation-and-packaging.md#uninstaller) |
| R23 | Unit tests, as many as possible | 62 test files, 1 326 tests, fixtures of real `/proc` and `/sys` trees | `make test` | [16](16-testing.md) |
| R24 | Makefile and CMake | `Makefile`, `CMakeLists.txt`, `cmake/SysTrailHelpers.cmake` | `make test`, `ctest` | [15](15-installation-and-packaging.md#build-systems) |
| R25 | Robust, error handling, classes and design patterns | `errors.py` hierarchy, failure isolation in every loop, 25+ patterns | `test_*` failure-path tests | [06](06-design-patterns.md), [17](17-error-handling-and-robustness.md) |
| R26 | US technical English documentation; architecture in `docs/` with object and sequence diagrams; PDF built by a Python script | This documentation, `tools/md2pdf.py` | `tools/check_links.py` | [00](00-index.md) |
| R27 | MIT license | `LICENSE`, SPDX headers | — | — |

## Technology choices

**Python 3.** Most of the work is reading small text files in `/proc` and `/sys` and running a
few tools (`journalctl`, `nvidia-smi`, `lspci`). Python does this with little code, is present
on every supported distribution, and makes the parsers easy to test with fixtures. The cost is
dominated by the kernel and the tools, not by Python. On a laptop with an NVIDIA GPU, a poll of
all 46 metrics took 130–200 ms of wall time in the engine thread. Most of it was hwmon sensor
reads (about 110 ms), `nvidia-smi` (about 40 ms) and RAPL (about 35 ms). `/proc` parsing took
less than 3 ms per collector. The GUI thread never waits for a poll.

**Qt through a compatibility layer.** `QSystemTrayIcon` is the only tray API that works on
GNOME (with the AppIndicator extension), KDE Plasma, XFCE and LXDE, on both X11 (XEmbed or
StatusNotifierItem) and Wayland (StatusNotifierItem). `QPainter` draws antialiased icons and
dashboard panels without a charting dependency. `systrail/ui/qt.py` accepts PySide6, PyQt6 or
PyQt5, so the distribution package can be used (PyQt5 on Debian 12, RHEL 8/9 and Ubuntu 22.04,
PySide6 on newer releases).

**Standard library in the core.** The `core`, `config`, `collectors`, `platform`, `logs`,
`alerting` and `inventory` packages import no third-party module. The optional imports
(`jeepney`, `kokoro_onnx`, `piper`) are lazy and have fallbacks. The CLI commands `metrics`,
`logs`, `inventory`, `config` and `doctor` therefore work without Qt, which helps on servers and
in containers.

**No daemon, no root.** SysTrail runs in the user session. The only privileged operations are
optional and done by the installer: installing packages, the RAPL udev rule
(`--rapl-access`), and the `drivetemp` module (`--drivetemp`).

## Quality attributes

| Attribute | How it is achieved |
|---|---|
| Responsiveness | Polling, alert outputs, speech, log following and inventory collection run in worker threads. The GUI thread only paints. Hidden windows are not refreshed |
| Low overhead | Only needed metrics are polled. The GPU reader is shared and cached per poll. `nvidia-smi` is skipped while the GPU is runtime-suspended. Tray icons are 64 px images rendered once per poll |
| Robustness | Each collector, log source, provider, bus subscriber and alert output is isolated. Failures become status events, `Error` nodes or log lines (see [chapter 17](17-error-handling-and-robustness.md)) |
| Testability | Injected `SysFS` root, `CommandRunner`, `Clock`, `statvfs`, environment and notifier; fixture trees of real machines; pure functions for parsing and rendering models |
| Portability | Distribution-agnostic sources (`/proc`, `/sys`, D-Bus, `journalctl`) with fallbacks; three Qt bindings; the installer knows six distribution families |
| Security | No root at run time; the state file is `0600` in a `0700` directory; `os-release` is parsed, never sourced; the uninstaller only deletes paths containing `systrail`; RAPL access is opt-in because of CVE-2020-8694 |
