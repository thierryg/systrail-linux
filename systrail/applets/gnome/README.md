# SysTrail GNOME Shell extension

GNOME Shell has no system tray by default, so the SysTrail tray icons are only visible with the
*AppIndicator and KStatusNotifierItem Support* extension. This extension is a lighter
alternative: it shows the SysTrail indicators (colored values) directly in the top bar and lists
every collected metric in its menu.

It is a pure view of the state file written by the running tray application
(`$XDG_RUNTIME_DIR/systrail/state.json`, refreshed at each poll): keep SysTrail running with
*Settings > General > Write the state file read by desktop applets* enabled.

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

Log out and back in (Wayland) or press `Alt+F2`, `r` (X11), then:

```sh
gnome-extensions enable systrail@systrail.local
```

Remove it with `gnome-extensions uninstall systrail@systrail.local`.

The *Open dashboard* menu entry runs `systrail dashboard`, which raises the dashboard window of
the running instance.
