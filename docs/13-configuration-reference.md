# 13. Configuration Reference

The whole configuration is one JSON document, `~/.config/systrail/config.json`
(`$XDG_CONFIG_HOME/systrail/config.json`). The environment variable `SYSTRAIL_CONFIG`
overrides the path, and every command also accepts `--config FILE`. It is written by the
settings dialog, the wizard, the tray menu, the dashboard edit mode and `systrail config set`.
It can also be edited by hand while SysTrail is stopped.

## File handling

| Aspect | Behavior (`config/store.py`, `config/schema.py`) |
|---|---|
| Missing file | Defaults (`AppConfig()`); the file is created at the first save |
| Unreadable file (`EACCES`, I/O error) | `ConfigError`: the command fails with a clear message |
| Invalid JSON | The file is renamed `config.json.corrupt-<unix time>`; defaults are used and a warning explains it |
| Invalid value | The default of that field is used and a warning names it (`tray.icon_size: invalid value 9999, using 64`) |
| Unknown key or metric | Ignored with a warning (forward compatibility, typos) |
| Missing key | Default value (files from older versions keep working) |
| Other `version` | Read anyway with a warning (`SCHEMA_VERSION = 1`) |
| Save | Temporary file in the same directory, `fsync`, mode `0644`, `os.replace()`; listeners are notified after the file is in place |

Booleans are never accepted as numbers (JSON `true` is not `1`), and colors must be `#rrggbb`.
Warnings are logged at start-up, printed by `systrail config show` and `systrail doctor`, and
`systrail config set` refuses a value that would produce one.

## Validation

`AppConfig.from_dict(raw)` never raises for bad content. Each section class validates its fields
with `_get(raw, name, default, check, where, problems, convert)`:

* `check` is one of `_is_bool`, `_is_str`, `_is_color`, `_number(lo, hi)` or
  `_choice(options)`;
* `convert` (`int` or `float`) is applied before the check, so `"64"` and `64.0` are accepted
  for an integer field;
* on failure the default is kept and a message is added to `problems`, which becomes
  `AppConfig.warnings`.

The lists have extra rules. Tray indicators need an `id`, a label of at most 8 characters and
one or two known metrics. Dashboard panels need one to eight known metrics. Duplicate ids are
dropped. An empty list falls back to the defaults, because a tray without icons or a dashboard
without panels would be unusable.

## Keys

