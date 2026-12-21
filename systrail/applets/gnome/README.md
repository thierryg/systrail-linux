# SysTrail GNOME Shell extension

GNOME Shell has no system tray by default: the SysTrail tray icons are only visible through the
*AppIndicator and KStatusNotifierItem Support* extension (enabled by default on Ubuntu), which
draws them as small squares. This extension draws **live curves** directly in the top bar
instead: one mini Grafana-like panel per enabled SysTrail indicator (gradient curve, second
metric as a second line, dashed red threshold, label and value, red blinking border on alert,
greyed "—" when SysTrail is not running). Its menu shows a larger curve per indicator with the
min/max of the window, then **Dashboard**, **Metric curves** and **Settings…**.

It is a pure view of the state file written by the running tray application
(`$XDG_RUNTIME_DIR/systrail/state.json`, watched with `Gio.FileMonitor`): keep SysTrail running
with *Settings > General > Write the state file read by desktop applets* enabled. While the
extension is enabled it writes `$XDG_RUNTIME_DIR/systrail/applet.json` every 5 seconds, and
SysTrail hides its own tray icons (*Settings > Tray > Native panel applet*: *Automatic*); they
come back when the extension is disabled. The width of each mini panel is *Settings > Tray >
Applet panel width* (`tray.applet_width`).

| Folder | GNOME Shell versions | Distributions (examples) |
|---|---|---|
| `systrail@systrail.local/` | 45, 46, 47, 48, 49 (ES modules) | Ubuntu 24.04+, Fedora 39+, Debian 13 |
| `legacy/systrail@systrail.local/` | 40 to 44 (`imports` API) | Ubuntu 22.04 (42), Debian 12 (43), RHEL 9 (40) |

## Installation (per user)

```sh
v=$(gnome-shell --version | grep -o '[0-9]\+' | head -1)
src=systrail@systrail.local
[ "$v" -lt 45 ] && src=legacy/systrail@systrail.local
mkdir -p ~/.local/share/gnome-shell/extensions
cp -r "$src" ~/.local/share/gnome-shell/extensions/systrail@systrail.local
```

Log out and back in (Wayland) or press `Alt+F2`, `r`, Enter (X11), then:

```sh
gnome-extensions enable systrail@systrail.local
gnome-extensions info systrail@systrail.local     # State: ENABLED (ACTIVE on GNOME 42)
```

To update an installed copy, copy the folder again, then disable and enable the extension (or
reload the shell on X11). Errors go to the journal: `journalctl --user -b -g SysTrail`
(GNOME 42) or `journalctl /usr/bin/gnome-shell -b`.

## Development

Both `extension.js` files share their drawing and indicator code between
`// ---- BEGIN SHARED ...` and `// ---- END SHARED ...` markers. Edit the GNOME 45+ file, then
run `python3 tools/sync_gnome_extension.py` to copy the blocks into the legacy file
(`tests/test_ui_applets.py` checks that they are identical, parses both files with
`node --check` and renders the Cairo drawing code with `gjs`).

Remove it with `gnome-extensions uninstall systrail@systrail.local`.

The menu entries run `systrail dashboard`, `systrail curves` and `systrail settings`, which open
the window in the running instance.
