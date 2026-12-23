# 12. Desktop Integration

SysTrail has to put icons in very different panels: GNOME Shell (no tray by default), KDE
Plasma, the XFCE panel and lxpanel, on X11 or Wayland. This chapter explains the mechanisms,
the detection logic and the optional panel applets.

## Tray protocols

Qt's `QSystemTrayIcon` speaks two protocols and selects one at run time:

| Protocol | How it works | Used by |
|---|---|---|
| **StatusNotifierItem** (SNI, "AppIndicator") | The application registers a D-Bus object with `org.kde.StatusNotifierWatcher`. The panel draws the icon pixmaps it receives and sends back activation and menu events (the menu goes through `com.canonical.dbusmenu`) | KDE Plasma, GNOME with the AppIndicator extension, XFCE (`xfce4-statusnotifier-plugin` or the 4.16+ systray), LXQt, Cinnamon, MATE, Budgie, waybar, swaybar |
| **XEmbed** (freedesktop System Tray) | The application embeds an X11 window into the panel's `_NET_SYSTEM_TRAY_S<n>` selection owner | lxpanel (LXDE), older XFCE, X11 window managers with a tray (i3bar, tint2) |

Qt uses SNI when a `StatusNotifierWatcher` is on the session bus, otherwise XEmbed on X11.
**On Wayland only SNI exists.** XEmbed needs an X11 window, so a Wayland session without an SNI
host has no tray at all. SysTrail draws its icons itself (64 px `QImage`), so they look the same
with both protocols.

## Desktop and session detection

`platform/desktop.py` provides two pure functions of the environment:

**`detect_desktop(env) → (desktop, raw)`** returns one of `gnome`, `kde`, `xfce`, `lxde`,
`lxqt`, `cinnamon`, `mate`, `other`, `unknown`, and the raw value it came from:

1. `XDG_CURRENT_DESKTOP` is split on `:`. Vendor prefixes (`ubuntu`, `pop`, `zorin`,
   `budgie`, `unity7`) are skipped, and the first known token wins: `ubuntu:GNOME` → `gnome`,
   `KDE` → `kde`, `X-Cinnamon` → `cinnamon`, `XFCE` → `xfce`.
2. Otherwise `DESKTOP_SESSION`, `GDMSESSION` and `XDG_SESSION_DESKTOP` are matched by prefix
   (`plasma…` → `kde`, `xubuntu` → `xfce`, `lubuntu` → `lxqt`, …).
3. Otherwise `KDE_FULL_SESSION=true` → `kde`.
4. A non-empty unknown value gives `other`; nothing gives `unknown`.

**`detect_session_type(env)`** returns `x11`, `wayland`, `tty` or `unknown` from
`XDG_SESSION_TYPE`, then from `WAYLAND_DISPLAY`, then from `DISPLAY`.

`platform/tray.py` `tray_support(info)` turns this into a `TraySupport(available, mechanism,
advice)` used by `systrail doctor`, by the wizard and by the "no tray found" dialog:

| Desktop | Session | Result | Advice |
|---|---|---|---|
| GNOME on Ubuntu or Pop!_OS | any | available, `sni` | The vendor AppIndicator extension is enabled by default |
| GNOME elsewhere (Fedora, Debian, RHEL) | any | **not available**, `sni` | Install and enable *AppIndicator and KStatusNotifierItem Support* (`gnome-shell-extension-appindicator`) |
| KDE Plasma | any | available, `sni` | System Tray widget (default) |
| XFCE | any | available, `sni` | Status Tray / Notification Area plugin |
| LXQt, Cinnamon, MATE | any | available, `sni` | Panel status notifier or tray applet |
| LXDE | X11 | available, `xembed` | lxpanel **System Tray** plugin |
| LXDE | Wayland | **not available**, `none` | lxpanel has no Wayland tray |
| Other | Wayland | available, `sni` | Needs an SNI host (waybar `tray` module, …) |
| Other | X11 | available, `xembed` | Needs a tray (tint2, stalonetray, i3bar) |
| Unknown | no display | not available, `none` | Graphical session required |

