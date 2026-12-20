# 04. Sequence Diagrams

Each diagram follows one runtime scenario through the real method names. Activation bars are
omitted to keep the diagrams readable. Thread names appear in the participant labels when a
scenario crosses threads. Dashed arrows are returns or queued (asynchronous) calls.

## Start-up

`systrail` (or `systrail run`) starts the tray application. The first instance becomes the
primary one; the composition root builds every object; the engine thread starts polling.

```mermaid
sequenceDiagram
    autonumber
    actor U as User or autostart
    participant CLI as cli.main
    participant RT as run_tray
    participant SI as SingleInstance
    participant APP as SysTrailApp
    participant ST as ConfigStore
    participant SV as Services
    participant EN as MonitorEngine
    participant TR as TrayController
    U->>CLI: systrail run
    CLI->>ST: load() for the language
    CLI->>CLI: set_language(args.lang or config.language)
    CLI->>RT: cmd_run() then run_tray(store, argv, open_window)
    RT->>RT: QApplication, setQuitOnLastWindowClosed(False)
    RT->>SI: acquire()
    SI->>SI: send_command("ping") fails, so no other instance
    SI->>SI: QLocalServer.listen("systrail-UID")
    SI-->>RT: True
    RT->>APP: SysTrailApp(store, qapp)
    APP->>ST: load()
    APP->>APP: set_language(config.language)
    APP->>APP: EventBus(), History(history_size)
    APP->>SV: build_collectors()
    SV-->>APP: available collectors, unavailable reasons
    APP->>EN: MonitorEngine(collectors, bus, history, interval_s)
    APP->>EN: set_active_keys(config.needed_keys())
    APP->>SV: create_alerting(config, QtNotifier)
    SV-->>APP: AlertEngine, AlertDispatcher
    APP->>APP: AlertPipeline, StateFileWriter, QtBridge, WindowManager
    APP->>TR: TrayController(config, history, MenuActions)
    TR->>TR: TrayMenuBuilder.build(), sync_icons()
    APP->>APP: connect bridge signals, store.add_listener(publish CONFIG)
    RT->>RT: _install_signal_handlers() for SIGINT and SIGTERM
    RT->>APP: start()
    APP->>EN: start() creates thread systrail-engine
    alt no tray host yet
        APP->>APP: QTimer every 1 s, up to TRAY_WAIT_S = 30
        APP->>TR: sync_icons() when a tray appears
        APP->>APP: after 30 s, warning dialog and open_dashboard()
    end
    RT->>RT: exec_(qapp) runs the Qt event loop
```

At exit (`Quit` menu, `SIGTERM`, end of session), `run_tray` calls `SysTrailApp.shutdown()`.
It stops the engine, the log follower and the dispatcher (queued actions are run first), closes
the bridge, removes the tray icons, closes the windows and deletes the state file. Then it
releases the local server.

## Polling cycle

One iteration of `MonitorEngine._run`, from the kernel counters to the tray pixels, the state
file and the dashboard.

```mermaid
sequenceDiagram
    autonumber
    participant EN as MonitorEngine (systrail-engine)
    participant C as Collector
    participant H as History
    participant B as EventBus
    participant AP as AlertPipeline
    participant SW as StateFileWriter
    participant BR as QtBridge
    participant TR as TrayController (GUI)
    participant IR as IconRenderer (GUI)
    participant DW as DashboardWindow (GUI)
    EN->>EN: active = copy of the active key set
    loop each collector producing an active key
        EN->>C: collect(now)
        C->>C: _collect(now) reads /proc, /sys, tools
        alt success
            C-->>EN: list of Sample
            EN->>EN: _report_recovery(name)
        else CollectorError or crash
            C-->>EN: exception
            EN->>B: publish(STATUS, StatusEvent) once per new message
        end
    end
    EN->>H: add_poll(samples)
    EN->>B: publish(SAMPLES, samples)
    B->>AP: on_samples(samples)
    Note over AP: threshold evaluation, see the next diagram
    B->>SW: SysTrailApp._write_state(samples)
    SW->>SW: build_state(), write to temp file, fsync, os.replace
    B->>BR: emitter(samples)
    BR-->>TR: samples signal, queued to the GUI thread
    BR-->>DW: samples signal, queued to WindowManager.refresh
    EN->>EN: wake.wait(interval - elapsed)
    loop each enabled indicator
        TR->>H: build_series(history, config, key, now - window_s)
        TR->>TR: model_for(indicator, now, alerts)
        TR->>IR: render_pixmap(IconModel)
        IR-->>TR: QPixmap 64x64
        TR->>TR: icon.setIcon(), setToolTip(tooltip_text())
    end
    TR->>TR: _update_blink(any_alert)
    alt dashboard visible
        DW->>H: build_all(history, config, panel metrics, start)
        DW->>DW: panel.set_data(series, start, end, alert keys), repaint
    else hidden or never opened
        DW->>DW: return at once
    end
```