The table is generated from `systrail/config/schema.py` by `tools/gen_doc_tables.py`: types and
ranges come from the `_get()` validators, defaults from `AppConfig()`. `<key>` stands for a
metric key (see the [metric catalog](07-metrics-reference.md#metric-catalog)); `[]` marks a list
item.

<!-- BEGIN GENERATED: config -->
| Key | Type | Default | Range / choices | Description |
|---|---|---|---|---|
| `version` | int | `1` | 1 | Schema version (written by SysTrail; used for future migrations). |
| `language` | enum | `"auto"` | `auto`, `en`, `fr`, `de`, `nl`, `es`, `pt`, `id`, `zh-Hant`, `ja`, `ru`, `ko` | User interface language; `auto` follows `LANGUAGE`/`LC_ALL`/`LC_MESSAGES`/`LANG`. |
| `theme` | enum | `"auto"` | `auto`, `light`, `dark` | Window theme (dashboard, settings, logs, inventory). Tray icons always use the dark palette. |
| `interval_s` | number | `2` | 0.5 … 3600 | Polling period of the monitor engine, in seconds. |
| `history_size` | int | `900` | 10 … 86400 | Number of polls kept in memory per metric (ring buffer). `interval_s × history_size` is the longest dashboard range. |
| `state_file` | bool | `true` |  | Write `$XDG_RUNTIME_DIR/systrail/state.json` after every poll for the desktop applets. |
| `metrics.<key>.enabled` | bool | per metric |  | Collect the metric (a metric is also collected when an indicator or a panel shows it). |
| `metrics.<key>.color` | color | per metric |  | Color of the metric in icons, charts and legends (`#rrggbb`). |
| `metrics.<key>.threshold.enabled` | bool | per metric |  | Evaluate the alert rule of the metric. |
| `metrics.<key>.threshold.comparator` | enum | per metric | `>`, `<` | `>` fires above the limit, `<` fires below it. |
| `metrics.<key>.threshold.value` | number | per metric | -1e+18 … 1e+18 | Limit, in the base unit of the metric (bytes, B/s, °C, W, …). |
| `metrics.<key>.threshold.duration_s` | number | per metric | 0 … 86400 | The breach must last this long before the alert fires (pending state). |
| `metrics.<key>.threshold.cooldown_s` | number | `300` | 0 … 604800 | Reminder period while the alert stays firing; `0` disables reminders. |
| `metrics.<key>.threshold.hysteresis` | number | per metric | 0 … 1e+18 | Recovery margin: an alert above `value` resolves at `value − hysteresis`. |
| `metrics.<key>.threshold.message` | string | `""` |  | Custom message; placeholders `{label}`, `{value}`, `{limit}`. Empty means the default message. |
| `metrics.<key>.threshold.actions.notify` | bool | `true` |  | Show a desktop notification for this metric. |
| `metrics.<key>.threshold.actions.beep` | bool | `false` |  | Play the soft beep for this metric. |
| `metrics.<key>.threshold.actions.voice` | bool | `false` |  | Speak the message for this metric. |
| `tray.indicators` | list | see below | ≥ 1 item | Ordered list of tray icons (one `QSystemTrayIcon` each). |
| `tray.indicators[].id` | string | — | unique | Unique identifier (stable across renames; used by `toggle_indicator`). |
| `tray.indicators[].label` | string | — | ≤ 8 characters | Caption drawn in the icon (at most 8 characters). |
| `tray.indicators[].metrics` | list of keys | — | 1–2 catalog keys | One or two metric keys (two series share the icon, e.g. read + write). |
| `tray.indicators[].enabled` | bool | `true` |  | Show the icon in the tray. |
| `tray.indicators[].style` | enum | `"graph"` | `graph`, `bar`, `gauge`, `text` | Icon style. |
| `tray.indicators[].show_value` | bool | `true` |  | Overlay the current value. |
| `tray.icon_size` | int | `64` | 16 … 256 | Rendering size of the icons in pixels (the panel scales them down). |
| `tray.window_s` | int | `60` | 10 … 3600 | Time window plotted by the `graph` style, in seconds. |
| `tray.show_threshold` | bool | `true` |  | Draw the threshold as a thin red line in the icon. |
| `tray.blink_on_alert` | bool | `true` |  | Blink the red border of an icon while one of its metrics is firing. |
| `tray.click_action` | enum | `"dashboard"` | `dashboard`, `curves` | Left click on a tray icon: open the dashboard, or toggle the metric curves popup. |
| `tray.curves_metrics` | list of keys | `[]` | catalog keys | Metrics of the curves popup, in catalog order; empty = every collected metric. Listed metrics are always collected. |
| `tray.curves_window_s` | int | `300` | 30 … 3600 | Time span of the curves popup sparklines, in seconds. |
| `tray.native_applet` | enum | `"auto"` | `auto`, `always`, `never` | Native panel applet (GNOME extension, Plasma widget, XFCE genmon) and tray icons: `auto` hides the Qt tray icons while an applet heartbeat is fresh, `always` never shows them (applet only), `never` always shows them. |
| `tray.applet_width` | int | `56` | 24 … 200 | Width of each live mini panel drawn by the native panel applets, in pixels (exported in the state file as `applet.width`). |
| `dashboard.panels` | list | see below | ≥ 1 item | Ordered list of dashboard panels. |
| `dashboard.panels[].id` | string | — | unique | Unique identifier of the panel. |
| `dashboard.panels[].title` | string | — |  | Panel title. |
| `dashboard.panels[].type` | enum | `"timeseries"` | `timeseries`, `gauge`, `stat`, `bargauge` | Panel visualization. |
| `dashboard.panels[].metrics` | list of keys | — | 1–8 catalog keys | One to eight metric keys. |
| `dashboard.panels[].width` | int | `2` | 1 … 4 | Width in grid columns. |
| `dashboard.panels[].tab` | string | `"overview"` |  | Id of the tab showing the panel (empty or unknown = first tab). |
| `dashboard.columns` | int | `4` | 1 … 8 | Maximum number of grid columns (fewer on narrow windows). |
| `dashboard.range_s` | int | `300` | 30 … 86400 | Displayed time range in seconds (clamped to the history span). |
| `dashboard.tabs` | list | `overview`<br>`cpu-memory`<br>`storage-network`<br>`thermal-power`<br>`system` | ≥ 1 item | Ordered list of dashboard tabs. Missing in older files: the default tabs are added and known panels placed in their default tab. |
| `dashboard.tabs[].id` | string | — | unique | Unique identifier of the tab, referenced by `panels[].tab`. |
| `dashboard.tabs[].title` | string | — | non-empty | Tab title (default titles are translated). |
| `dashboard.current_tab` | string | `"overview"` |  | Tab shown when the dashboard opens (the last one used). |
| `notifications.enabled` | bool | `true` |  | Global switch of desktop notifications. |
| `notifications.timeout_ms` | int | `8000` | 0 … 600000 | Display time requested from the notification server (`expire_timeout`); `0` asks to keep the notification until it is dismissed. |
| `notifications.urgency` | enum | `"normal"` | `low`, `normal`, `critical` | Urgency hint of the FIRING/REMINDER notifications (RESOLVED is always `low`). |
| `beep.enabled` | bool | `true` |  | Global switch of the soft beep. |
| `beep.frequency_hz` | number | `880` | 100 … 4000 | Tone frequency. |
| `beep.duration_ms` | int | `220` | 30 … 3000 | Length of one tone (15 ms Hann fade-in and fade-out included). |
| `beep.volume` | number | `0.25` | 0 … 1 | Linear amplitude (0–1). |
| `beep.repeat` | int | `2` | 1 … 5 | Number of tones (110 ms gap). |
| `voice.enabled` | bool | `false` |  | Global switch of text-to-speech. |
| `voice.engine` | enum | `"auto"` | `auto`, `piper`, `kokoro`, `espeak` | TTS engine; `auto` tries Piper, then Kokoro, then eSpeak NG. |
| `voice.piper_model` | string | `""` |  | Path of a Piper `.onnx` voice; empty searches the voices directory for the UI language. |
| `voice.kokoro_model` | string | `""` |  | Path of `kokoro-v1.0.onnx`; empty uses the default location. |
| `voice.kokoro_voices` | string | `""` |  | Path of `voices-v1.0.bin`; empty uses the default location. |
| `voice.kokoro_voice` | string | `"af_heart"` |  | Kokoro voice name. |
| `voice.speed` | number | `1` | 0.5 … 2 | Speech rate multiplier. |
| `voice.volume` | number | `0.8` | 0 … 1 | Speech volume (0–1). |
| `logs.kernel` | bool | `true` |  | Follow the kernel log. |
| `logs.syslog` | bool | `true` |  | Follow the system log. |
| `logs.source` | enum | `"auto"` | `auto`, `journal`, `files` | `auto` prefers the systemd journal, `journal` forces it, `files` reads classic log files. |
| `logs.files` | list of paths | `/var/log/syslog`<br>`/var/log/messages` |  | Syslog files tried in order when reading files. |
| `logs.kernel_files` | list of paths | `/var/log/kern.log` |  | Kernel log files tried before `/dev/kmsg` when reading files. |
| `logs.max_lines` | int | `5000` | 100 … 1e+06 | Capacity of the log viewer (oldest lines are dropped). |
| `logs.min_priority` | int | `7` | 0 … 7 | Least severe priority kept by default (0 emerg … 7 debug). |
| `logs.backlog` | int | `200` | 0 … 100000 | Number of past lines loaded per source when the log viewer opens. |
| `voice.language` | enum | `"auto"` | `auto`, `en`, `fr`, `de`, `nl`, `es`, `pt`, `id`, `zh-Hant`, `ja`, `ru`, `ko` |  |

*`per metric`: the default comes from the metric catalog (see the metrics reference); `metrics.<key>.threshold.hysteresis` defaults to 5 for percentage metrics and 0 otherwise.*
<!-- END GENERATED: config -->

### Default dashboard panels

<!-- BEGIN GENERATED: panels -->
| Tab | Panel id | Title | Type | Width | Metrics |
|---|---|---|---|:-:|---|
| Overview | `cpu` | CPU usage | `timeseries` | 2 | `cpu.usage`, `cpu.iowait` |
| Overview | `memory` | Memory usage | `timeseries` | 2 | `memory.usage`, `memory.swap` |
| Overview | `cpu-gauge` | CPU usage | `gauge` | 1 | `cpu.usage` |
| Overview | `ram-gauge` | Memory usage | `gauge` | 1 | `memory.usage` |
| Overview | `gpu-gauge` | GPU usage | `gauge` | 1 | `gpu.usage` |
| Overview | `power-stat` | System power | `stat` | 1 | `power.total`, `power.energy` |
| Overview | `disk` | Disk I/O | `timeseries` | 2 | `disk.read`, `disk.write` |
| Overview | `network` | Network traffic | `timeseries` | 2 | `network.rx`, `network.tx` |
| CPU and memory | `cpu-detail` | CPU time | `timeseries` | 2 | `cpu.usage`, `cpu.iowait`, `cpu.steal` |
| CPU and memory | `cpu-frequency` | CPU frequency | `timeseries` | 2 | `cpu.frequency` |
| CPU and memory | `load` | Load average | `timeseries` | 2 | `cpu.load1`, `cpu.load5`, `cpu.load15` |
| CPU and memory | `pressure` | Pressure stall (PSI) | `timeseries` | 2 | `pressure.cpu`, `pressure.memory`, `pressure.io` |
| CPU and memory | `memory-detail` | Memory | `timeseries` | 2 | `memory.usage`, `memory.swap`, `memory.dirty` |
| CPU and memory | `gpu` | GPU | `timeseries` | 2 | `gpu.usage`, `gpu.memory` |
| Storage and network | `disk-detail` | Disk throughput | `timeseries` | 2 | `disk.read`, `disk.write` |
| Storage and network | `disk-activity` | Disk activity | `timeseries` | 2 | `disk.iops`, `disk.busy` |
| Storage and network | `network-detail` | Network throughput | `timeseries` | 2 | `network.rx`, `network.tx` |
| Storage and network | `network-health` | Network errors and connections | `timeseries` | 2 | `network.errors`, `network.connections` |
| Storage and network | `filesystems` | Filesystems | `bargauge` | 4 | `filesystem.usage`, `filesystem.inodes` |
| Temperature and power | `temperatures` | Temperatures | `timeseries` | 2 | `cpu.temperature`, `gpu.temperature`, `sensors.disk_temperature`, `sensors.temperature` |
| Temperature and power | `power` | Power consumption | `timeseries` | 2 | `power.total`, `power.cpu`, `gpu.power` |
| Temperature and power | `cpu-temp-gauge` | CPU temperature | `gauge` | 1 | `cpu.temperature` |
| Temperature and power | `energy-stat` | Energy consumed | `stat` | 1 | `power.energy`, `power.platform` |
| Temperature and power | `fans` | Fans | `timeseries` | 2 | `sensors.fan` |
| Temperature and power | `throttling` | CPU throttling | `timeseries` | 2 | `cpu.throttling` |
| System | `processes` | Processes and threads | `timeseries` | 2 | `system.processes`, `system.threads` |
| System | `kernel-activity` | Context switches and interrupts | `timeseries` | 2 | `cpu.context_switches`, `cpu.interrupts` |
| System | `uptime-stat` | Uptime | `stat` | 1 | `system.uptime` |
| System | `zombies-stat` | Zombie processes | `stat` | 1 | `system.zombies` |
| System | `fd` | Open files | `timeseries` | 2 | `system.file_descriptors` |
<!-- END GENERATED: panels -->

The default tray indicators are listed in the
[metrics reference](07-metrics-reference.md#default-tray-indicators). Their defaults are
`enabled: true`, `style: "graph"` and `show_value: true`.

### What is collected

`AppConfig.needed_keys()` decides which metrics the engine polls: a metric is collected when
`metrics.<key>.enabled` is true, **or** an enabled tray indicator shows it, **or** a dashboard
panel shows it. Disabling a metric in the settings therefore stops its collection only when
nothing displays it. Alerts are evaluated only for metrics whose `enabled` and
`threshold.enabled` are both true.

## Example

A minimal file that only changes what differs from the defaults:

```json
{
  "version": 1,
  "language": "fr",
  "interval_s": 1.0,
  "metrics": {
    "cpu.temperature": {
      "color": "#ff5555",
      "threshold": {"value": 85, "duration_s": 5,
                    "actions": {"notify": true, "beep": true, "voice": true},
                    "message": "Attention : {label} à {value}"}
    },
    "memory.available": {
      "enabled": true,
      "threshold": {"enabled": true, "comparator": "<", "value": 1073741824}
    }
  },
  "tray": {
    "indicators": [
      {"id": "cpu", "label": "CPU", "metrics": ["cpu.usage"], "style": "graph"},
      {"id": "temp", "label": "°C", "metrics": ["cpu.temperature"], "style": "gauge"},
      {"id": "net", "label": "NET", "metrics": ["network.rx", "network.tx"]}
    ]
  },
  "voice": {"enabled": true, "engine": "piper"}
}
```

Byte values are in bytes: `1073741824` is 1 GiB. The settings dialog shows them in MiB.

## Command-line access

`systrail config` reads and writes the file without a graphical session:

```console
$ systrail config path
/home/alice/.config/systrail/config.json
$ systrail config show                       # whole configuration as JSON, after validation
$ systrail config get interval_s
2.0
$ systrail config set metrics.cpu.temperature.threshold.value 85
metrics.cpu.temperature.threshold.value = 85
$ systrail config get metrics.cpu.temperature.threshold
{"enabled": true, "comparator": ">", "value": 85, "duration_s": 10.0, "cooldown_s": 300.0, "hysteresis": 0.0, "message": "", "actions": {"notify": true, "beep": false, "voice": false}}
$ systrail config set beep.enabled false
$ systrail config set tray.indicators.0.style gauge      # list items by index
$ systrail config set voice.engine kokoro
$ systrail config set tray.icon_size 9999
error: tray.icon_size: invalid value 9999, using 64      # exit code 2, nothing saved
$ systrail config reset                      # factory defaults
```

* **Paths.** Components are separated by dots. A metric key, which itself contains a dot, is
  recognized after `metrics.` (`_split_metric_path`). List items are addressed by index.
* **Values** are parsed as JSON when possible (`true`, `85`, `[...]`, `"text"`), otherwise taken
  as a string (`gauge`).
* **Validation.** The modified document goes through `AppConfig.from_dict()`. Any warning
  aborts the command with exit code 2, and the file is not written.
* **Running instance.** A running tray applies `config set` and `config reset` at once. Its
  `ConfigWatcher` watches the file and its directory (the CLI replaces the file atomically) and
  calls `SysTrailApp.reload_config()`; the CLI also sends `reload-config` through the
  single-instance socket (`ui/ipc.py`, no Qt needed), which covers file systems without change
  notifications. `reload_config()` applies the file only when its content differs from the
  configuration last applied, and ignores a file that is not valid JSON yet. Hand edits with a
  text editor are applied the same way when the file is saved.

## Paths used by SysTrail

| Path | Function (`config/paths.py`) | Content |
|---|---|---|
| `$XDG_CONFIG_HOME/systrail/config.json` | `config_file()` | Configuration (`SYSTRAIL_CONFIG` overrides) |
| `$XDG_DATA_HOME/systrail/` | `data_dir()` | Voices (`voices/`), install manifest |
| `$XDG_STATE_HOME/systrail/` | `state_dir()` | Log file of the instance started by the installer |
| `$XDG_RUNTIME_DIR/systrail/state.json` | `state_file()` | State file for the applets; `/tmp/systrail-<uid>/` without `XDG_RUNTIME_DIR` |

The XDG variables default to `~/.config`, `~/.local/share`, `~/.local/state` and
`/run/user/<uid>`. A relative value is ignored, as the XDG Base Directory specification
requires.
