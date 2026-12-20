# 02. Architecture

## Architectural style

SysTrail is a **layered, event-driven desktop application**. It has five ideas:

1. **A pure-Python core without Qt.** Data acquisition (`collectors`, `logs`, `inventory`),
   decisions (`alerting`, `config`) and the domain model (`core`) never import Qt. They can be
   used by the command line, by tests and by tools.
2. **One polling engine and one event bus.** `MonitorEngine` polls the collectors in its own
   thread and stores the samples in `History`. It publishes each complete poll on the
   `EventBus`. Every consumer subscribes to the bus: alert pipeline, state file writer, Qt
   bridge.
3. **A Qt adapter at the edge.** `QtBridge` turns bus events into Qt signals. Because the
   bridge lives in the GUI thread, Qt delivers them as queued calls in the GUI thread. All
   widgets are only touched from there.
4. **Pluggable strategies everywhere.** Collectors, log sources, TTS engines, notifiers, audio
   players, inventory providers, exporters and dashboard panels are registered in registries or
   tried in chains of responsibility. A missing tool or file makes one strategy unavailable; it
   never stops the application.
5. **Configuration as an immutable snapshot.** `ConfigStore` saves a validated `AppConfig`
   atomically and notifies its listeners. `SysTrailApp.apply_config` then pushes the new
   snapshot to every component. Nothing restarts, except the log follower when the log settings
   change.

## Layers

```mermaid
flowchart TB
    subgraph L5["Entry points"]
        CLI["cli.py<br/>systrail run, metrics, logs, inventory, config, doctor"]
        WIZ["wizard.py<br/>terminal setup wizard"]
        SH["install.sh / uninstall.sh<br/>scripts/lib/*.sh"]
    end
    subgraph L4["Presentation (Qt)"]
        UI["ui/<br/>SysTrailApp, TrayController, IconRenderer,<br/>DashboardWindow, SettingsDialog, LogWindow, InventoryWindow"]
        APL["applets/<br/>GNOME extension, KDE plasmoid, XFCE genmon"]
    end
    subgraph L3["Services"]
        ALR["alerting/<br/>AlertEngine, AlertDispatcher, notifiers, beeper, speakers"]
        LOG["logs/<br/>LogSource, LogFollower, parsers, LogBuffer"]
        INV["inventory/<br/>Provider, InventoryBuilder, exporters"]
    end
    subgraph L2["Acquisition and platform"]
        COL["collectors/<br/>Collector, SysFS, CommandRunner, 12 collectors"]
        PLT["platform/<br/>os-release, desktop, session, tray support"]
        CFG["config/<br/>AppConfig schema, ConfigStore, XDG paths"]
    end
    subgraph L1["Foundation"]
        CORE["core/<br/>model, catalog, EventBus, MonitorEngine, History, Registry, Clock, units"]
        I18N["i18n/<br/>Translator, catalogs"]
        ERR["errors.py<br/>SysTrailError hierarchy"]
    end
    L5 --> L4
    L5 --> L3
    L4 --> L3
    L3 --> L2
    L2 --> L1
    APL -. "reads state.json" .-> UI
```

| Layer | Packages | Responsibility | May import |
|---|---|---|---|
| Foundation | `core`, `i18n`, `errors` | Domain types (`MetricSpec`, `Sample`, `Unit`), metric catalog, bus, engine, history, registries, clock, unit formatting, translation | `errors` only (and `core.engine` refers to `collectors.base.Collector` for type checking only) |
| Acquisition and platform | `collectors`, `platform`, `config` | Read `/proc`, `/sys`, tools; detect the distribution and desktop; configuration schema and persistence | Foundation |
| Services | `alerting`, `logs`, `inventory` | Threshold evaluation and alert outputs; log reading and following; inventory | Foundation, acquisition and platform |
| Presentation | `ui` (Qt), `applets` (JavaScript, QML, Python script) | Tray, windows, Qt bridge, state file for the applets | Everything below; Qt only here |
| Entry points | `cli`, `wizard`, shell scripts | Commands, setup wizard, installation | Everything; heavy packages are imported lazily inside the command functions |