The engine computes `elapsed` with the monotonic clock. A slow poll shortens the following
sleep, with a floor of 50 ms. The polling period therefore stays close to `interval_s` without
drifting.

## Alert lifecycle

A CPU usage rule with `value = 90`, `duration_s = 30`, `hysteresis = 5`, `cooldown_s = 300`,
and the notify, beep and voice actions enabled.

```mermaid
sequenceDiagram
    autonumber
    participant AP as AlertPipeline (systrail-engine)
    participant AE as AlertEngine
    participant TK as AlertTracker
    participant B as EventBus
    participant D as AlertDispatcher
    participant W as systrail-alerts worker
    participant N as Notifier
    participant BP as SoftBeeper
    participant S as SerializedSpeaker (systrail-speech)
    participant TR as TrayController (GUI)
    Note over AE: t=0, value 95 > 90, NORMAL to PENDING (since = 0)
    AP->>AE: evaluate(samples)
    AE-->>AP: no event
    Note over AE: t=30, still above 90 and held 30 s, PENDING to FIRING
    AP->>AE: evaluate(samples)
    AE-->>AP: AlertEvent(FIRING, message)
    AP->>TK: update(event) adds ActiveAlert
    AP->>B: publish(ALERT, event)
    AP->>D: handle(event)
    D->>D: commands_for(event) gives Notify, Beep, Speak
    D-)W: queue.put_nowait(command) x3
    W->>N: NotifyCommand.execute() calls notify(title, body, urgency)
    W->>BP: BeepCommand.execute() plays cached WAV with pw-play or paplay or aplay
    W->>S: SpeakCommand.execute() calls say(text) and returns at once
    S->>S: Piper or Kokoro synthesizes the WAV, AudioPlayer plays it
    TR->>TK: refresh() reads alert keys
    TR->>TR: red border, blink timer every 600 ms
    Note over AE: t=330, still breached and cooldown elapsed, REMINDER
    AP->>AE: evaluate(samples)
    AE-->>AP: AlertEvent(REMINDER)
    AP->>D: handle(event) notify, beep and speak again
    Note over AE: t=400, value 87, not recovered (needs at most 85)
    Note over AE: t=402, value 84, recovered(84, 90, 5), FIRING to NORMAL
    AP->>AE: evaluate(samples)
    AE-->>AP: AlertEvent(RESOLVED)
    AP->>TK: update(event) removes the key
    AP->>D: handle(event)
    D-)W: NotifyCommand only, urgency low, title "SysTrail: back to normal"
    TR->>TR: next refresh() stops blinking and removes the border
```

## Live configuration change

The user changes a color, a threshold and the polling interval in the settings, then clicks
**Apply**. Everything is applied in place; the dialog stays open.

