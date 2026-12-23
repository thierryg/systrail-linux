# 05. State Machines

Four behaviors of SysTrail are clearer as state machines: an alert rule, a log source thread, a
tray indicator, and the installer steps.

## Alert rule

Each metric with an enabled threshold has one alert machine. It is implemented with the
**State pattern** in `alerting/engine.py`. The stateless singletons `NORMAL`, `PENDING` and
`FIRING` (instances of `_Normal`, `_Pending`, `_Firing`) decide the transition for one sample.
The per-metric data (`since`, `last_emit`, `last_event`, current threshold) lives in a
`_Context`.

```mermaid
stateDiagram-v2
    [*] --> Normal
    Normal --> Pending: breached and duration_s > 0 / since = now
    Normal --> Firing: breached and duration_s = 0 / emit FIRING
    Pending --> Normal: not breached
    Pending --> Firing: breached and now - since >= duration_s / emit FIRING
    Pending --> Pending: breached, hold time not reached
    Firing --> Normal: recovered(value, limit, hysteresis) / emit RESOLVED
    Firing --> Firing: breached and now - last_emit >= cooldown_s > 0 / emit REMINDER
    Firing --> Firing: in the hysteresis band, or cooldown not elapsed
    Firing --> [*]: rule disabled or parameters changed / emit CLEARED
    Normal --> [*]: context deleted
```

### Predicates

`Comparator` (`core/model.py`) defines the two predicates. For `ABOVE` (`>`):

| Predicate | Formula |
|---|---|
| `breached(v, limit)` | `v > limit` |
| `recovered(v, limit, h)` | `v <= limit − h` |

For `BELOW` (`<`) the formulas are mirrored: `v < limit` and `v >= limit + h`.

With hysteresis `h > 0`, the band `]limit − h, limit]` keeps a firing alert firing. A value that
oscillates around the limit therefore produces one FIRING and one RESOLVED instead of a burst of
notifications. Percentage metrics get `h = 5` by default (`MetricConfig.default_for`).

### Events and timing

| Event | When | Outputs (`AlertDispatcher.commands_for`) |
|---|---|---|
| `FIRING` | Entering `Firing` | notify (configured urgency), beep, voice, each if enabled for the metric **and** globally |
| `REMINDER` | Still breached in `Firing` and `cooldown_s` elapsed since the last FIRING/REMINDER | same as FIRING |
| `RESOLVED` | Leaving `Firing` | notify only, urgency `low`, title "SysTrail: back to normal" |
| `CLEARED` | A `Firing` context deleted by a configuration change (see below) | none: the tracker and the state file drop the alert, the user is not notified |

Timing uses `Clock.monotonic()`, so a wall clock change (NTP step, suspend and resume) neither
fires nor delays alerts. The hold time is measured between samples. With `interval_s = 2` and
`duration_s = 30`, FIRING is emitted on the first sample at least 30 s after the first breach.

### Special inputs

| Input | Behavior |
|---|---|
| Sample missing for this key (collector failed) | Keep the current state (no false RESOLVED during a transient sensor error) |
| `NaN` or infinite value | Same as missing |
| Metric or threshold disabled | Context deleted; a `Firing` context emits **CLEARED** (a `Pending` one emits nothing) |
| Threshold parameters changed (`enabled`, `comparator`, `value`, `duration_s`, `hysteresis`) | `update_config` deletes the context and returns a **CLEARED** event for a `Firing` one. The machine restarts in `Normal` at the next sample |
| Only `cooldown_s`, `message` or actions changed | Context kept, new threshold object attached |
| Invalid comparator string | `ValueError` caught, warning logged, context deleted (CLEARED if it was `Firing`) |

`AlertPipeline.update_config()` publishes the CLEARED events returned by
`AlertEngine.update_config()` like any other event: `AlertTracker` drops the key, so the red tray
border and the state file alert disappear at once. `AlertDispatcher.commands_for()` returns no
command for CLEARED: a change made by the user is not news, so nothing is shown, beeped or
spoken.

## Log source thread

`LogFollower._run(source)` drives each source through a backlog phase and a follow loop with
exponential backoff (`logs/follower.py`).

```mermaid
stateDiagram-v2
    [*] --> Backlog: start()
    Backlog --> Following: backlog(n) done, or failed and reported
    Backlog --> Stopped: stop event set
    Following --> Following: record delivered / on_record(record)
    Following --> Waiting: follow() ended or raised / on_error(name, message)
    Following --> Stopped: stop event set
    Waiting --> Following: delay elapsed / restarts += 1
    Waiting --> Stopped: stop event set during the wait
    Stopped --> [*]
    note right of Waiting
        delay = 1 s at first, doubled after each failure up to 30 s,
        reset to 1 s when the last follow() delivered a record
    end note
```

