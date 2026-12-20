# SysTrail plasmoid for KDE Plasma

On KDE Plasma the SysTrail tray icons already appear in the system tray (StatusNotifierItem):
no applet is needed. This plasmoid is an optional alternative that shows the indicator values as
colored text directly in a panel, and every collected metric in its popup.

It reads the state file written by the running tray application
(`$XDG_RUNTIME_DIR/systrail/state.json`) every 2 seconds with the `executable` data engine of
`org.kde.plasma.plasma5support` (running `cat`). Keep SysTrail running with *Settings > General >
Write the state file read by desktop applets* enabled.

## Installation (Plasma 6, per user)

```sh
kpackagetool6 --type Plasma/Applet --install org.systrail.monitor
# upgrade: kpackagetool6 --type Plasma/Applet --upgrade org.systrail.monitor
# remove:  kpackagetool6 --type Plasma/Applet --remove org.systrail.monitor
```

Then right-click the panel, *Add Widgets…*, and search for *SysTrail*.

## Plasma 5 compatibility

The package targets Plasma 6 (Qt 6, `PlasmoidItem`, `Plasma5Support`, `metadata.json` with
`X-Plasma-API-Minimum-Version: 6.0`). Plasma 5 (for example Debian 12, Ubuntu 22.04 Kubuntu,
RHEL 9) cannot load it: it needs `import org.kde.plasma.core 2.0 as PlasmaCore`,
`PlasmaCore.DataSource` instead of `Plasma5Support.DataSource`, `Item` with
`Plasmoid.compactRepresentation` instead of `PlasmoidItem`, and `kpackagetool5`. On Plasma 5 use
the SysTrail tray icons, which work out of the box in the Plasma 5 system tray. `install.sh`
detects Plasma 5 (`plasmashell --version`) and skips the widget with a message.
