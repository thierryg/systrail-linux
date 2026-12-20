# 90. Glossary

| Term | Definition |
|---|---|
| **Alert rule** | Threshold settings of one metric (`metrics.<key>.threshold`): comparator, value, duration, hysteresis, cooldown, actions. See [chapter 8](08-alerting.md) |
| **AlertEvent** | Event published on the `ALERT` topic: `FIRING`, `REMINDER` or `RESOLVED`, with the metric key, value and message |
| **AppIndicator** | Canonical's name for the StatusNotifierItem protocol; also the GNOME Shell extension that adds an SNI host to GNOME |
| **Backlog** | Past log lines loaded when the log window opens (`logs.backlog`) |
| **Collector** | Class that reads one family of metrics from `/proc`, `/sys` or a tool and returns `Sample` objects (`collectors/`) |
| **Composition root** | The single place where objects are created and wired: `SysTrailApp` |
| **Cooldown** | Period between `REMINDER` events while an alert stays firing |
| **CommandRunner** | Injectable wrapper around `subprocess.run` with a timeout; `FakeRunner` replays recorded output in tests |
| **DMI** | Desktop Management Interface: firmware tables exposed in `/sys/class/dmi/id` (vendor, product, BIOS) |
| **drivetemp** | Kernel module that exposes SATA/SAS drive temperatures through hwmon |
| **EventBus** | Synchronous publish/subscribe hub with the topics `SAMPLES`, `ALERT`, `LOG`, `CONFIG`, `STATUS` |
| **Family** | Group of metrics shown together (CPU, memory, disk, network, filesystem, pressure, system, GPU, sensors, power) |
| **genmon** | XFCE Generic Monitor panel plugin: runs a command periodically and displays its output |
| **History** | Thread-safe ring buffer of the last `history_size` polls, shared by the engine and the UI |
| **hwmon** | Kernel hardware monitoring class (`/sys/class/hwmon`): temperatures, fans, voltages, power |
| **Hysteresis** | Recovery margin that prevents an alert from flapping around its threshold |
| **Indicator** | One tray icon: a label, one or two metrics and a style (`graph`, `bar`, `gauge`, `text`) |
| **Inventory** | Tree describing the hardware and the operating system (`inventory/`), shown in a window and exported as text, Markdown, HTML or JSON |
| **Journal** | systemd-journald log store, read with `journalctl -o json` |
| **kmsg** | `/dev/kmsg`, the kernel ring buffer as a character device, one record per read |
| **Manifest** | File listing every change made by `install.sh`, used by `uninstall.sh` to revert exactly those changes |
| **Metric key** | Stable identifier of a metric, `family.name` (`cpu.usage`, `power.total`) |
| **MetricSpec** | Catalog entry of a metric: key, label, short label, family, unit, description, default color, range, default threshold |
| **MonitorEngine** | Polling loop running the collectors every `interval_s` in the `systrail-engine` thread |
| **Null Object** | Implementation that does nothing (`NullNotifier`, `NullSpeaker`), used when no real service is available |
| **Panel** | One dashboard tile: `timeseries`, `gauge`, `stat` or `bargauge`, with one to eight metrics |
| **Pending** | Alert state in which the threshold is breached but `duration_s` has not elapsed |
| **Piper** | Fast local neural text-to-speech engine (ONNX voices from `rhasspy/piper-voices`) |
| **Kokoro** | Local neural text-to-speech model (82 M parameters) run with `kokoro-onnx` |
| **Plasmoid** | KDE Plasma widget, packaged as QML and installed with `kpackagetool6` |
| **Poll** | One run of all needed collectors, producing a dictionary of samples |
| **powercap** | Kernel framework exposing RAPL energy counters in `/sys/class/powercap` |
| **PSI** | Pressure Stall Information (`/proc/pressure/{cpu,memory,io}`): share of time tasks were stalled waiting for a resource (Linux 4.20+) |
| **QtBridge** | Object that forwards bus events from worker threads to the GUI thread through queued Qt signals |
| **RAPL** | Running Average Power Limit: Intel and AMD energy counters for the CPU package, cores, uncore and DRAM |
| **Registry** | Name → class map used to create collectors, log sources, TTS engines and inventory providers by name |
| **Sample** | One measurement: key, value, timestamp, and an optional breakdown in `details` (per core, per device, per interface) |
| **SNI** | StatusNotifierItem, the D-Bus tray protocol used by KDE, GNOME (with AppIndicator), XFCE and Wayland panels |
| **State file** | `$XDG_RUNTIME_DIR/systrail/state.json`, the current values published for the panel applets |
| **SysFS** | SysTrail's file access object with a configurable root, so tests can read recorded `/proc` and `/sys` trees |
| **Threshold** | Limit value of an alert rule, in the base unit of the metric |
| **TTS** | Text-to-speech |
| **Wayland** | Display server protocol in which the compositor is the server; has no XEmbed tray |
| **Wizard** | Terminal setup dialog (`systrail wizard`) run by the installer |
| **XDG** | freedesktop.org specifications (Base Directory, Autostart, Desktop Entry) |
| **XEmbed** | X11 tray protocol (freedesktop System Tray) in which the icon is an embedded X window |