```mermaid
sequenceDiagram
    autonumber
    actor U as User
    participant SD as SettingsDialog
    participant P as SettingsPage x5
    participant ST as ConfigStore
    participant B as EventBus
    participant BR as QtBridge
    participant APP as SysTrailApp
    participant EN as MonitorEngine
    participant H as History
    participant AP as AlertPipeline
    participant TR as TrayController
    participant WM as WindowManager
    U->>SD: Apply
    SD->>SD: result_config() copies the base config
    loop each page
        SD->>P: store(config)
    end
    SD->>ST: on_apply(config) is ConfigStore.save
    ST->>ST: to_dict, mkstemp, fsync, chmod 644, os.replace
    ST->>B: listener publishes CONFIG
    B->>BR: emitter(config)
    BR->>APP: config signal, direct call in the GUI thread
    APP->>APP: self.config = config.copy()
    APP->>EN: set_interval(interval_s) wakes the engine thread
    APP->>EN: set_active_keys(config.needed_keys())
    opt history_size changed
        APP->>H: resize(history_size)
    end
    APP->>AP: update_config(config)
    AP->>AP: AlertEngine.update_config, AlertDispatcher.update_config, tracker.retain(monitored)
    APP->>APP: state_writer.enabled, set_language() if the language changed
    APP->>TR: update_config(config)
    TR->>TR: rebuild_menu(), sync_icons(), refresh()
    APP->>WM: apply_config(config)
    WM->>WM: dashboard, logs and inventory windows re-theme and rebuild
    opt log settings changed and logs are running
        APP->>APP: restart_logs()
    end
    SD-->>U: "Settings applied."
```

The same path is used by every other configuration change made from the GUI. Examples are the
tray menu **Indicators** toggles (`toggle_indicator`) and the dashboard edit operations
(`save_dashboard`). In every case, the change is saved first and then applied through the
`CONFIG` topic, so the file and the running state never diverge.

## Log following

The user opens the log viewer for the first time. With `logs.source = auto` and a systemd
journal, two journal sources are created (kernel and system). The diagram shows one source and
the restart behavior.

```mermaid
sequenceDiagram
    autonumber
    actor U as User
    participant LW as LogWindow (GUI)
    participant APP as SysTrailApp
    participant SV as Services
    participant F as LogFollower
    participant T as systrail-log-journal-kernel
    participant SRC as JournalSource
    participant J as journalctl process
    participant B as EventBus
    U->>LW: tray menu, Logs
    LW->>LW: showEvent() first time
    LW->>APP: on_first_show() is start_logs()
    APP->>SV: create_log_follower(config, on_record, on_error)
    SV->>SV: setup_log_sources(config.logs) decision table
    SV-->>APP: LogFollower(sources, backlog=200)
    APP->>F: start()
    F->>T: Thread per source
    T->>SRC: backlog(200)
    SRC->>J: journalctl -o json --no-pager -q -k -n 200
    J-->>SRC: JSON lines
    SRC-->>T: LogRecord list
    loop each record
        T->>B: on_record publishes LOG
        B-->>LW: queued log_record signal, add_record() buffers it
    end
    T->>SRC: follow(stop)
    SRC->>J: journalctl -o json -f --after-cursor=CURSOR -k
    loop while not stopped
        SRC->>SRC: selector.select(0.25 s), check the stop event
        J-->>SRC: new JSON line
        SRC-->>T: LogRecord
        T->>B: publish(LOG, record)
    end
    Note over LW: LogTableModel flushes buffered rows every 200 ms
    alt journalctl exits or raises LogSourceError
        SRC-->>T: error or end of iterator
        T->>APP: on_error(source, message) publishes STATUS log:NAME
        APP-->>LW: add_problem() shows the banner
        T->>T: stop.wait(delay), delay 1, 2, 4 ... 30 s
        T->>SRC: follow(stop) again, delay reset after a delivered record
    end
```

For a classic file (`FileTailSource`) the follow loop polls the file every 0.25 s. **Rotation**
is detected when the inode of the path changes (`logrotate` with `create`); the source reopens
the new file from its start. **Truncation** is detected when the size becomes smaller than the
read offset (`copytruncate`); the source seeks back to 0. `KmsgSource` reads `/dev/kmsg` in
non-blocking mode. `EPIPE` means the kernel ring buffer overwrote unread records; the source
resumes with the next record and deduplicates by sequence number.