### Measured package dependencies

The table below is computed from the `import` statements of the code. "Lazy" imports are inside
functions. They keep `systrail --help` fast and let the non-graphical commands run without Qt.

| Package | Module-level imports | Lazy imports |
|---|---|---|
| `core` | `errors` | `collectors` (type checking only) |
| `config` | `core`, `errors`, `i18n` | — |
| `collectors` | `core`, `errors`, `i18n` | — |
| `platform` | `collectors` (`SysFS`, `CommandRunner`), `i18n` | — |
| `logs` | `collectors` (`SysFS`, `CommandRunner`), `config`, `core`, `errors`, `i18n` | — |
| `alerting` | `collectors` (`CommandRunner`), `config`, `core`, `errors`, `i18n` | — |
| `inventory` | `collectors`, `core`, `errors`, `i18n`, `platform` | — |
| `ui` | `config`, `core`, `errors`, `i18n` | `alerting`, `collectors`, `inventory`, `logs` |
| `cli` | `config`, `core`, `errors`, `i18n` | `alerting`, `collectors`, `inventory`, `logs`, `platform`, `ui` |
| `wizard` | `config`, `core`, `errors`, `i18n` | `platform` |

> **Layering detail.** `platform`, `logs` and `alerting` import `SysFS` and `CommandRunner`
> from `collectors.base`. These two classes are the I/O abstraction of the whole code base, not
> collector logic: `SysFS` reads files under a configurable root and `CommandRunner` runs
> commands with a timeout and `LC_ALL=C`. A cleaner split would move them into a
> `systrail.io` module. The current location causes no cycle, because `collectors.base` only
> depends on `core`, `errors` and `i18n`.

### Dependency rules

* No Qt import outside `systrail/ui/`. The test suite runs the non-UI packages without a Qt
  binding.
* No package imports `ui`, `cli` or `wizard`.
* `core` depends on nothing but `errors`. A cycle into `core` is a design error.
* Every access to the file system goes through `SysFS` (or an injected `statvfs`/`open`), and
  every external program through `CommandRunner`. This makes everything testable with fixture
  trees and `FakeRunner`.
* Every time-dependent computation receives a `Clock` (`SystemClock` or `FakeClock`) or a
  `now` argument.

## Component diagram

```mermaid
flowchart LR
    subgraph kernel["Linux kernel and system services"]
        PROC["/proc"]
        SYS["/sys: hwmon, powercap, drm, block, net, power_supply"]
        JRN["systemd journal"]
        KMSG["/dev/kmsg, /var/log/*"]
        DBUS["D-Bus session bus<br/>org.freedesktop.Notifications<br/>StatusNotifierWatcher"]
        TOOLS["nvidia-smi, lspci, ip, dmidecode,<br/>pw-play/paplay/aplay, piper, espeak-ng"]
    end

    subgraph proc["systrail process"]
        direction TB
        COLS["Collectors (12)"]
        ENG["MonitorEngine<br/>thread systrail-engine"]
        HIST["History<br/>ring buffers"]
        BUS(("EventBus"))
        AP["AlertPipeline<br/>AlertEngine + AlertTracker"]
        DISP["AlertDispatcher<br/>thread systrail-alerts"]
        SPK["SerializedSpeaker<br/>thread systrail-speech"]
        SFW["StateFileWriter"]
        BR["QtBridge"]
        APP["SysTrailApp"]
        TRAY["TrayController<br/>IconRenderer"]
        WIN["WindowManager<br/>dashboard, settings, logs, inventory"]
        LF["LogFollower<br/>threads systrail-log-*"]
        INVW["Inventory worker<br/>thread systrail-inventory"]
        STORE["ConfigStore"]
        SI["SingleInstance<br/>QLocalServer"]
    end

    PROC --> COLS
    SYS --> COLS
    TOOLS --> COLS
    COLS --> ENG
    ENG --> HIST
    ENG -- "SAMPLES, STATUS" --> BUS
    BUS --> AP
    BUS --> SFW
    BUS --> BR
    AP -- "ALERT" --> BUS
    AP --> DISP
    DISP --> DBUS
    DISP --> TOOLS
    DISP --> SPK
    JRN --> LF
    KMSG --> LF
    LF -- "LOG" --> BUS
    STORE -- "CONFIG" --> BUS
    BR -- "queued Qt signals" --> APP
    APP --> TRAY
    APP --> WIN
    TRAY --> DBUS
    HIST --> TRAY
    HIST --> WIN
    INVW --> WIN
    SI --> APP
    SFW --> STATE["$XDG_RUNTIME_DIR/systrail/state.json"]
    STATE --> APPLETS["GNOME extension<br/>KDE plasmoid<br/>XFCE genmon"]
```

