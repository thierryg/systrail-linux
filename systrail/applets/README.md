# SysTrail desktop applets

SysTrail draws its live metrics as tray icons (one per indicator) which work on every desktop
with a system tray. These optional applets show the same indicators natively in desktop panels.
They read the state file written by the running tray application at each poll
(`$XDG_RUNTIME_DIR/systrail/state.json`, see `docs/dev/CONTRACTS.md`) and never collect metrics
themselves.

| Desktop | Folder | Notes |
|---|---|---|
| GNOME 45-49 | `gnome/systrail@systrail.local` | ES-module extension |
| GNOME 40-44 | `gnome/legacy/systrail@systrail.local` | Ubuntu 22.04, Debian 12, RHEL 9 |
| KDE Plasma 6 | `kde/org.systrail.monitor` | plasmoid; Plasma 5 uses the tray icons |
| XFCE | `xfce/systrail-genmon` | Generic Monitor script |
| LXDE / LXQt | `lxde/README.md` | tray icons through the System Tray plugin |

Each folder has a README with its installation steps.