## Second instance forwards a command

The user runs `systrail dashboard` while SysTrail is already in the tray (or clicks the
**SysTrail Dashboard** launcher, or clicks a panel applet).

```mermaid
sequenceDiagram
    autonumber
    actor U as User
    participant P2 as Second process run_tray
    participant G2 as SingleInstance (second)
    participant LS as QLocalServer systrail-UID
    participant G1 as SingleInstance (primary)
    participant WM as WindowManager (primary)
    U->>P2: systrail dashboard
    P2->>G2: acquire()
    G2->>LS: send_command("ping")
    LS->>G1: newConnection
    G1->>G1: _accept() reads "ping", nothing to do
    G2-->>P2: False, another instance runs
    P2->>LS: send_command("dashboard")
    LS->>G1: newConnection
    G1->>G1: _read_line() gives "dashboard", in COMMANDS
    G1->>WM: on_command("dashboard") is SysTrailApp.handle_command, then windows.open
    WM->>WM: open_dashboard() creates or raises the window, refresh(force=True)
    P2-->>U: exit code 0
```

If the primary instance crashed and left a stale socket, `ping` fails. `listen()` fails too, so
`acquire()` removes the stale server with `QLocalServer.removeServer()` and listens again.

## External configuration change

`systrail config set interval_s 5` runs in another process, without Qt, while the tray runs.

```mermaid
sequenceDiagram
    autonumber
    actor U as User
    participant CLI as cli.cmd_config
    participant CS as ConfigStore (CLI)
    participant F as config.json
    participant IPC as ui.ipc.send_command
    participant LS as QLocalServer systrail-UID
    participant W as ConfigWatcher (tray)
    participant APP as SysTrailApp
    U->>CLI: systrail config set interval_s 5
    CLI->>CS: save(config)
    CS->>F: temporary file, fsync, rename over config.json
    CLI->>IPC: send_command("reload-config") over a Unix socket in $TMPDIR or /tmp
    IPC->>LS: one line, no Qt import
    LS->>APP: handle_command("reload-config")
    APP->>APP: reload_config(): load_existing(), content differs from the last applied
    APP->>APP: apply_config(config)
    F-->>W: fileChanged / directoryChanged (inode replaced)
    W->>W: re-add the file, debounce 300 ms, signature changed
    W->>APP: reload_config(): same content as applied, nothing to do
```

Without a running tray the message is simply not delivered (`send_command` returns False). The
watcher alone is enough when the message cannot be sent; the message covers file systems that do
not deliver change notifications (NFS, sshfs). `reload_config()` compares the loaded content with
the configuration last applied, so the tray's own saves (already applied through the store
listener) are ignored, and a file that is missing or not valid JSON (an editor halfway through
saving) is ignored until it is valid again, without being renamed aside.

## Inventory refresh and export

```mermaid
sequenceDiagram
    autonumber
    actor U as User
    participant IW as InventoryWindow (GUI)
    participant WK as systrail-inventory thread
    participant IB as InventoryBuilder
    participant PR as Provider x12
    participant CTX as InventoryContext
    participant EX as Exporter
    U->>IW: Refresh (or first open)
    IW->>IW: refresh() disables the button
    IW->>WK: Thread(target=_collect)
    WK->>IB: collect_inventory()
    IB->>CTX: InventoryContext(SysFS, CommandRunner, env)
    IB->>IB: InventoryBuilder(ctx).add_sections(DEFAULT_SECTIONS)
    loop DEFAULT_SECTIONS os, machine, processor, ... kernel
        IB->>PR: build(ctx)
        PR->>CTX: fs.read_text, run_optional(lspci or dmidecode), pci_names()
        alt provider fails
            PR-->>IB: section node with an Error child
        else
            PR-->>IB: section InventoryNode
        end
    end
    IB-->>WK: root InventoryNode "System"
    WK-->>IW: loaded.emit(root), queued to the GUI thread
    IW->>IW: set_root(root), populate_tree(), apply_filter(search)
    U->>IW: Export as Markdown
    IW->>EX: export_inventory(root, "markdown")
    EX->>EX: root.accept(visitor) calls enter and leave on each node
    EX-->>IW: text
    IW->>IW: write the file
```

