# 11. User Interface

The user interface has two levels. The **tray icons** are always visible and are drawn from
scratch at every poll. The **windows** (dashboard, settings, logs, inventory) are created on
first use and refreshed only while visible. All UI code is in `systrail/ui/`. It is the only
package that imports Qt, through the `ui/qt.py` compatibility layer.

## Tray rendering pipeline

![Tray icon styles](assets/screenshots/tray-styles.png)

*Icon styles `graph`, `bar`, `gauge` and `text`, with one and two series, on a dark and a
light panel (generated with `IconRenderer`).*

At each `samples` signal, `TrayController.refresh()` repaints every enabled indicator:

```mermaid
flowchart LR
    H["History<br/>(ring buffers)"] --> BS["build_series()<br/>window_points(now - window_s)<br/>color, unit, threshold, maximum, details"]
    C["AppConfig<br/>tray, metrics"] --> BS
    BS --> M["IconModel<br/>style, label, series, size,<br/>alert, blink_on, paused, theme"]
    AT["AlertTracker"] --> M
    M --> R["IconRenderer.render()"]
    R --> L1["background<br/>rounded panel"]
    L1 --> L2["style layer<br/>graph / bar / gauge / text"]
    L2 --> L3["pause overlay"]
    L3 --> L4["alert border"]
    L4 --> P["QPixmap 64 px"]
    P --> I["QSystemTrayIcon.setIcon()<br/>setToolTip(tooltip_text())"]
```

1. **Series.** `build_series(history, config, key, start)` returns a `Series`: the points of
   the time window, the metric color, unit and catalog maximum, the threshold (`ThresholdMark`)
   when it is enabled, and the details of the latest sample.
2. **Model.** `TrayController.model_for(indicator, now, alerts)` builds an `IconModel`
   dataclass. It is a pure value, so `test_ui_render.py` renders models offscreen and checks
   pixel colors.
3. **Rendering.** `IconRenderer.render(model)` paints a transparent `QImage` of `icon_size`
   pixels (64 by default, at least 16) with antialiasing:
   * *background*: a rounded rectangle in the theme panel color (alpha 235);
   * *style layer* (Strategy, `_styles` dictionary):

     | Style | Drawing |
     |---|---|
     | `graph` | Label at the top left, smooth line (`smooth_path`, quadratic curves through the midpoints) with a vertical gradient area fill (`area_path`, `vertical_gradient`), thin red threshold line, current value(s) in large bold text fitted to the free space (`fit_font`) |
     | `bar` | One vertical level bar per series, threshold tick, value next to the bars |
     | `gauge` | 270° ring with the value arc in the metric color (red when breached), threshold tick, value in the center and label below |
     | `text` | Label and value(s) only, as large as possible |

   * *pause overlay*: dims the icon and draws two pause bars;
   * *alert border*: red rounded border (`ALERT_COLOR = #f2495c`) while `alert and blink_on`.
4. **Scaling.** Fixed-range metrics (percent, temperatures) use their catalog maximum.
   Autoscaled metrics use `scale_max()`, a "nice" ceiling (1, 2, 2.5, 5 × 10ⁿ, or binary steps
   for bytes) above the peak and the threshold. The scale therefore does not jump at every
   small change.
5. **Tooltip.** `tooltip_text()` gives, per series, the current value, min, average and max over
   the window, the top four details (busiest cores, fullest mount points, hottest sensors) and
   the alert message.
6. **Two series.** An indicator with two metrics (disk read and write, network in and out, CPU
   and GPU temperature) draws both series in their colors and stacks the two values.

The tray host scales the 64 px image to the panel size (typically 22 to 48 px). Rendering at
64 px keeps the text sharp on HiDPI panels.

### Icon order and lifecycle

Tray hosts place icons in creation order. `TrayController.sync_icons()` compares the wanted
order of enabled indicators with the current one. If indicators were only removed, it deletes
those icons. If the order changed or an indicator was inserted, it recreates every icon to
restore the configured order. A new `QSystemTrayIcon` gets a transparent placeholder first,
because Qt refuses to show an icon-less tray item.

