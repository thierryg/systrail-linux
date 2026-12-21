# Changelog

All notable changes to this project are documented in this file. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project adheres to
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- Optional metric curves popup in the tray: one sparkline per metric (value, threshold, min/max),
  from the **Metric curves** menu entry, a left click (`tray.click_action = "curves"`) or
  `systrail curves`; metrics and time window configurable (`tray.curves_metrics`,
  `tray.curves_window_s`).
- Responsive dashboard: the grid drops columns on narrow windows (minimum 300 px per column),
  panels keep their proportions and are moved, not recreated; narrow time series legends keep
  only the last value.
- `systrail inventory --window` and `systrail logs --window` open the corresponding window (in
  the running tray if there is one).
- The running tray applies external configuration changes (`systrail config set/reset`, text
  editors): configuration file watcher plus a `reload-config` single-instance command sent by the
  command line without Qt.
- Default thresholds for every metric, in the metric's own unit (still disabled where they were).
- GNOME Shell 49 in the extension metadata.

### Fixed

- Alerts disabled or edited while firing no longer stay on the tray border and in the state file:
  the engine emits a silent CLEARED event.
- The setup wizard's alert answers now always apply to every enabled threshold, so accepting the
  defaults really beeps or speaks.
- Settings "Test" buttons use a dedicated dispatcher built from the unsaved settings.
- Tray icons follow `theme` (light, dark, or the desktop color scheme with `auto`) and repaint on
  theme changes.
- `--lang` is a session override for `systrail run` and is never saved.
- Polling interval bounds aligned on 0.5-3600 s in the engine and the configuration.
- `systrail wizard --non-interactive ...` (arguments starting with `-` after a pass-through
  command) is accepted.
- The installer skips the Plasma widget on Plasma 5 with a clear message; the RAPL udev rule also
  covers `intel-rapl-mmio` zones; Piper prefers the downloaded voices (`pt_BR`, `zh_CN` for
  Traditional Chinese) and honors the speed with piper-tts 1.3.

## [1.0.0] - 2026-12-20

### Added

- System tray indicators drawing live mini panels (graph, bar, gauge, text) of one or two metrics,
  with threshold line and blinking on alert; 7 default indicators (CPU, GPU, RAM, I/O, network,
  temperature, power).
- 46 metrics in 10 families (CPU, GPU, memory, disk, network, filesystems, pressure, sensors,
  power, system), each with its own enable switch, color and threshold.
- Grafana-like dashboard window with time series, gauge, stat and bar gauge panels, configurable
  at any time.
- Hardware and operating system inventory with text, JSON, Markdown and HTML export.
- Real-time kernel log and syslog viewer (journald, syslog files, `/dev/kmsg`).
- Threshold alerts with desktop notification, soft beep and text-to-speech (Piper, Kokoro,
  espeak-ng fallback).
- Translations: English, French, German, Dutch, Spanish, Portuguese, Indonesian, Traditional
  Chinese, Japanese, Russian, Korean.
- Desktop applets: GNOME Shell extension (45+ and legacy 40-44), KDE Plasma widget, XFCE genmon
  script.
- `install.sh`: distribution, desktop and display server detection; data-driven package maps
  for Debian, Ubuntu, Linux Mint, Fedora, RHEL/Rocky/AlmaLinux and Gentoo; EPEL handling;
  user-space virtual environment; applet installation; optional Piper/Kokoro voices; optional
  RAPL energy counter access and `drivetemp` module; setup wizard; XDG autostart or systemd user
  unit; `--dry-run`; install manifest.
- `uninstall.sh`: manifest-driven, idempotent removal; configuration and packages kept unless
  confirmed.
- Setup wizard (`systrail wizard`), interactive or non-interactive.
- Makefile and CMake build (install, tests through CTest, PDF documentation target).
- Architecture documentation with class and sequence diagrams, built to PDF.