At start-up, `SysTrailApp.start()` checks `QSystemTrayIcon.isSystemTrayAvailable()`. At login
the panel may start after SysTrail, so SysTrail checks every second for up to 30 s
(`TRAY_WAIT_S`) and creates the icons as soon as a tray appears. After 30 s it shows a dialog
with the advice of `tray_hint()` and opens the dashboard window instead.

## Display servers

| Topic | X11 | Wayland |
|---|---|---|
| Qt platform plugin | `xcb` | `wayland` (Qt chooses it when `WAYLAND_DISPLAY` is set; `QT_QPA_PLATFORM=xcb` forces XWayland) |
| Tray | SNI or XEmbed | SNI only |
| Window placement | Windows are raised and activated (`raise_()`, `activateWindow()`) | The compositor decides; focus stealing prevention may only highlight the window in the task bar |
| Notifications | D-Bus | D-Bus (same) |
| Panel applets | All | All (they only read a file) |

SysTrail has no X11-specific code. Everything that depends on the display goes through Qt,
D-Bus or files, so the same code works on both.

## State file

Panel applets cannot import Python or talk to Qt. SysTrail therefore publishes its current
values in a small JSON file, written after every poll by `StateFileWriter`
(`ui/statefile.py`) when `state_file` is enabled (default).

* **Path.** `$XDG_RUNTIME_DIR/systrail/state.json` (a per-user `tmpfs`, `/run/user/<uid>`), or
  `/tmp/systrail-<uid>/state.json` when `XDG_RUNTIME_DIR` is not set.
* **Permissions.** The directory is created with mode `0700` and the file with `0600`. The
  values (process counts, network traffic, log-derived alerts) stay private to the user.
* **Atomicity.** The document is written to a temporary file in the same directory, flushed and
  renamed with `os.replace()`. A reader never sees a half-written file.
* **Errors.** A write failure is logged once per failure streak (no log flood on a full disk)
  and never affects polling. `remove()` deletes the file at shutdown and when the option is
  disabled, so a stale file does not show old values.

Format (`STATE_VERSION = 2`, built by the pure function `build_state()`):

```json
{
  "version": 2,
  "timestamp": 1797754800.0,
  "language": "en",
  "interval": 2.0,
  "window": 60,
  "applet": {"width": 56, "blink": true, "show_threshold": true, "mode": "auto"},
  "metrics": {
    "cpu.usage": {"value": 16.2, "text": "16 %", "compact": "16%", "short": "CPU",
                  "label": "CPU usage", "color": "#3b82f6", "alert": false,
                  "unit": "percent", "max": 100.0, "threshold": 85, "threshold_line": 85,
                  "history": [13.3, 12, 10.6, null, 14.6, 16.2],
                  "min_text": "11 %", "max_text": "20 %"},
    "cpu.temperature": {"value": 93.0, "text": "93 °C", "compact": "93°", "short": "TMP",
                        "label": "CPU temperature", "color": "#ef4444", "alert": true,
                        "unit": "celsius", "max": 110.0, "threshold": 90,
                        "threshold_line": 90, "history": [...]}
  },
  "indicators": [{"id": "cpu", "label": "CPU", "metrics": ["cpu.usage"], "style": "graph",
                  "enabled": true, "show_value": true}],
  "alerts": [{"key": "cpu.temperature",
              "message": "CPU temperature is 93 °C (threshold 90 °C)"}]
}
```

Version 2 only **adds** keys to version 1, so a version 1 reader keeps working:

