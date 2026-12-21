# SysTrail plasmoid for KDE Plasma

On KDE Plasma the SysTrail tray icons already appear in the system tray (StatusNotifierItem),
as small squares. This plasmoid draws **live curves** directly in a panel instead: one mini
panel per enabled indicator (QML `Canvas`: gradient curve, second metric, dashed threshold,
label and value, blinking red border on alert), and in its popup a larger curve per indicator
with min/max, the active alerts and Dashboard / Metric curves / Settings buttons.

It reads the state file written by the running tray application
(`$XDG_RUNTIME_DIR/systrail/state.json`) every second with the `executable` data engine of
`org.kde.plasma.plasma5support` (running `cat`). Keep SysTrail running with *Settings > General >
Write the state file read by desktop applets* enabled. Every 5 seconds the widget runs
`systrail applet-heartbeat kde` (and `--remove` when it is removed), so that SysTrail hides its
duplicate tray icons (*Settings > Tray > Native panel applet*); `systrail` must be in the
`PATH` of plasmashell (`~/.local/bin` with the installer).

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