The command line runs the same chain synchronously:
`systrail inventory --format html -o inventory.html`.

## Installer

`./install.sh` on an Ubuntu 24.04 GNOME desktop, interactive mode.

```mermaid
sequenceDiagram
    autonumber
    actor U as User
    participant I as install.sh
    participant L as scripts/lib
    participant PM as apt (sudo)
    participant FS as Files
    participant M as Install manifest
    participant W as systrail wizard
    participant DE as Desktop (gsettings, kpackagetool)
    U->>I: ./install.sh
    I->>I: parse_args(), refuse root unless --system
    I->>L: detect_platform(): os_release_get, normalize_distro
    L-->>I: distro ubuntu 24.04, family debian, desktop gnome, session wayland
    I->>L: compute_paths() for PREFIX, VENV_DIR, CONFIG_DIR, MANIFEST_PATH
    I->>U: print_summary(), confirm "Continue?"
    I->>M: manifest_init() with header mode and prefix
    I->>L: step_packages(): PKG_MAP for ubuntu, use_pyside6
    I->>PM: install the missing packages only
    I->>M: pkg:apt:NAME for each package installed now
    I->>U: step_sensors(): RAPL access? drivetemp?
    opt RAPL access accepted
        I->>FS: groupadd systrail, gpasswd -a USER, udev rule, udevadm trigger
        I->>M: group, usergroup, udev
    end
    I->>FS: step_application(): python3 -m venv --system-site-packages, pip install the source tree
    I->>M: venv, file systrail launcher, desktop entry, icon, man page
    I->>DE: step_applet(): GNOME 45+ extension, enable AppIndicator
    I->>M: gnome-ext, gnome-ext-enable, dir
    I->>U: step_voices(): Piper voice? Kokoro?
    I->>FS: download the models into voices/
    I->>W: step_wizard(): systrail wizard (language, indicators, colors, alert outputs)
    W->>FS: ~/.config/systrail/config.json
    I->>M: config
    I->>U: step_autostart(): "Start SysTrail at login?"
    I->>FS: ~/.config/autostart/systrail.desktop or systemd user unit
    I->>M: autostart or systemd-unit
    I->>U: step_start(): "Start SysTrail now?"
    I->>FS: setsid -f systrail run, output to ~/.local/state/systrail/systrail.log
```

Every step records what it changed in the manifest **as soon as it changes it**. If the
installer is interrupted, `uninstall.sh` can still undo the steps already done. `--dry-run`
prints each command instead of running it, and `--yes` takes the default answer for every
question.

## Uninstaller

```mermaid
sequenceDiagram
    autonumber
    actor U as User
    participant X as uninstall.sh
    participant M as Install manifest
    participant P as Running SysTrail
    participant DE as Desktop
    participant FS as Files
    participant SYS as System (sudo)
    U->>X: ./uninstall.sh
    X->>M: load_manifest(), mode and prefix from the header
    X->>U: confirm
    X->>P: stop_instance(): systemctl --user disable --now, pkill venv python
    X->>DE: remove_desktop_integration(): disable GNOME extension, kpackagetool remove plasmoid
    Note over X,DE: AppIndicator is disabled only if the installer enabled it
    X->>FS: remove_files() in reverse order, each path checked by safe_path
    X->>SYS: remove_sensor_access(): udev rule, udevadm reload and trigger, gpasswd -d, groupdel
    X->>U: "Delete the configuration?" (default no, --purge yes)
    X->>FS: remove_config()
    X->>U: "Remove the packages added by the installer?" (default no)
    X->>SYS: remove_packages() only the pkg entries of the manifest
    X->>FS: delete the manifest, finish()
```

Without a manifest (for example after a manual copy), the uninstaller cleans the default paths
computed by `compute_paths()`. It never removes a package that was present before the
installation, because only packages installed by the installer are recorded.