| Key | Meaning |
|---|---|
| `interval`, `window` | Poll interval (`interval_s`) and curve window (`tray.window_s`), in seconds |
| `applet` | `tray.applet_width`, `tray.blink_on_alert`, `tray.show_threshold`, `tray.native_applet` |
| `metrics.*.compact` | Very short value for a mini panel (`16%`, `93°`, `57W`, `1.2M`) |
| `metrics.*.unit` | Catalog unit (`percent`, `bytes_per_second`, ...) |
| `metrics.*.max` | Fixed scale maximum of the catalog, `null` = autoscale |
| `metrics.*.threshold` | Threshold value when the threshold is enabled, else `null` |
| `metrics.*.threshold_line` | Threshold value even when its alert is disabled: height of the red line, drawn only inside the scale |
| `metrics.*.history` | At most 60 values over `window` seconds, oldest first, `null` for gaps |
| `metrics.*.min_text`, `max_text` | Formatted minimum and maximum of the window |
| `indicators[].style`, `enabled`, `show_value` | Indicator settings (only enabled indicators are listed, so `enabled` is always `true`) |

`history` is computed by `downsample()` from the engine `History`: the window is split into
buckets at least one poll interval wide (at most 60), aligned on the document timestamp; a
bucket holds the mean of its samples, or `null` when empty (engine paused, metric just
enabled); a single empty bucket between two values is filled (poll jitter, not a gap). Values
are rounded to three significant digits. Only the metrics of the enabled indicators carry a
`history`, which keeps the document around 2 KiB of history (11 KiB in total with the 46
metrics).

* `text` is already formatted and `label` already translated in the user's language, so the
  applets contain no unit or translation logic.
* `indicators` lists the enabled tray indicators in order, so the applets show the same
  selection as the tray.
* Applets treat a missing file, or one older than three poll intervals (at least 5 s), as
  "SysTrail is not running" and grey their panels.

## Panel applets

