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

Format (`STATE_VERSION = 1`, built by the pure function `build_state()`):

```json
{
  "version": 1,
  "timestamp": 1797754800.0,
  "language": "en",
  "metrics": {
    "cpu.usage": {"value": 16.2, "text": "16 %", "short": "CPU", "label": "CPU usage",
                  "color": "#3b82f6", "alert": false},
    "cpu.temperature": {"value": 93.0, "text": "93 °C", "short": "TMP",
                        "label": "CPU temperature", "color": "#ef4444", "alert": true}
  },
  "indicators": [{"id": "cpu", "label": "CPU", "metrics": ["cpu.usage"]}],
  "alerts": [{"key": "cpu.temperature",
              "message": "CPU temperature is 93 °C (threshold 90 °C)"}]
}
```

* `text` is already formatted and `label` already translated in the user's language, so the
  applets contain no unit or translation logic.
* `indicators` lists the enabled tray indicators in order, so the applets show the same
  selection as the tray.
* Applets treat a file older than 30 s (`STALE_SECONDS`) as "SysTrail is not running".

## Panel applets

The applets are optional. The tray icons work everywhere a tray exists; the applets add a
compact text view inside panels that have no tray, or where the user prefers text. They are
pure views of the state file: they compute nothing and need no privileges.

| Desktop | Applet | Technology | Installed by `install.sh` |
|---|---|---|---|
| GNOME 45 and later | `systrail@systrail.local` | GNOME Shell extension, ES modules, `Gio` asynchronous file reads every 2 s | Copied to `~/.local/share/gnome-shell/extensions/`, enabled with `gnome-extensions enable` |
| GNOME 40 to 44 | `legacy/systrail@systrail.local` | Same extension with the legacy `imports` API | Chosen by `gnome_shell_major()` |
| KDE Plasma 6 | `org.systrail.monitor` | Plasmoid (QML, `PlasmoidItem`), reads the file with the `Plasma5Support` *executable* data engine (`cat`) every 2 s | `kpackagetool6 --type Plasma/Applet --install` (or `--upgrade`) |
| XFCE | `systrail-genmon` | Python script for the **Generic Monitor** (genmon) plugin: prints Pango markup `<txt>`, `<tool>` and `<txtclick>` | Installed to `~/.local/bin/systrail-genmon`; the user adds a Generic Monitor item with a 2 s period |
| LXDE, LXQt | none | lxpanel's System Tray (XEmbed) or LXQt's Status Notifier shows the tray icons | Nothing to install |

Each applet shows the enabled indicators with their colors, turns a value red when its metric is
in alert, lists every metric in its popup or tooltip, and opens the dashboard on click
(`systrail dashboard`, which forwards the request to the running instance; see the
[single instance sequence](04-sequence-diagrams.md#second-instance-forwards-a-command)).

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

`systrail.desktop` (application menu entry) and the man page `systrail.1` are installed in
both cases.

## Expected behavior per desktop

| Desktop | Session | Tray | Applet | Notes |
|---|---|---|---|---|
| GNOME 46 (Ubuntu 24.04) | Wayland, X11 | SNI (vendor extension) | Shell extension | Left click opens the menu (extension behavior) |
| GNOME 47 (Fedora 41) | Wayland | SNI after enabling AppIndicator | Shell extension | Installer enables the extension |
| KDE Plasma 6 | Wayland, X11 | SNI | Plasmoid | |
| KDE Plasma 5 (Debian 12) | X11, Wayland | SNI | Not loaded (Plasma 6 only) | Tray icons work |
| XFCE 4.18 | X11 | SNI or XEmbed | genmon | |
| LXDE (lxpanel) | X11 | XEmbed | — | `text` style is most legible at 24 px |
| LXDE | Wayland | none | — | Not supported by lxpanel |

This table is derived from the tray support logic and the applet metadata. The
unit tests check detection (`test_platform_desktop.py`, 32 tests including the 22 recorded
environments of `tests/fixtures/platform/environments.json`), tray support (`test_platform_tray.py`) and the
applet files (`test_ui_applets.py`). They do not start real desktops.
