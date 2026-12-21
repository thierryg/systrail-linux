# SysTrail on LXDE / LXQt

No applet is needed: lxpanel shows the SysTrail Qt tray icons through its **System Tray**
plugin (XEmbed), and the LXQt panel through its **Status Notifier** / **System Tray** plugins.

If no icon appears:

1. Right-click the panel, *Add / Remove Panel Items*, *Add*, choose **System Tray**
   (LXDE) or **Status Notifier Plugin** (LXQt).
2. Restart SysTrail (`systrail run`): the icons are created when the tray becomes available,
   SysTrail waits up to 30 seconds for it at login.

lxpanel draws tray icons at the panel height (often 24 px): the SysTrail mini graphs stay
readable, the *text* indicator style (*Settings > Tray > Style*) is the most legible at that size.

## No live curves in lxpanel

lxpanel only offers the XEmbed **System Tray**, which embeds square icons at the panel height:
the wide live mini panels of the GNOME, Plasma and XFCE applets (see `../README.md`) cannot be
shown, and lxpanel has no generic "command output" plugin that displays an image. The SysTrail
tray icons are therefore the only panel view on LXDE: there is no applet heartbeat, so they
always stay visible (keep *Settings > Tray > Native panel applet* on *Automatic* or *Use tray
icons only*; *Use the applet only* would hide everything). On LXQt the Status Notifier plugin
shows the same square icons. The **Metric curves** popup (left click with
`tray.click_action = "curves"`, or `systrail curves`) gives larger curves on demand.
