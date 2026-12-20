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
