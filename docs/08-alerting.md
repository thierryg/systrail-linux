# 08. Alerting

SysTrail warns the user when a metric crosses its threshold, even when no window is open. This
chapter describes the rule model, the processing chain and the three outputs: desktop
notification, soft beep and voice.

## Rule model

Every metric has a `ThresholdConfig` (`config/schema.py`). The defaults come from the catalog
(see the [metric catalog](07-metrics-reference.md#metric-catalog)).

| Field | Meaning |
|---|---|
| `enabled` | Evaluate this rule |
| `comparator` | `>` fires when the value goes above `value`; `<` fires when it goes below (battery level, available memory) |
| `value` | Limit, in the base unit of the metric (bytes for `memory.available`, °C, W, …). The settings dialog shows it in a friendly unit (MiB, MiB/s) and converts back |
| `duration_s` | Hold time: the breach must last this long before FIRING (0 fires at once) |
| `hysteresis` | Recovery margin: a `>` rule resolves at `value − hysteresis`, a `<` rule at `value + hysteresis` |
| `cooldown_s` | Reminder period while still breached; 0 disables reminders |
| `message` | Optional template with `{label}`, `{value}`, `{limit}` |
| `actions.notify`, `actions.beep`, `actions.voice` | Outputs for this metric |

An output runs only when **both** the per-metric action and the global switch are on:
`notifications.enabled`, `beep.enabled` or `voice.enabled`. A global switch therefore mutes
every metric at once without losing the per-metric choices. The setup wizard (and
`systrail wizard --alerts`) sets both levels at once: its answers become the global switches and
the actions of every metric whose threshold is enabled.

## Processing chain

```mermaid
flowchart LR
    S["SAMPLES<br/>(engine thread)"] --> AP["AlertPipeline.on_samples"]
    AP --> AE["AlertEngine.evaluate<br/>state machine per metric"]
    AE -- "AlertEvent list" --> AP
    AP --> TK["AlertTracker.update<br/>tray border, tooltips, state file"]
    AP --> BUS["publish ALERT"]
    AP --> D["AlertDispatcher.handle"]
    D --> CF["commands_for(event)<br/>routing: per-metric AND global"]
    CF --> Q[["queue (64)<br/>systrail-alerts"]]
    Q --> NC["NotifyCommand"] --> N["Notifier chain"]
    Q --> BC["BeepCommand"] --> B["SoftBeeper"] --> P["AudioPlayer chain"]
    Q --> SC["SpeakCommand"] --> SS["SerializedSpeaker<br/>systrail-speech"] --> E["Piper / Kokoro / eSpeak NG"] --> P
```

1. `AlertPipeline.on_samples()` runs in the engine thread right after each poll. Evaluation
   is a few comparisons per enabled rule.
2. `AlertEngine.evaluate()` returns the events of this poll (see the
   [alert state machine](05-state-machines.md#alert-rule)).
3. For each event: `AlertTracker.update()` (drives the tray red border and the `alerts` list of
   the state file), `bus.publish(ALERT)`, then `AlertDispatcher.handle()`.
4. `handle()` only creates Command objects and puts them in a bounded queue. The worker thread
   `systrail-alerts` executes them one after another. A failing command is logged and recorded
   in `AlertDispatcher.failures`; it never affects the next one.

### Messages

`alerting/messages.py` builds the text with `build_message(key, state, value, limit,
template)`:

| Event | Default template (translated) | Example (English) |
|---|---|---|
| FIRING, REMINDER | `{label} is {value} (threshold {limit})` | `CPU temperature is 93 °C (threshold 90 °C)` |
| RESOLVED | `{label} is back to normal ({value})` | `CPU temperature is back to normal (78 °C)` |
| CLEARED | `{label}: alert cleared` | `CPU temperature: alert cleared` (never shown in a notification) |

`{label}` is the translated metric label. `{value}` and `{limit}` are formatted with the metric
unit (`format_value`): `1.5 GiB`, `12.3 MiB/s`, `45 W`. A user template replaces the FIRING and
REMINDER text only. Unknown placeholders stay as they are. A malformed template (`"{"` or a
format specification such as `{value:.2f}`) raises `ValueError` inside `render_template`, and
`build_message` falls back to the default template. A typo in the settings therefore never
suppresses an alert.

### Routing

| Event | Notification | Beep | Voice |
|---|---|---|---|
| FIRING | Title "SysTrail alert", icon `dialog-warning`, configured urgency and timeout | yes | message spoken |
| REMINDER | same as FIRING | yes | yes |
| RESOLVED | Title "SysTrail: back to normal", icon `dialog-information`, urgency `low` | no | no |
| CLEARED | no (the rule was disabled or edited by the user) | no | no |

The **Test** buttons of the settings call `SysTrailApp.test_alert(action, config)` with the
dialog's current (not yet applied) values. It asks `Services.create_test_dispatcher()` for a
dedicated, synchronous `AlertDispatcher` built from that configuration (its own beeper and
speaker), runs `AlertDispatcher.test(action)` in a short-lived worker thread, and closes the
dispatcher when the action has completed. `test()` ignores the enable switches, so the user can
check an output before enabling it. The live dispatcher is never reconfigured, so the test
always uses the edited settings and never speaks through a closed speaker.

## Desktop notifications

`create_notifier()` probes four back-ends in order and keeps the first that works. All of them
call `org.freedesktop.Notifications.Notify` on the session bus, so they work with GNOME Shell,
KDE Plasma, `xfce4-notifyd`, `dunst`, `mako` and `swaync`.

| Order | Class | Mechanism | Probe |
|---|---|---|---|
| 1 | `JeepneyNotifier` | Pure-Python D-Bus (`jeepney`), signature `susssasa{sv}i`; no child process | `jeepney` importable and a session bus (`DBUS_SESSION_BUS_ADDRESS` or `$XDG_RUNTIME_DIR/bus`) |
| 2 | `DBusNotifier` | `gdbus call --session --dest org.freedesktop.Notifications ... Notify` with GVariant text arguments (`gvariant_string` escapes quotes and backslashes) | `gdbus` in `PATH` and a session bus |
| 3 | `NotifySendNotifier` | `notify-send -a SysTrail -u <urgency> -t <ms> [-i icon] -- title body` (`--` protects a title starting with `-`) | `notify-send` in `PATH` |
| 4 | `QtNotifier` (`ui/app.py`) | `QSystemTrayIcon.showMessage()` on the first tray icon, through a queued signal (the worker thread cannot touch widgets) | Used when the chain ends with `NullNotifier` (`is_null_notifier()`) |
| — | `NullNotifier` | Records and drops | Last resort (CLI without a tray) |

Urgency maps to the `urgency` hint byte: `low` 0, `normal` 1, `critical` 2. Notification
servers usually keep `critical` notifications on screen until they are dismissed.

## Soft beep

The beep is meant to be noticed without being unpleasant, and to work on any sound stack
without a sound file.

* **Synthesis** (`alerting/audio.py`). `synthesize_tone(frequency_hz, duration_ms, volume,
  22050, repeat, gap_ms)` generates a sine wave at 22 050 Hz, 16-bit mono. Each tone has a 15 ms
  Hann (raised cosine) fade-in and fade-out, which removes the click of a hard start or stop.
  Tones are repeated `repeat` times with a 110 ms gap (`DEFAULT_GAP_MS`).
* **Cache** (`SoftBeeper.wav_path()`). The WAV is written once per settings tuple (frequency,
  duration, volume, repeat, gap) into a private `mkdtemp` directory. It is rewritten only when
  the settings change and removed by `close()`.
* **Playback** (`AudioPlayer`). The first installed player of `PLAYERS` is used:

  | Player | Command | Stack |
  |---|---|---|
  | `pw-play` | `pw-play <wav>` | PipeWire |
  | `paplay` | `paplay <wav>` | PulseAudio, or PipeWire's Pulse server |
  | `aplay` | `aplay -q <wav>` | ALSA |
  | `ffplay` | `ffplay -nodisp -autoexit -loglevel quiet <wav>` | FFmpeg |

  The player that worked last is tried first next time. Each run has a timeout of the sound
  duration plus 5 seconds, so a stuck audio server cannot block the alert worker.
* **Defaults.** 880 Hz (A5), 220 ms, volume 0.25, 2 tones: about half a second.
* `create_beeper()` returns `NullBeeper` when no player is installed.

## Text-to-speech

The voice speaks the alert message in the **voice language**: `voice.language` (*Settings >
Alerts > Voice language*, wizard, installer `--voice-language`), where `auto`, the default,
means the interface language. `speech_language(cfg, ui)` resolves it, and every speaker calls
it before each message, so a live change of either language takes effect at the next alert. The
dispatcher rebuilds the spoken text in that language (`build_message(..., language=)` and
`tr_in`), so the notification may be in French while the voice speaks Japanese.

| Engine | Class | Requirements | Notes |
|---|---|---|---|
| Piper | `PiperSpeaker` | `piper` command or the `piper-tts` Python module, and a voice model `*.onnx` with its `*.onnx.json` | Fast neural TTS, runs on CPU. The CLI receives the text on standard input: `piper --model M --output_file F --length_scale 1/speed` |
| Kokoro | `KokoroSpeaker` | `kokoro-onnx` module, `kokoro-v1.0.onnx` and `voices-v1.0.bin` | Higher quality, 82 M parameters, model loaded once and kept in memory; slower first message |
| eSpeak NG | `EspeakSpeaker` | `espeak-ng` (or `espeak`) | Robotic but always available on the supported distributions; plays directly |

**Engine selection.** `create_speaker(cfg)` with `engine = auto` takes the first available of
`piper`, `kokoro`, `espeak`. An explicit engine that is not available falls back to `auto` with
a warning, then to `NullSpeaker`.

**Voice selection.**

* *Piper.* `PiperSpeaker.find_model()` keeps `voice.piper_model` only when it speaks the
  language: `model_language()` reads the model's locale from its `.onnx.json`
  (`"language": {"code": "fr_FR"}`, else `espeak.voice`), else from the file name prefix, and
  `model_matches()` compares the primary language (so `pt` accepts `pt_BR` and `pt_PT`,
  `zh-Hant` accepts `zh_TW` and `zh_CN`). A model of another language is replaced by a
  downloaded model of the spoken language: `language_model()` looks in
  `~/.local/share/systrail/voices/` and its `piper/` subfolder for the first `*.onnx` with its
  `.onnx.json` whose name starts with a prefix of the language (`PIPER_PREFIXES`, for example
  `fr_FR`, `fr`). When there is none, the configured model is kept (better than silence) and
  `voice_mismatch(cfg, language, engine)` returns the translated hint "No Piper voice for
  {language}: download one (Settings > Alerts) or use another engine", shown in the settings.
  Without a configured model the last resort is an English voice. The installer downloads one voice per language from the Piper voice
  repository (`scripts/lib/voices.sh`), and the prefixes prefer exactly those voices:
  Portuguese looks for `pt_BR` first (the interface is Brazilian Portuguese, the installer
  downloads `pt_BR-faber-medium`), Traditional Chinese accepts `zh_CN-huayan-medium`. Piper has
  no voice for Indonesian, Japanese and Korean. The speed is honored by every Piper path: the
  CLI gets `--length_scale 1/speed`; with the Python module, piper-tts 1.2 receives
  `length_scale` and piper-tts 1.3 and later receive `syn_config=SynthesisConfig(length_scale=...)`.
  For these languages the settings show the mismatch hint and no download button. Select
  `espeak` (all three languages) or `kokoro` (Japanese) as the engine for them.
* *Kokoro.* `KOKORO_LANGUAGES` maps the UI language to a Kokoro language and a default voice
  (`en` → `en-us`/`af_heart`, `fr` → `fr-fr`/`ff_siwis`, `es`, `pt` → `pt-br`, `ja`,
  `zh-Hant` → `cmn`). `voice.kokoro_voice` is used only when its first letter fits the
  language (`KOKORO_VOICE_PREFIXES`: `a`/`b` English, `f` French, `e` Spanish, `i` Italian, `p`
  Portuguese, `j` Japanese, `z` Mandarin, `h` Hindi); otherwise the language default is used, so
  `af_heart` never reads French text. Other languages fall back to American English and
  `voice_mismatch()` returns "Kokoro has no voice for {language}: use Piper or espeak-ng". The
  installer passes the language default to the wizard (`--kokoro-voice`).
* *eSpeak NG.* `ESPEAK_VOICES` maps each language to an eSpeak voice. Speed is
  `175 × speed` words per minute and amplitude `150 × volume`.

**Voice download.** `systrail/alerting/voices.py` holds `PIPER_VOICES`, the voice of each
language (the same table as `PIPER_VOICES` in `scripts/lib/voices.sh`;
`tests/test_alerting_voices.py` checks that they are identical). The **Download voice for
{language}** button of *Settings > Alerts* calls `download_piper_voice()` in a worker thread:
model then configuration from `huggingface.co/rhasspy/piper-voices`, written as `.part` files
and renamed, JSON configuration validated, partial files removed on error or cancel. A
`QProgressDialog` shows the progress (signals queued to the GUI thread) and its Cancel button
stops the transfer. Success fills the Piper model field; errors are shown under the button and
never raised. The downloader is injectable, so the tests run offline.

```mermaid
sequenceDiagram
    participant U as User
    participant P as AlertsPage
    participant T as Worker thread
    participant H as huggingface.co
    U->>P: Download voice for Français
    P->>P: QProgressDialog, Event cancel
    P->>T: download_piper_voice("fr", voices_dir, progress)
    T->>H: GET fr_FR-siwis-medium.onnx
    T-->>P: download_progress(done, total)
    T->>H: GET fr_FR-siwis-medium.onnx.json
    T->>T: json.load (validation)
    T-->>P: download_finished(path, "")
    P->>P: piper_model = path, refresh_voice_hint()
```

**Rendering and playback.** `EngineSpeaker._play_wav()` renders to a temporary WAV, scales it to
`voice.volume` (`scale_wav_volume`), plays it with the `AudioPlayer` chain and deletes it.

**Serialization.** The dispatcher wraps the speaker in `SerializedSpeaker`. `say()` returns at
once; the `systrail-speech` thread speaks one text at a time. When three texts are already
waiting, a new text is appended to the last one, so an alert storm produces one long sentence
instead of minutes of speech. Changing `voice.engine` in the settings closes the old speaker and
builds a new one. Other voice changes are applied with `configure()`.

## Alert state in the user interface

| Place | What it shows | Source |
|---|---|---|
| Tray icon | Red rounded border, blinking every 600 ms (if `tray.blink_on_alert`) | `AlertTracker.keys()` at each `TrayController.refresh()` |
| Tray tooltip | Alert messages of the indicator's metrics | `SysTrailApp.alert_messages()` |
| Dashboard | Red panel border and a red dot after the title | `alert_keys` passed to `PanelWidget.set_data()` |
| State file and applets | `alerts` list and `metrics.<key>.alert = true`; the applets color the value red | `build_state()` |
| `systrail metrics` | `!` mark for a value beyond its threshold (instant check, no hold time) | `_metric_rows()` |

## Known limitations

* **Traditional Chinese Piper voice.** Piper has no Taiwanese voice. The installer downloads
  `zh_CN-huayan-medium` (Mandarin, the only Piper Chinese voice) and `PiperSpeaker` accepts it
  for `zh-Hant` (`PIPER_PREFIXES`: `zh_TW`, then `zh_CN`). It reads Traditional Chinese text, but
  with a Mainland accent and voice.