| Component | Module | Role |
|---|---|---|
| Collectors | `collectors/*.py` | Turn kernel counters into `Sample` objects; compute rates; never raise anything but `CollectorError` |
| `MonitorEngine` | `core/engine.py` | Polls the collectors that produce active keys, stores samples, publishes `SAMPLES` and `STATUS` |
| `History` | `core/history.py` | Thread-safe per-metric `deque` ring buffers, read by the tray and the dashboard |
| `EventBus` | `core/bus.py` | Synchronous publish/subscribe with five topics and failure isolation |
| `AlertPipeline` | `ui/services.py` | Engine-thread subscriber: evaluates thresholds, updates `AlertTracker`, publishes `ALERT`, queues outputs |
| `AlertDispatcher` | `alerting/dispatcher.py` | Facade that turns an `AlertEvent` into commands (notify, beep, speak) run by a worker thread |
| `StateFileWriter` | `ui/statefile.py` | Engine-thread subscriber: writes the JSON state for the desktop applets atomically |
| `QtBridge` | `ui/bridge.py` | Adapter from bus topics to Qt signals |
| `SysTrailApp` | `ui/app.py` | Composition root: builds, connects, reconfigures and stops every long-lived object |
| `TrayController` | `ui/tray.py` | One tray icon per enabled indicator, menu, tooltips, blinking |
| `WindowManager` | `ui/app.py` | Creates the windows lazily and refreshes only the visible ones |
| `LogFollower` | `logs/follower.py` | One thread per log source, backlog then follow, restart with backoff |
| `ConfigStore` | `config/store.py` | Repository of `config.json` with validation, atomic save and listeners |
| `SingleInstance` | `ui/single.py` | `QLocalServer` named `systrail-<uid>`; forwards commands of a second instance (`dashboard`, `settings`, `inventory`, `logs`, `reload-config`) |
| `ipc.send_command` | `ui/ipc.py` | Qt-free client of the same socket, used by `systrail config set/reset` to send `reload-config` |
| `ConfigWatcher` | `ui/configwatch.py` | Watches `config.json` and its directory; calls `SysTrailApp.reload_config()` after an external change |

## Deployment

```mermaid
flowchart TB
    subgraph host["Linux workstation"]
        subgraph user["User session (no root)"]
            direction TB
            SESS["Desktop session<br/>GNOME / KDE Plasma / XFCE / LXDE<br/>X11 or Wayland"]
            TRAYHOST["Tray host<br/>SNI watcher or XEmbed tray"]
            ST["systrail process<br/>~/.local/share/systrail/venv/bin/python -m systrail run"]
            APPLET["Panel applet<br/>reads state.json every 2 s"]
            NOTIF["Notification daemon"]
            AUDIO["PipeWire / PulseAudio / ALSA"]
            START["Start-up<br/>~/.config/autostart/systrail.desktop<br/>or ~/.config/systemd/user/systrail.service"]
        end
        subgraph files["Files"]
            CONF["~/.config/systrail/config.json (0644)"]
            STATE["$XDG_RUNTIME_DIR/systrail/state.json (0600, dir 0700)"]
            VOICES["~/.local/share/systrail/voices/ (Piper, Kokoro models)"]
            MAN["~/.local/share/systrail/install-manifest"]
            LOGF["~/.local/state/systrail/systrail.log"]
        end
        subgraph root["System (installer, optional)"]
            PKG["Distribution packages<br/>python3, Qt binding, libnotify, espeak-ng, lm-sensors…"]
            UDEV["/etc/udev/rules.d/70-systrail-rapl.rules<br/>group systrail (--rapl-access)"]
            MOD["/etc/modules-load.d/systrail-drivetemp.conf (--drivetemp)"]
        end
    end
    START --> ST
    ST -- "StatusNotifierItem (D-Bus) or XEmbed" --> TRAYHOST
    ST -- "Notify (D-Bus)" --> NOTIF
    ST -- "WAV playback" --> AUDIO
    ST --> CONF
    ST --> STATE
    ST --> VOICES
    APPLET --> STATE
    UDEV -.-> ST
```

