# SysTrail desktop applets

SysTrail draws its live metrics as tray icons (one per indicator) which work on every desktop
with a system tray. Tray hosts force small square icons, so these optional applets draw the same
indicators natively in desktop panels as wider **live curves** (one mini panel per indicator:
curve, threshold, value, alert border). While an applet is active it writes a heartbeat
(`$XDG_RUNTIME_DIR/systrail/applet.json`) and SysTrail hides its tray icons
(`tray.native_applet = auto`; `never` keeps them, `always` hides them for good).
They read the state file written by the running tray application at each poll
(`$XDG_RUNTIME_DIR/systrail/state.json`, see `docs/dev/CONTRACTS.md`) and never collect metrics
themselves.

| Desktop | Folder | Notes |
|---|---|---|
| GNOME 45-49 | `gnome/systrail@systrail.local` | ES-module extension, Cairo curves |
| GNOME 40-44 | `gnome/legacy/systrail@systrail.local` | Ubuntu 22.04, Debian 12, RHEL 9 |
| KDE Plasma 6 | `kde/org.systrail.monitor` | plasmoid, QML Canvas curves; Plasma 5 uses the tray icons |
| XFCE | `xfce/systrail-genmon` | Generic Monitor script, PNG from `systrail render-panel` |
| LXDE / LXQt | `lxde/README.md` | square tray icons only (System Tray plugin) |

Each folder has a README with its installation steps.
