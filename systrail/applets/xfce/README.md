# SysTrail on XFCE

The SysTrail tray icons appear in the XFCE *Status Tray Plugin* (or the older *Notification
Area*) as small squares. To show **live curves** in a panel instead (one mini panel per
indicator), use the Generic Monitor plugin with the `systrail-genmon` script: at each period it
runs `systrail render-panel` (offscreen Qt, no window) to draw
`$XDG_RUNTIME_DIR/systrail/panel.png` and genmon displays the picture.

1. Install the plugin: `xfce4-genmon-plugin` (Debian, Ubuntu, Mint, Fedora) or
   `xfce-extra/xfce4-genmon-plugin` (Gentoo).
2. Copy the script: `install -m 755 systrail-genmon ~/.local/bin/systrail-genmon`.
3. Right-click the panel, *Panel > Add New Items…*, add *Generic Monitor*, open its properties:
   - Command: `~/.local/bin/systrail-genmon`
   - Label: unchecked
   - Period: `2` seconds (keep it under 10 seconds, see below)
   - (genmon >= 4.1) enable *Use markup* if present.

Clicking the picture opens the SysTrail metric curves popup (`systrail curves`); the tooltip
lists every metric. The script also refreshes the applet heartbeat
(`$XDG_RUNTIME_DIR/systrail/applet.json`) so that SysTrail hides its duplicate tray icons
(*Settings > Tray > Native panel applet*); a heartbeat older than 15 seconds is ignored, hence
the short period.

Environment variables (set them in the genmon command, e.g.
`env SYSTRAIL_GENMON_HEIGHT=28 ~/.local/bin/systrail-genmon`):

| Variable | Default | Meaning |
|---|---|---|
| `SYSTRAIL_GENMON_HEIGHT` | `24` | Picture height in pixels (match the panel size) |
| `SYSTRAIL_GENMON_MODE` | `image` | `text` prints colored values instead of the picture |
| `SYSTRAIL_COMMAND` | `systrail` | Command used to run `render-panel` |

Without a working `systrail render-panel` (no Qt binding) the script falls back to colored text.
Rendering costs one short Python + Qt start per period (about 0.2 s of CPU); use the text mode
on very slow machines. The script only reads `$XDG_RUNTIME_DIR/systrail/state.json`, written by
the running tray application when *Settings > General > Write the state file read by desktop
applets* is enabled.
