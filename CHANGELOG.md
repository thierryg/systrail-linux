# Changelog

All notable changes to this project are documented in this file. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project adheres to
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- The threshold is drawn as a thin solid red line on every graph (dashboard panels including *Stat*
  sparklines and gauges, tray icons, curves popup, GNOME, KDE and XFCE applets). A threshold whose
  alert is disabled is drawn too when it falls inside the scale, without stretching the scale.
- About box: license, copyright and link to the Git repository; also opened by the **ⓘ** button of
  the dashboard toolbar.
- `install.sh` restarts a running SysTrail when it starts the new version, instead of leaving the
  previous code running.
- External tools on the dashboard tabs: Baobab, Nautilus, ncdu, BleachBit and GNOME Disks on
  *Storage and network*, process, power and journal viewers on the other tabs. `install.sh`
  installs `baobab`, `ncdu` and `bleachbit`.
- Dashboard tab *System logs*: the log files present in `/var/log` (`syslog`, `messages`,
  `kern.log`, `auth.log`, `secure`, `dmesg`, other `*.log` files, one level of subdirectories),
  the selected one followed live with filters, pause and save; files the user cannot read are
  greyed with the reason.
- Optional metric curves popup in the tray: one sparkline per metric (value, threshold, min/max),
  from the **Metric curves** menu entry, a left click (`tray.click_action = "curves"`) or
  `systrail curves`; metrics and time window configurable (`tray.curves_metrics`,
  `tray.curves_window_s`).
- Dashboard tabs: *Overview*, *CPU and memory*, *Storage and network*, *Temperature and
  power* and *System* (30 default panels, new ones for CPU frequency and time, PSI, GPU, disk
  activity, network errors, fans, throttling, processes, context switches, uptime, zombies,
  open files); tabs can be added, renamed, reordered and removed in edit mode, panels moved
  between tabs; the last tab used is remembered; older configurations are migrated.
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
- Installer language: the first question chooses the default language among the 11 (number or
  code, default from the locale; `--language` skips it). `install.sh`, `uninstall.sh` and the
  launcher are fully localized from the application catalogs (shell function `t`), with the
  wizard's yes/no hints and answers (`[O/n]` and `o`/`oui` in French...); `uninstall.sh` uses the
  configured language or `--language`.
- Spoken alert language: `voice.language` (`auto` = interface language), *Settings > Alerts >
  Voice language*, wizard question and `--voice-language`, installer confirmation "Use Français
  for spoken alerts? [O/n]" before any download, with the engine that will speak it; both
  languages in the installer summary. Speakers follow live language changes.
- `load-and-start-systrail.sh`, installed as `systrail-start`: locates and checks the
  installation, reloads GNOME Shell on X11 to load the extension (note on Wayland), starts with
  the `systrail` group active (`sg`) when the RAPL permission is new, opens the dashboard of a
  running instance, `--restart`, `--dry-run`, `--foreground`, `--quiet`; used by "Start SysTrail
  now?" and by the XDG autostart entry.
- *Settings > Alerts*: warning when the engine has no voice for the spoken language and a
  **Download voice for {language}** button (background download of the Piper voice with
  progress and cancel; `systrail/alerting/voices.py`, same table as the installer).
- GNOME extension verification at installation and at every `systrail-start`: variant from
  `gnome-shell --version`, ✓/✗ checks of the copy (metadata, uuid, `extension.js`, running
  version listed), *Enable the SysTrail GNOME extension?* (`--gnome-extension=yes|no`), enabling
  through `gsettings` for a copy the shell has not scanned yet (recorded, reverted by
  `uninstall.sh`, `disable-user-extensions` changed only after asking), state polling with the
  journal hint on `ERROR`/`OUT OF DATE`, Wayland "active after the next login", heartbeat check
  once SysTrail runs; `systrail doctor` *GNOME extension* line; KDE widget checked with
  `kpackagetool6 --list`.
- `Translator.tr_in()` translates one text into another language without switching.
- Optional Qt translation packages (`qttranslations5-l10n`, `qt5-qttranslations`,
  `dev-qt/qttranslations`) and the `qtbase_<lang>` translator.
- Live curves in the desktop panel: the GNOME Shell extension (45+ and legacy 40-44, shared
  code) draws one mini Grafana-like panel per indicator with `St.DrawingArea` and Cairo
  (gradient curve, second metric, dashed threshold, label, value, blinking alert border, greyed
  when stale), updated through a `Gio.FileMonitor`; its menu shows a larger curve per indicator
  with min/max, then Dashboard, Metric curves and Settings in the state file language. The KDE
  Plasma 6 widget draws the same panels with a QML `Canvas`; the XFCE genmon script shows them
  as a PNG.
- State file version 2 (compatible): per metric `history` (at most 60 points over
  `tray.window_s`, three significant digits, `null` for gaps), `compact`, `unit`, `max`,
  `threshold`, `min_text`/`max_text`; per indicator `style`, `enabled`, `show_value`; top-level
  `interval`, `window` and `applet`.
- Duplicate avoidance: native applets write a heartbeat (`applet.json`); `tray.native_applet`
  (`auto`, `always`, `never`; *Settings > Tray > Native panel applet*) hides the Qt tray icons
  while it is fresh. `tray.applet_width` sets the width of the mini panels.
- `systrail applet-heartbeat NAME [--remove]` (no Qt) and `systrail render-panel --output FILE`
  (offscreen PNG of the mini panels from the state file); `tools/sync_gnome_extension.py`.

### Fixed

- No more frozen, white duplicate tray icons on GNOME. The D-Bus connection of a hidden or removed
  tray icon is now closed (Qt 5 leaves it open, so the AppIndicator extension kept the icon), the
  icons are created hidden when the native applet already runs, and they are no longer registered
  while the screen is locked.
- The installer builds the virtual environment with `/usr/bin/python3` (`--python`,
  `SYSTRAIL_PYTHON`), not a Linuxbrew/pyenv `python3` found first in `PATH`, rebuilds a venv made
  by another interpreter, upgrades pip/setuptools, checks Qt with an offscreen `QApplication`
  (naming the missing libraries) and verifies `import systrail.cli` and the version.
- "Start SysTrail now? Yes" really shows SysTrail: GNOME extension loaded on X11, RAPL group
  activated, process checked to be alive (end of the log printed otherwise).
- Voice alerts no longer read French text with an English voice: a Piper model of another
  language is replaced by a downloaded model of the spoken language (`.onnx.json` language or
  file name), a Kokoro voice of another language by the language default (`ff_siwis`...); the
  installer sets the Kokoro voice of the language.
- Dialog standard buttons (OK, Apply, Cancel, Restore defaults, Yes/No) and the "Test sent"
  action names are translated; the two Kokoro rows are labeled "Kokoro voices file" and
  "Kokoro voice name".
- The default Kokoro and Piper voice lookup also searches `voices/kokoro/` and `voices/piper/`.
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