The installer creates a private virtual environment with `--system-site-packages`, so the
distribution's Qt binding is used. A per-user installation (default) uses the prefix
`~/.local`. `--system` installs to `/usr/local` with `sudo`, but the application still runs in
each user's session. The configuration, state file and voices are always per user. Chapter 15
describes every installed file.

## Threading model

SysTrail uses **plain threads with explicit ownership**. Each thread has one job, a name that
shows in `top -H` and `py-spy`, and a defined way to stop.

| Thread | Created by | Runs | Stops |
|---|---|---|---|
| GUI (main) | `QApplication` | Qt event loop: widgets, tray icons, timers, bridge slots, `QLocalServer` | `QApplication.quit()` (menu Quit, `SIGINT`/`SIGTERM` handler) |
| `systrail-engine` | `MonitorEngine.start()` | Loop: `poll_once()`, then `Event.wait(interval − elapsed)`. Bus handlers subscribed to `SAMPLES` run here: `AlertPipeline.on_samples`, `SysTrailApp._write_state`, `QtBridge` emitter | `MonitorEngine.stop()` sets the stop event and joins; also used for Pause |
| `systrail-alerts` | `AlertDispatcher._ensure_worker()` on the first command | Executes `NotifyCommand`, `BeepCommand`, `SpeakCommand` from a bounded `queue.Queue(64)` | `close()` enqueues a sentinel and joins |
| `systrail-speech` | `SerializedSpeaker` on the first utterance | Speaks one message at a time; at most 3 pending, merged when full | `close()` |
| `systrail-log-<source>` | `LogFollower.start()`, one per source | `backlog()` then `follow(stop_event)`; restarts with exponential backoff | `LogFollower.stop(timeout=5)`: sets the event; each source polls it every 0.25 s; `journalctl` children are terminated |
| `systrail-inventory` | `InventoryWindow.refresh()` | `collect_inventory()` (can take seconds: `lspci`, `dmidecode`) | Ends by itself; the result comes back through the `loaded`/`failed` signals |

### Rules

1. **Widgets are touched only in the GUI thread.** Every worker reaches the GUI through a Qt
   signal emitted by an object that lives in the GUI thread: `QtBridge` signals,
   `InventoryWindow.loaded/failed`, `QtNotifier.requested`. Qt then queues the call.
2. **Shared data structures are locked or immutable.**
   * `History` guards its `deque` dictionary with a `threading.Lock`. Readers receive copies
     (`values()`, `samples()`).
   * `AlertEngine` has a lock because `evaluate` (engine thread) and `update_config` (GUI
     thread) can run at the same time.
   * `AlertTracker` has a lock: the engine thread updates it and the GUI thread reads it for
     tooltips and the red border.
   * `EventBus` copies the handler list under a lock and calls the handlers outside it.
   * `MonitorEngine` protects its active key set and its interval with a lock; `set_interval`
     wakes the sleeping thread.
   * `AppConfig` is treated as an immutable snapshot. `SysTrailApp.apply_config` replaces the
     `self.config` reference with a copy. The engine thread reads the reference once per call.
3. **Slow work never runs in the GUI thread.** Sensor reads, `nvidia-smi`, notifications,
   audio playback, speech synthesis, `journalctl`, `lspci` and `dmidecode` all run in worker
   threads or child processes with timeouts (`CommandRunner.run(timeout=5)`,
   `nvidia-smi` 3 s, audio players `duration + 5 s`).