The applets are optional. The tray icons work everywhere a tray exists, but SNI/AppIndicator
hosts force **square** icons (16 to 22 px in the GNOME top bar): a curve squeezed in such an
icon is hard to read. The native applets draw **live curves wider than tall** directly in the
panel, one mini Grafana-like panel per enabled indicator, and hide the duplicate tray icons
(see [Duplicate avoidance](#duplicate-avoidance-applet-heartbeat)). They are pure views of the
state file: they compute nothing and need no privileges.

![Live mini panels of the native applets](assets/screenshots/applet-curves.png)

*The default indicators as mini panels (`systrail render-panel`, twice the GNOME 42 top bar
size), CPU temperature in alert.*

Each mini panel has a dark rounded background, the gradient-filled smooth curve of the first
metric (the second metric of the indicator as a second line), the thin red threshold line,
the label at the top left and the current value at the top right. A metric in alert turns the
value red and draws a red border that blinks when `tray.blink_on_alert` is set. Stale data
(SysTrail stopped) greys the panels and shows "—". The width of a panel is
`tray.applet_width` (24 to 200 px, default 56); its height follows the panel.

| Desktop | Applet | Drawing | Updates | Heartbeat | Installed by `install.sh` |
|---|---|---|---|---|---|
| GNOME 45 and later | `systrail@systrail.local` | GNOME Shell extension (ES modules), `St.DrawingArea` + Cairo | `Gio.FileMonitor` on the runtime directory (1 s poll fallback) | written by the extension (`gnome`) | Copied to `~/.local/share/gnome-shell/extensions/`, enabled with `gnome-extensions enable` |
| GNOME 40 to 44 | `legacy/systrail@systrail.local` | Same extension with the legacy `imports` API (shared code blocks) | same | same | Chosen by `gnome_shell_major()` |
| KDE Plasma 6 | `org.systrail.monitor` | Plasmoid (QML `Canvas` in the compact representation) | `Plasma5Support` *executable* data engine (`cat`) every second | `systrail applet-heartbeat kde` every 5 s | `kpackagetool6 --type Plasma/Applet --install` (or `--upgrade`) |
| XFCE | `systrail-genmon` | Generic Monitor script: `systrail render-panel` draws a PNG (offscreen Qt), genmon shows `<img>` | genmon period (2 s) | written by the script (`xfce`) | Installed to `~/.local/bin/systrail-genmon`; the user adds a Generic Monitor item with a 2 s period |
| LXDE, LXQt | none | lxpanel's System Tray (XEmbed) or LXQt's Status Notifier shows the square tray icons | — | — | Nothing to install |

The GNOME dropdown menu shows one row per indicator (a larger 220 x 48 curve, the colored
values and the min/max of the window), then **Dashboard**, **Metric curves** and
**Settings…**, which run `systrail dashboard`, `systrail curves` and `systrail settings` (each
forwarded to the running instance; see the
[single instance sequence](04-sequence-diagrams.md#second-instance-forwards-a-command)). These
few menu strings are embedded in the extension for the 11 languages and follow the `language`
of the state file; metric labels and values arrive translated. The Plasma popup has the same
rows and buttons; the genmon image opens the metric curves popup on click and lists every
metric in its tooltip. When `systrail render-panel` is unavailable (no Qt binding), the genmon
script falls back to colored text (`SYSTRAIL_GENMON_MODE=text` forces it).

### Live update sequence

```mermaid
sequenceDiagram
    participant E as MonitorEngine (engine thread)
    participant W as StateFileWriter
    participant F as state.json
    participant A as Panel applet (GNOME / Plasma / genmon)
    participant H as applet.json
    participant N as NativeAppletWatcher (GUI thread)
    participant T as TrayController
    E->>W: SAMPLES (every interval_s)
    W->>W: build_state(config, samples, alerts, history)
    W->>F: write temp file + os.replace()
    F-->>A: Gio.FileMonitor event / timer read
    A->>A: panelsFromState() + repaint (Cairo / Canvas / PNG)
    loop every 5 s while the applet is enabled
        A->>H: {"applet": "gnome", "timestamp": now}
    end
    loop every 5 s
        N->>H: read, age < 15 s ?
        N->>T: set_hidden(true | false) per tray.native_applet
    end
    A->>H: delete (extension disabled, widget removed)
    N->>T: set_hidden(false): tray icons come back
```

### Duplicate avoidance (applet heartbeat)

When a native applet draws the indicators, the SysTrail tray icons would show them a second
time. The applets therefore publish a heartbeat, `$XDG_RUNTIME_DIR/systrail/applet.json`
(same directory and permissions as the state file, written atomically):

```json
{"applet": "gnome", "pid": 2412, "timestamp": 1797754800.0}
```

* The GNOME extension rewrites it every 5 s while enabled and deletes it in `disable()`; the
  Plasma widget runs `systrail applet-heartbeat kde` every 5 s and `--remove` when it is
  destroyed; the genmon script writes it at each period. `pid` is optional.
* `NativeAppletWatcher` (`ui/appletwatch.py`) reads it every 5 s (`QTimer`) and applies
  `tray.native_applet` through `tray_icons_visible()` (`ui/heartbeat.py`). The same decision is
  taken once before the icons are created (`icons_visible_at_start()`), so that they are never
  shown then hidden at startup. While GNOME is locked (no applet and no tray host) the icons stay
  hidden. `PanelTrayIcon` (`ui/trayicon.py`) closes the D-Bus connection of a hidden icon, which
  Qt 5 leaves open and which the AppIndicator extension would keep showing:

| `tray.native_applet` | Heartbeat younger than 15 s | No heartbeat or older |
|---|---|---|
| `auto` (default, *Automatic*) | tray icons hidden | tray icons shown |
| `always` (*Use the applet only*) | tray icons hidden | tray icons hidden |
| `never` (*Use tray icons only*) | tray icons shown | tray icons shown |

* In `auto`, the icons also stay visible when `state_file` is disabled, since the applet would
  have nothing to draw.
* Hidden icons are kept (`TrayController.set_hidden()`), so they come back instantly when the
  applet is disabled or crashes (heartbeat older than 15 s). A heartbeat timestamp more than
  15 s in the future is ignored.
* The setting is in *Settings > Tray > Native panel applet*, next to *Applet panel width*
  (`tray.applet_width`), or `systrail config set tray.native_applet never`.

Command-line helpers (no running engine needed):

| Command | Purpose |
|---|---|
| `systrail applet-heartbeat NAME [--pid PID] [--remove]` | Write or delete the heartbeat without Qt (Plasma widget, custom scripts) |
| `systrail render-panel --output FILE [--width W] [--height H] [--state FILE]` | Render the mini panels of the state file into a PNG with offscreen Qt (genmon, screenshots); greyed panels when SysTrail is not running |

### GNOME specifics

GNOME Shell has no system tray. On Ubuntu the `ubuntu-appindicators@ubuntu.com` extension is
enabled by default. On Fedora, Debian and RHEL the installer installs the distribution package
of *AppIndicator and KStatusNotifierItem Support*, and enables
`appindicatorsupport@rgcjonas.gmail.com` if it is present and not already enabled. Each
extension it enables is recorded as `gnome-ext-enable`, so the uninstaller disables only what
the installer enabled. A new extension is loaded at the next login on Wayland; on X11,
`Alt+F2`, `r` reloads the shell.

The SysTrail extension metadata declares `shell-version` 45 to 49 (40 to 44 for the legacy
one). The installer picks the variant from `gnome-shell --version`: the ES module extension for
45 and later, the legacy one for 40 to 44, nothing before 40. GNOME Shell refuses to load an
extension that does not list the running version, so on a GNOME newer than the highest declared
version the installer still copies the extension but warns. A newer GNOME needs a new entry in
`metadata.json` once the extension has been checked with it.

Both `extension.js` files share their drawing and indicator code: the blocks between
`// ---- BEGIN SHARED ...` and `// ---- END SHARED ...` are edited in the GNOME 45+ file and
copied into the legacy one by `python3 tools/sync_gnome_extension.py` (`--check` and
`tests/test_ui_applets.py` fail when they differ). Only the imports (`imports.gi`,
`imports.cairo`, `ByteArray` against `gi://` and `cairo` ES modules) and the extension class
differ. The tests also run the shared Cairo drawing block in `gjs` offscreen and check both
files with `node --check`; the shell integration itself (panel, menu, file monitor) is only
exercised in a real GNOME session. Errors are logged to the user journal
(`journalctl --user -b -g SysTrail` on GNOME 42, `journalctl /usr/bin/gnome-shell -b` on newer
versions).

#### Installation check and activation

`scripts/lib/gnome.sh` holds the extension logic shared by `install.sh`, `uninstall.sh` and the
launcher (`systrail-start`):

| Check | How | On failure |
|---|---|---|
| Variant | `gnome-shell --version`: major < 45 → `legacy/`, else the ES module copy; unknown version → ES module copy with a warning | — |
| Copy | `metadata.json` parses (`python3`), its `uuid` is `systrail@systrail.local`, `extension.js` exists | ✗ lines, extension not enabled, Qt tray icons kept |
| Version | the running major is listed in `shell-version` | ✗ line and a hint about the `disable-extension-version-validation` key, which is never set automatically |
| Enable | asked ("Enable the SysTrail GNOME extension (live curves in the top bar)?", default yes; `--gnome-extension=yes\|no`) | Qt tray icons kept |
| State | `gnome-extensions info`, polled up to 10 s: `ENABLED` (GNOME 40-44) or `ACTIVE` (45+) | `ERROR` / `OUT OF DATE`: ✗ with `journalctl --user -b -g systrail` and `journalctl /usr/bin/gnome-shell -b` |
| Heartbeat | once SysTrail runs, `$XDG_RUNTIME_DIR/systrail/applet.json` younger than 15 s (12 s wait) | ✗: the extension does not draw; the tray keeps its icons |

Enabling uses `gnome-extensions enable` when the running shell knows the extension. A fresh copy
is not known until the shell rescans (reload on X11, next login on Wayland), so its uuid is
appended to `org.gnome.shell enabled-extensions` with `gsettings` (the existing list is kept,
the uuid is removed from `disabled-extensions` if present); GNOME loads it at the next scan. If
`org.gnome.shell disable-user-extensions` is `true`, the installer asks before setting it to
`false`. Each change is recorded in the manifest (`gnome-gsettings-enabled`,
`gnome-gsettings-disabled`, `gnome-gsettings-user-extensions`) and `uninstall.sh` reverts
exactly those, after `gnome-extensions disable`. On Wayland the result is "enabled, active after
the next login", which is not a failure. When the extension cannot run, nothing else is needed:
`tray.native_applet = auto` shows the Qt tray icons as long as no fresh heartbeat exists, and
AppIndicator support stays enabled as their host (the installer then says that it is only a
fallback). `systrail-start` repeats the checks at every start and re-enables a disabled
extension (asked; only logged with `--quiet`); `systrail doctor` prints a *GNOME extension* line
(installed, enabled, state, heartbeat) through `systrail/platform/gnome_extension.py`.

On KDE Plasma the installer checks that `kpackagetool6 --list --type Plasma/Applet` lists
`org.systrail.monitor` and prints how to add the widget to a panel (it never edits panels).

### KDE Plasma specifics

The plasmoid requires `X-Plasma-API-Minimum-Version: 6.0` (Plasma 6). The installer reads the
Plasma version from `plasmashell --version` (or, without it, from the `kpackagetool6` /
`kpackagetool5` that is installed). On Plasma 5 it skips the widget with a clear message and
installs nothing with `kpackagetool5`. The tray icons (SNI) work on both versions.

## Start at login

The installer offers two mechanisms (`step_autostart`):

| Mechanism | File | Behavior |
|---|---|---|
| XDG autostart (default) | `~/.config/autostart/systrail.desktop` | Started by the session manager of every desktop. `X-GNOME-Autostart-Delay=5` and `X-KDE-autostart-after=panel` give the panel time to start |
| systemd user unit (`--systemd`) | `~/.config/systemd/user/systrail.service` | `PartOf=` and `Requisite=graphical-session.target`, `Restart=on-failure`, `RestartSec=5`, `NoNewPrivileges=yes`. Restarts SysTrail after a crash. Needs a desktop that imports `DISPLAY` and `WAYLAND_DISPLAY` into the user manager (GNOME, Plasma 5.25 and later, most display managers) |

The XDG entry runs the launcher `systrail-start --quiet` (see
[chapter 15](15-installation-and-packaging.md#launcher-load-and-start-systrailsh)), through
`sh -c` with a fallback to `systrail run` when the launcher is missing (CMake installs). At
login the launcher checks the virtual environment, enables the GNOME extension if it is not
active, starts SysTrail with the `systrail` group active (`sg`) when the RAPL permission is in
the group database but not yet in the session, and writes its messages to
`~/.local/state/systrail/launcher.log`. The systemd unit runs `systrail run` directly.

`systrail.desktop` (application menu entry) and the man page `systrail.1` are installed in
both cases.

## Expected behavior per desktop

| Desktop | Session | Tray | Applet | Notes |
|---|---|---|---|---|
| GNOME 42 (Ubuntu 22.04) | X11, Wayland | SNI (vendor extension) | Legacy shell extension (live curves) | Tray icons hidden while the extension runs (`auto`) |
| GNOME 46 (Ubuntu 24.04) | Wayland, X11 | SNI (vendor extension) | Shell extension | Left click opens the menu (extension behavior) |
| GNOME 47 (Fedora 41) | Wayland | SNI after enabling AppIndicator | Shell extension | Installer enables the extension |
| KDE Plasma 6 | Wayland, X11 | SNI | Plasmoid | |
| KDE Plasma 5 (Debian 12) | X11, Wayland | SNI | Not loaded (Plasma 6 only) | Tray icons work |
| XFCE 4.18 | X11 | SNI or XEmbed | genmon (PNG curves) | Period under 10 s keeps the heartbeat fresh |
| LXDE (lxpanel) | X11 | XEmbed | — | Square icons only; `text` style is most legible at 24 px |
| LXDE | Wayland | none | — | Not supported by lxpanel |

This table is derived from the tray support logic and the applet metadata. The
unit tests check detection (`test_platform_desktop.py`, 32 tests including the 22 recorded
environments of `tests/fixtures/platform/environments.json`), tray support (`test_platform_tray.py`) and the
applet files (`test_ui_applets.py`). They do not start real desktops.
