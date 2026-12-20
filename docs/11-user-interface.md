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
     | `graph` | Label at the top left, smooth line (`smooth_path`, quadratic curves through the midpoints) with a vertical gradient area fill (`area_path`, `vertical_gradient`), dashed threshold line, current value(s) in large bold text fitted to the free space (`fit_font`) |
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
**Dashboard** (bold, default action), **System inventory**, **Kernel and system logs**, an
**Indicators** submenu with one checkable entry per indicator, **Settings…**, **Pause
monitoring** or **Resume monitoring**, **About SysTrail**, **Quit**. The menu is rebuilt when
the configuration or the language changes.

| Activation | Action |
|---|---|
| Left click (`Trigger`) or double click | Open or raise the dashboard |
| Middle click | Open the settings |
| Right click | Context menu (handled by the tray host) |

On GNOME with the AppIndicator extension, and on some StatusNotifierItem hosts, a left click
opens the menu instead of activating the icon. This is a host choice; the **Dashboard** menu
entry is always available.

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
| `timeseries` | `TimeseriesPanel` | Y axis with round ticks (`axis_ticks`), time axis with clock labels (`time_ticks`), smooth lines with gradient fill, dashed threshold lines with a tinted breach zone, legend table with last, min and max. A crosshair shows the values under the mouse (`hover_time`, `hover_values`) |
| `gauge` | `GaugePanel` | Arc gauge with the value in the metric color, green track up to the threshold and red beyond, min and max labels |
| `stat` | `StatPanel` | Large current value per metric with the change over the range (`▲ 0.3 W`) and a sparkline |
| `bargauge` | `BarGaugePanel` | One horizontal bar per metric or per detail entry (for example each mount point of `filesystem.usage`), sorted, with the threshold marker |

### Layout and editing

* **Grid.** `dashboard.columns` columns (4 by default). Each panel spans `width` columns (1 to
  4). `layout_grid()` flows the panels left to right and starts a new row when a panel does not
  fit.
* **Time range.** *Last 1 min, 5 min, 15 min, 1 h, 6 h, 24 h* (`RANGES_S`). Only ranges covered
  by the history are offered: `available_ranges(interval_s × history_size)`. With the defaults
  (2 s × 900 polls = 30 min) the choices are 1, 5 and 15 min; the 1 min range is always
  offered.
* **Edit mode.** *Edit dashboard* shows move, edit and remove buttons on each panel. *Add
  panel* and *Edit* open `PanelEditorDialog`: title, type, width and metrics, chosen in a
  family tree with up to 8 metrics.
* **Persistence.** Each edit goes through `DashboardModel` (validation, new id generation,
  immutable copies). The window applies it at once and calls `on_change(DashboardConfig)`,
  which is `SysTrailApp.save_dashboard()`. The configuration is saved and the `CONFIG`
  round trip applies it to the other components.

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
| `dashboard.png`, `dashboard-light.png` | Default dashboard in both themes, CPU panel in alert |
| `settings.png` | Metrics page |
| `settings-general.png`, `settings-tray.png`, `settings-alerts.png`, `settings-logs.png` | Other settings pages |
| `logs.png` | Log viewer with a problem banner |
| `inventory.png` | Inventory tree |
| `wizard.png` | Real output of a scripted `systrail wizard` run, drawn as a terminal window (the 41 single-metric choices are elided) |

The setup wizard is a terminal program; its flow is described in
[chapter 15](15-installation-and-packaging.md#setup-wizard).