### Menu and activation

`TrayMenuBuilder.build(config, paused, menu)` fills one `QMenu` shared by all icons:
**Dashboard** (bold, default action), **Metric curves**, **System inventory**, **Kernel and system logs**, an
**Indicators** submenu with one checkable entry per indicator, **Settings…**, **Pause
monitoring** or **Resume monitoring**, **About SysTrail**, **Quit**. The menu is rebuilt when
the configuration or the language changes.

**About SysTrail** (also the **ⓘ** button of the dashboard toolbar) shows the version, the license,
the address of the Git repository, the configuration and state file paths and the diagnostics.

| Activation | Action |
|---|---|
| Left click (`Trigger`) | Open or raise the dashboard, or toggle the metric curves popup when `tray.click_action` is `curves` |
| Double click | Open or raise the dashboard |
| Middle click | Open the settings |
| Right click | Context menu (handled by the tray host) |

On GNOME with the AppIndicator extension, and on some StatusNotifierItem hosts, a left click
opens the menu instead of activating the icon. This is a host choice; the **Dashboard** menu
entry is always available.

### Metric curves popup

Optional view of every metric as a curve, directly from the tray (`systrail/ui/popup.py`):

![Metric curves popup](assets/screenshots/curves-popup.png)

- `CurvesPopup` is a frameless `Qt.Popup` window: one `CurveRow` per metric with its color
  swatch, label, current value (red when breaching), a sparkline (smooth line, gradient fill,
  thin red threshold line) over `tray.curves_window_s`, and min/max. It closes on Escape, on a
  click outside, or from its **Dashboard** and **⚙** (settings) buttons.
- Metrics: `curve_keys()` returns `tray.curves_metrics` in catalog order, or every collected
  metric when the list is empty, minus the metrics this machine cannot produce. The height
  follows the number of rows up to 75 % of the screen, then the list scrolls.
- Opening: the **Metric curves** tray menu entry, a left click when `tray.click_action` is
  `curves` (Settings → Tray → *Metric curves in the tray*), or `systrail curves` (forwarded to
  the running instance through the `curves` single-instance command).
- Position: `popup_position()` places it under a top-bar icon or above a bottom-panel icon,
  using the icon geometry when the tray host reports it (XEmbed) and the mouse cursor
  otherwise, clamped to the available screen area.
- Updates: refreshed at each poll while visible only; rebuilt by `apply_config()` when the
  configuration or the language changes.

### Live curves in the desktop panel

SNI/AppIndicator hosts draw tray icons as small squares, so the GNOME Shell extension, the
KDE Plasma widget and the XFCE genmon script can draw wider **live mini panels** directly in
the desktop panel instead, from the `history` of the state file:

![Live mini panels](assets/screenshots/applet-curves.png)

