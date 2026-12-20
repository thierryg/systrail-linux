# SysTrail on XFCE

The SysTrail tray icons appear in the XFCE *Status Tray Plugin* (or the older *Notification
Area*): no applet is required. To also show the values as colored text in a panel, use the
Generic Monitor plugin with the `systrail-genmon` script.

1. Install the plugin: `xfce4-genmon-plugin` (Debian, Ubuntu, Mint, Fedora) or
   `xfce-extra/xfce4-genmon-plugin` (Gentoo).
2. Copy the script: `install -m 755 systrail-genmon ~/.local/bin/systrail-genmon`.
3. Right-click the panel, *Panel > Add New Items…*, add *Generic Monitor*, open its properties:
   - Command: `~/.local/bin/systrail-genmon`
   - Label: unchecked
   - Period: `2` seconds
   - (genmon >= 4.1) enable *Use markup* if present.

Clicking the text opens the SysTrail dashboard (`systrail dashboard`). The script only reads
`$XDG_RUNTIME_DIR/systrail/state.json`, written by the running tray application when *Settings >
General > Write the state file read by desktop applets* is enabled.