| Phase | Source behavior |
|---|---|
| Backlog | `JournalSource`: `journalctl -o json -n N` (15 s timeout). `FileTailSource`: reads the file backwards by blocks until N lines. `KmsgSource`: reads every record still in the ring buffer and keeps the last N |
| Following | `JournalSource`: `journalctl -f --after-cursor=<last cursor>` (or `-n 0`), read with `selectors` and a 0.25 s timeout. `FileTailSource`: poll every 0.25 s, rotation and truncation detection. `KmsgSource`: non-blocking reads every 0.25 s, `EPIPE` handling, sequence deduplication |
| Waiting | `stop_event.wait(delay)`; the wait ends at once when the follower stops |
| Stopped | The journal child is ended with `terminate_process()`: `terminate()`, `wait(1 s)`, then `kill()` |

Because the journal source remembers the cursor of the last record, a restart resumes exactly
after it: no gap and no duplicate.

## Tray indicator

Each enabled indicator owns a `QSystemTrayIcon`. Its look is computed at every `refresh()` from
three inputs: the alert keys from `AlertTracker`, `TrayController.paused` and the blink phase
`TrayController.blink_on`.

```mermaid
stateDiagram-v2
    [*] --> Normal: sync_icons() creates the icon
    Normal --> Alert: a metric of the indicator is in the AlertTracker
    Alert --> Normal: RESOLVED removes the last alert key
    state Alert {
        [*] --> BorderOn
        BorderOn --> BorderOff: blink tick 600 ms
        BorderOff --> BorderOn: blink tick 600 ms
    }
    Normal --> Paused: Pause menu / engine.stop()
    Alert --> Paused: Pause menu
    Paused --> Normal: Resume menu / engine.start()
    Normal --> [*]: indicator disabled or removed / _remove_icon()
```

| State | Rendering (`IconRenderer`) | Notes |
|---|---|---|
| Normal | Background, style layer (graph, bar, gauge or text), label, value, thin red threshold line | Series colors come from `MetricConfig.color` |
| Alert, border on | Normal layers plus a red rounded border (`ALERT_COLOR = #f2495c`) | Blinking only if `tray.blink_on_alert`; otherwise the border stays on |
| Alert, border off | Normal layers | |
| Paused | Normal layers dimmed, with a pause symbol overlay | The engine thread is stopped; the blink timer is stopped; the graph freezes |

`_update_blink(any_alert)` starts the shared `QTimer` (600 ms, `BLINK_MS`) when at least one
indicator is in alert, blinking is enabled and the tray is not paused. Otherwise it stops the
timer and forces `blink_on = True`. All icons blink in phase because they share the timer.

## Installer steps

`install.sh` runs a linear sequence of steps. Each step can be skipped by an option or a
question, and each records its changes in the manifest before going on.

```mermaid
stateDiagram-v2
    [*] --> ParseArgs
    ParseArgs --> Detect: options valid
    ParseArgs --> Failed: unknown option, exit 2
    Detect --> Summary: supported distribution
    Detect --> Failed: unsupported distribution, exit 3
    Summary --> Aborted: user answers no
    Summary --> Packages: confirmed or --yes
    Packages --> Sensors: done or --no-packages
    Sensors --> Application
    Application --> Applet: venv and files installed
    Application --> Failed: no Python 3.9 or pip failure
    Applet --> Voices: done or --no-applet
    Voices --> Wizard: done or --no-voices
    Wizard --> Autostart
    Autostart --> Start
    Start --> Done
    Done --> [*]
    Aborted --> [*]
    Failed --> [*]: on_error trap prints the failing line and the uninstall hint
```

| Step | Function | Records in the manifest |
|---|---|---|
| Packages | `step_packages` | `pkg:<manager>:<name>` for each package installed now (`pkg:dnf:epel-release` on RHEL) |
| Sensors | `step_sensors` (`setup_rapl_access`, `setup_drivetemp`) | `group`, `usergroup`, `udev`, `modules-load` |
| Application | `step_application` | `venv`, `file` (launcher, desktop entry, icon, man page) |
| Applet | `step_applet` (`install_gnome_applet`, `install_kde_applet`, `install_xfce_applet`) | `gnome-ext`, `gnome-ext-enable`, `dir`, `plasmoid`, `file` |
| Voices | `step_voices` (`install_piper`, `install_kokoro`) | `dir` (voices directory) |
| Wizard | `step_wizard` | `config` |
| Autostart | `step_autostart` | `autostart` or `systemd-unit` |
| Start | `step_start` | `dir` (state directory) |

The exit codes are 0 (success), 1 (failure), 2 (usage error), 3 (unsupported distribution) and
130 (interrupted by `Ctrl+C`).