4. **The engine thread never blocks on output.** `AlertDispatcher.handle` only queues commands.
   When the queue is full, the command is dropped and a warning is logged.

```mermaid
sequenceDiagram
    participant E as systrail-engine
    participant B as EventBus
    participant P as AlertPipeline
    participant W as StateFileWriter
    participant Q as QtBridge emitter
    participant D as systrail-alerts
    participant G as GUI thread
    E->>E: poll_once() reads collectors
    E->>B: publish(SAMPLES, samples)
    B->>P: on_samples(samples)
    P->>D: dispatcher.handle(event) puts commands in the queue
    B->>W: _write_state(samples)
    B->>Q: emit samples signal
    Q-->>G: queued call TrayController.refresh()
    Q-->>G: queued call WindowManager.refresh()
    D->>D: NotifyCommand.execute() and BeepCommand.execute()
```

## Qt bridge

`QtBridge` (`ui/bridge.py`) is a `QObject` created in the GUI thread. It declares one signal
per topic and subscribes one emitter closure per topic:

```python
class QtBridge(QtCore.QObject):
    samples = Signal(object)      # Dict[str, Sample]
    alert = Signal(object)        # AlertEvent
    log_record = Signal(object)   # LogRecord
    status = Signal(object)       # StatusEvent
    config = Signal(object)       # AppConfig

    def __init__(self, bus, parent=None):
        ...
        for topic, signal in ((Topic.SAMPLES, self.samples), (Topic.ALERT, self.alert),
                              (Topic.LOG, self.log_record), (Topic.STATUS, self.status),
                              (Topic.CONFIG, self.config)):
            self._unsubscribers.append(bus.subscribe(topic, self._emitter(signal)))
```

The emitter runs in the publisher's thread (engine, log follower or GUI). The connections use
`Qt.AutoConnection`. When a signal is emitted from a thread other than the receiver's, Qt posts
a `QMetaCallEvent` to the receiver's event queue. The slot then runs in the GUI thread. When it
is emitted from the GUI thread (for example `CONFIG` after a save from the settings dialog), the
slot is called directly. No explicit `QueuedConnection` is needed, and the core packages never
see Qt.

| Signal | Connected slot(s) in `SysTrailApp.__init__` |
|---|---|
| `samples` | `TrayController.refresh`, `WindowManager.refresh` |
| `config` | `SysTrailApp.apply_config` |
| `log_record` | `SysTrailApp._log_record` → `LogWindow.add_record` |
| `status` | `SysTrailApp._status` → `LogWindow.add_problem` for `log:*` components |
| `alert` | not connected (the tray reads `AlertTracker` during `refresh`) |

`QtBridge.close()` unsubscribes the emitters at shutdown, so a late poll cannot emit into a
deleted object.

## Composition root

`SysTrailApp` (`ui/app.py`) is the only place where the long-lived objects are created and
connected. The order matters, because each object receives its collaborators in its
constructor:

1. `store.load()`, then `set_language(config.language)`.
2. `EventBus()`, `History(config.history_size)`.
3. `Services.build_collectors()` returns the available collectors and the reasons why other
   metrics are unavailable (shown in the settings).
4. `MonitorEngine(collectors, bus, history, interval_s)` and
   `set_active_keys(config.needed_keys())`.
5. `AlertTracker()`, `QtNotifier()`, then `Services.create_alerting(config, notifier)` returns
   `(AlertEngine, AlertDispatcher)`, or null objects when alerting cannot be built.
6. `AlertPipeline(bus, engine, dispatcher, tracker)` subscribes to `SAMPLES`.
7. `StateFileWriter()` subscribed to `SAMPLES` through `_write_state`.
8. `QtBridge(bus)`, `WindowManager(app)`, `TrayController(config, history, MenuActions(...))`.
9. Bridge signal connections, then a `ConfigStore` listener that publishes `CONFIG` on the bus.

`run_tray()` wraps this with the single-instance guard, signal handlers and the Qt event loop.
`Services` is the seam used by the tests: `test_ui_app.py` injects fake services, a fake icon
factory and a fake state writer.