While such an applet runs it publishes a heartbeat and `NativeAppletWatcher` hides the tray
icons (`tray.native_applet`: *Automatic*, *Use the applet only*, *Use tray icons only*, in
Settings → Tray → *Native panel applet*; panel width in *Applet panel width*). See
[chapter 12](12-desktop-integration.md#panel-applets) for the applets, the heartbeat protocol
and the `systrail render-panel` / `systrail applet-heartbeat` commands.

## Dashboard

![Dashboard, dark theme](assets/screenshots/dashboard.png)

`DashboardWindow` (`ui/dashboard.py`) is a Grafana-like grid of panels. It owns no data: at
every poll it rebuilds the series of each panel from the shared `History`, but only while it is
visible.

![Dashboard, light theme](assets/screenshots/dashboard-light.png)

### Panels

All panels derive from `PanelWidget` (`ui/widgets/base.py`). The base class paints the frame,
the header (title, red alert dot), the "No data" state and the edit buttons. It calls
`paint_content()` for the body (Template Method). `render_image(width, height)` paints a panel
into a `QImage` without a window, which the tests and the screenshot generator use.

| Type | Class | Content |
|---|---|---|
| `timeseries` | `TimeseriesPanel` | Y axis with round ticks (`axis_ticks`), time axis with clock labels (`time_ticks`), smooth lines with gradient fill, thin red threshold lines (`draw_threshold_line`; also for a disabled alert, when the limit is inside the scale) with a tinted breach zone for active alerts, legend table with last, min and max. A crosshair shows the values under the mouse (`hover_time`, `hover_values`) |
| `gauge` | `GaugePanel` | Arc gauge with the value in the metric color, green track up to the threshold and red beyond, min and max labels |
| `stat` | `StatPanel` | Large current value per metric with the change over the range (`▲ 0.3 W`) and a sparkline |
| `bargauge` | `BarGaugePanel` | One horizontal bar per metric or per detail entry (for example each mount point of `filesystem.usage`), sorted, with the threshold marker |

### Layout and editing

* **Tabs.** The panels are grouped in tabs (`dashboard.tabs`, `PanelConfig.tab`): *Overview*,
  *CPU and memory*, *Storage and network*, *Temperature and power* and *System* by default
  (30 panels, see the configuration reference). A `QTabBar` under the toolbar switches tabs
  (also `Ctrl+PgDown` / `Ctrl+PgUp`, `Ctrl+Tab` / `Ctrl+Shift+Tab`); only the panels of the
  current tab are built and refreshed. The tab shown is remembered in `dashboard.current_tab`;
  that quiet save does not rebuild the window when the configuration round trip comes back
  (`DashboardWindow._same_layout()`). In edit mode tabs can be added (**＋**), renamed (double
  click or context menu), reordered (drag, or *Move left/right*) and removed with their
  panels after confirmation (the last tab cannot be removed); the panel editor has a **Tab**
  field to move a panel to another tab. `DashboardModel` validates every tab operation
  (`add_tab`, `rename_tab`, `remove_tab`, `move_tab`, `set_current_tab`,
  `move_panel_to_tab`); moving a panel only reorders it within its tab. Configuration files
  written before tabs existed are migrated on load: the default tabs are added, known panels
  go to their default tab, other panels to *Overview*, and the default panels of the new tabs
  are appended once.
* **External tools.** A bar under the tabs starts programs related to the current tab
  (`ui/tools.py`, table `TOOLS`). Programs run detached, without root privileges, and nothing
  is cleaned without an action of the user in the program. Text programs open in the first
  terminal emulator found.

  | Tab | Programs |
  |---|---|
  | *Storage and network* | Baobab, Nautilus, ncdu and BleachBit (always shown; a message names the package when one is missing), GNOME Disks |
  | *CPU and memory* | htop, nvtop, GNOME System Monitor |
  | *Temperature and power* | GNOME Power Statistics |
  | *System* | htop, GNOME System Monitor |
  | *System logs* | GNOME Logs |

  Except for the first four, a program is shown only when it is installed.
* **System logs tab.** The last tab is fixed and is not stored in the configuration. It shows
  the files of `/var/log` live, see [chapter 9](09-logs.md#dashboard-system-logs-tab). It
  leaves the tab bar while the layout is edited.
* **Grid.** `dashboard.columns` columns (4 by default). Each panel spans `width` columns (1 to
  4). `layout_grid()` flows the panels left to right and starts a new row when a panel does not
  fit.
* **Time range.** *Last 1 min, 5 min, 15 min, 1 h, 6 h, 24 h* (`RANGES_S`). Only ranges covered
  by the history are offered: `available_ranges(interval_s × history_size)`. With the defaults
  (2 s × 900 polls = 30 min) the choices are 1, 5 and 15 min; the 1 min range is always
  offered.
* **Edit mode.** *Edit dashboard* shows move, edit and remove buttons on each panel. *Add
  panel* and *Edit* open `PanelEditorDialog`: title, tab, type, width and metrics, chosen in a
  family tree with up to 8 metrics.
* **Persistence.** Each edit goes through `DashboardModel` (validation, new id generation,
  immutable copies). The window applies it at once and calls `on_change(DashboardConfig)`,
  which is `SysTrailApp.save_dashboard()`. The configuration is saved and the `CONFIG`
  round trip applies it to the other components.

### Responsive grid

The dashboard adapts to the window width like a Grafana dashboard does:

- `dashboard.columns` is the **maximum** number of grid columns, used on wide windows. The
  columns actually used come from `effective_columns()` (`systrail/ui/dashmodel.py`): no column
  is ever narrower than `MIN_COLUMN_WIDTH` (300 px), down to a single column.
- `responsive_layout()` scales each panel width proportionally: a panel spanning 2 of 4
  configured columns spans 1 of 2 effective columns; with one column every panel is full width.
  The panel order never changes.
- `DashboardWindow` watches the viewport size (event filter on the scroll area) and calls
  `relayout()`, which moves the **existing** panel widgets in the `QGridLayout` (no widget is
  recreated, so hover state and data stay) and does nothing when the number of effective
  columns did not change. The horizontal scroll bar is disabled; panels scroll vertically.
- Narrow time series panels keep only the "Last" value in their legend
  (`legend_columns()`, below 340 px); gauges and stat panels scale their fonts to their size.
- The toolbar moves the buttons that no longer fit into the Qt toolbar overflow menu; the
  window can shrink to 360 × 320 px.

| Viewport width | Columns (with `columns = 4`) |
|---|---|
| ≥ 1244 px | 4 |
| 936 – 1243 px | 3 |
| 628 – 935 px | 2 |
| < 628 px | 1 |

### Themes

`resolve_theme(config.theme)` returns `DARK` (Grafana-like, the default) or `LIGHT`. With
`auto`, SysTrail follows `GTK_THEME` (a `:dark` suffix or `-dark` in the name), then the color
scheme reported by the platform (`QStyleHints.colorScheme()`, Qt 6.5 and later), then the
lightness of the desktop's Qt palette, and falls back to dark. The desktop palette is captured
before `apply_theme()` replaces the application palette with SysTrail's own, so `auto` keeps
following the desktop. `apply_theme(widget, theme)` sets a `QPalette` for input widgets and a
style sheet for the frames. The dashboard, settings, log and inventory windows follow the
theme.

The tray icons use `tray.icon_theme(config.theme)` (`render.theme_for_panel`): `light` and
`dark` are explicit, `auto` follows the desktop color scheme, because no tray protocol exposes
the panel background. `TrayController` repaints the icons when the palette changes:
`QStyleHints.colorSchemeChanged` (Qt 6.5 and later) and the `ApplicationPaletteChange` event
(every Qt version) trigger `on_theme_changed()`, which repaints only if the palette changed.

## Settings

`SettingsDialog` (`ui/settings.py`) edits a copy of the configuration in five pages. Each page
is a `SettingsPage` with `load(config)` and `store(config)`.

![Settings, metrics page](assets/screenshots/settings.png)

| Page | Content |
|---|---|
| General | Language (Automatic plus the 11 languages in their own script), theme, polling interval, history size (with the resulting time span), state file for applets |
| Metrics | One row per metric, grouped by family: enabled, color (`ColorButton` with `QColorDialog`), alert, comparator, threshold, hold time, cooldown, hysteresis, notify, beep, voice, message. Units are shown in friendly multiples (MiB, MiB/s); untouched values are kept exactly (no rounding). Metrics that are unavailable on this machine are grey and italic, with the reason in the tooltip |
| Tray | Ordered list of indicators (add, remove, move up and down) and the editor: shown, label, first and second metric, style, show value; icon size, time window, threshold line, blink on alert |
| Alerts | Desktop notifications (enable, urgency, display time), soft beep (enable, frequency, duration, volume, repeat), voice (enable, engine among those available, Piper model, Kokoro model and voices, Kokoro voice, speed, volume). Each block has a **Test** button |
| Logs | Kernel and syslog switches, source (auto, journal, files), file lists, maximum lines, default priority, backlog |

![Settings, general page](assets/screenshots/settings-general.png)

![Settings, tray page](assets/screenshots/settings-tray.png)

![Settings, alerts page](assets/screenshots/settings-alerts.png)

![Settings, logs page](assets/screenshots/settings-logs.png)

### Live application

**Apply** and **OK** call `result_config()`, which copies the base configuration and lets each
page store its widgets, then call `on_apply(config)`, which is `ConfigStore.save`. The store
writes the file and notifies its listener. `SysTrailApp.apply_config()` then reconfigures
everything without restart:

| Change | Effect |
|---|---|
| Polling interval | `MonitorEngine.set_interval()` wakes the engine thread; the new period applies at once |
| Metric enabled, indicator or panel metrics | `set_active_keys(needed_keys())`: collectors start or stop being polled at the next poll |
| History size | `History.resize()` keeps the most recent samples |
| Thresholds, alert outputs | `AlertPipeline.update_config()` (see [chapter 8](08-alerting.md)) |
| Colors, styles, labels, indicator order | `TrayController.update_config()` rebuilds the menu and icons |
| Language | `set_language()`; the translator's listeners rebuild the tray menu; open windows retranslate |
| Theme | Windows re-apply the theme; the tray icons switch between the light and dark icon palettes (`tray.icon_theme`) |
| Log settings | `restart_logs()` when the follower runs |
| State file switch | `StateFileWriter.enabled`; the file is removed when disabled |

The same `apply_config()` runs for changes made outside the tray (`systrail config set`, a text
editor): `ConfigWatcher` (`ui/configwatch.py`) watches the file and its directory (an atomic
rename replaces the watched inode) and the command line also sends `reload-config` through the
single-instance socket. See the
[external configuration change sequence](04-sequence-diagrams.md#external-configuration-change).
A `--lang` session override (`systrail --lang de run`) takes precedence over the configured
language until the tray quits.

**Restore Defaults** loads `AppConfig()` into the pages; nothing is saved until Apply or OK. An
error during save (read-only file system, for example) is shown in the dialog and the running
configuration is unchanged.

## Log viewer and inventory windows

See [chapter 9](09-logs.md#log-window) and [chapter 10](10-inventory.md#inventory-window).

## Screenshots

`tools/screenshots.py` regenerates every image of this documentation offscreen
(`QT_QPA_PLATFORM=offscreen`) with the real widgets:

* a 15-minute synthetic `History` with realistic shapes: CPU bursts with matching temperature,
  slowly growing memory, disk and network bursts, GPU activity, power following the load;
* a temporary `XDG_CONFIG_HOME`, so the user's configuration is never read or written;
* the inventory of the `tests/fixtures/inventory/dell-precision` fixture tree, a fixed host name
  and hand-written log records, so no information about the build machine appears.

```console
$ .venv/bin/python tools/screenshots.py            # writes docs/assets/screenshots/*.png
```

| File | Content |
|---|---|
| `tray.png` | Default indicators, an icon in alert and a paused icon |
| `tray-styles.png` | The four styles with one and two series, dark and light |
| `applet-curves.png` | Live mini panels of the native applets (`systrail render-panel`), one in alert |
| `dashboard.png`, `dashboard-light.png` | Default dashboard in both themes, CPU panel in alert |
| `settings.png` | Metrics page |
| `settings-general.png`, `settings-tray.png`, `settings-alerts.png`, `settings-logs.png` | Other settings pages |
| `logs.png` | Log viewer with a problem banner |
| `inventory.png` | Inventory tree |
| `wizard.png` | Real output of a scripted `systrail wizard` run, drawn as a terminal window (the 41 single-metric choices are elided) |

The setup wizard is a terminal program; its flow is described in
[chapter 15](15-installation-and-packaging.md#setup-wizard).
