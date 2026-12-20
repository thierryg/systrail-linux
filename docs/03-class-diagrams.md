# 03. Class Diagrams

This chapter has one class diagram per package. Diagrams show the public members that matter
for understanding the design. Private helpers are listed only when they carry a pattern (for
example the alert states). Types are simplified: `dict`, `list` and `Optional` are written
without their parameters when this keeps the diagram readable.

Notation: `<|--` inheritance, `*--` composition (owned lifetime), `o--` aggregation (shared),
`-->` association or dependency, `..|>` protocol realization. `<<abstract>>` marks an
`abc.ABC`, `<<dataclass>>` a `@dataclass`, `<<enum>>` an `enum.Enum`.

## core: domain model, bus, engine

```mermaid
classDiagram
    class Unit {
        <<enum>>
        PERCENT
        BYTES
        BYTES_PER_SECOND
        CELSIUS
        WATTS
        WATT_HOURS
        ...
    }
    class Family {
        <<enum>>
        CPU
        GPU
        MEMORY
        DISK
        NETWORK
        FILESYSTEM
        PRESSURE
        SENSORS
        POWER
        SYSTEM
    }
    class Comparator {
        <<enum>>
        ABOVE
        BELOW
        +breached(value, limit) bool
        +recovered(value, limit, hysteresis) bool
    }
    class ThresholdDefaults {
        <<dataclass>>
        +value: float
        +comparator: Comparator
        +duration_s: float
        +enabled: bool
    }
    class MetricSpec {
        <<dataclass frozen>>
        +key: str
        +label: str
        +short: str
        +family: Family
        +unit: Unit
        +color: str
        +minimum: float
        +maximum: Optional~float~
        +threshold: ThresholdDefaults
        +enabled_by_default: bool
        +autoscale() bool
    }
    class Sample {
        <<dataclass frozen>>
        +key: str
        +value: float
        +timestamp: float
        +details: dict
    }
    class Topic {
        <<enum>>
        SAMPLES
        ALERT
        LOG
        CONFIG
        STATUS
    }
    class EventBus {
        -_handlers: dict
        -_lock: Lock
        +subscribe(topic, handler) Callable
        +publish(topic, payload) int
        +subscribers(topic) int
    }
    class History {
        -_series: dict of deque
        -_lock: Lock
        +size: int
        +resize(size)
        +add_poll(samples)
        +values(key) list
        +samples(key) list
        +latest(key) Sample
        +keys() list
        +clear()
    }
    class StatusEvent {
        <<dataclass>>
        +component: str
        +ok: bool
        +message: str
    }
    class MonitorEngine {
        -_active: set
        -_stop: Event
        -_wake: Event
        +interval: float
        +set_interval(seconds)
        +set_active_keys(keys)
        +available_keys() list
        +poll_once() dict
        +failing() dict
        +start()
        +stop(timeout)
        +running: bool
    }
    class Registry~T~ {
        +kind: str
        +register(name) decorator
        +get(name) type
        +create(name, args) T
        +names() list
        +items() list
    }
    class Clock {
        <<protocol>>
        +monotonic() float
        +time() float
    }
    class SystemClock
    class FakeClock {
        +advance(seconds)
    }
    MetricSpec --> Unit
    MetricSpec --> Family
    MetricSpec *-- ThresholdDefaults
    ThresholdDefaults --> Comparator
    MonitorEngine o-- History
    MonitorEngine o-- EventBus
    MonitorEngine --> Clock
    MonitorEngine ..> StatusEvent : publishes
    MonitorEngine ..> Sample : stores
    EventBus --> Topic
    SystemClock ..|> Clock
    FakeClock ..|> Clock
```

`catalog.py` is a module of functions over the immutable tuple `CATALOG` of 46 `MetricSpec`
objects: `get_spec(key)`, `has_spec(key)`, `keys()`, `by_family()`, plus
`DEFAULT_INDICATORS`. `units.py` holds the formatting functions `format_value`,
`format_bytes`, `format_duration` and `compact_value`.

## collectors: acquisition framework

```mermaid
classDiagram
    class SysFS {
        +root: str
        +path(linux_path) str
        +exists(p) bool
        +read_text(p) str
        +read_optional(p) Optional~str~
        +read_int(p) int
        +read_lines(p) list
        +listdir(p) list
        +glob(pattern) list
        +realpath(p) str
        +statvfs(p)
    }
    class CommandRunner {
        +which(program) Optional~str~
        +run(argv, timeout) str
    }
    class FakeRunner {
        +outputs: dict
        +calls: list
    }
    class RateCounter {
        +update(name, value, now) Optional~float~
        +forget(name)
        +names() list
    }
    class Collector {
        <<abstract>>
        +name: str
        +keys: tuple
        #fs: SysFS
        #runner: CommandRunner
        #clock: Clock
        +specs() list
        +available() bool
        +collect(now) list
        #_collect(now)* list
        #sample(key, value, now, details) Sample
    }
    class CpuCollector
    class MemoryCollector
    class DiskCollector
    class NetworkCollector
    class FilesystemCollector
    class LoadCollector
    class PressureCollector
    class SystemCollector
    class ThermalCollector {
        +cpu_temperature(readings)
        +drive_temperatures(readings)
        +throttle_counts()
    }
    class GpuCollector
    class PowerCollector
    class EnergyCollector {
        +unavailable_reason: str
        +total_power(now)
        +energy_wh: float
    }
    FakeRunner --|> CommandRunner
    Collector o-- SysFS
    Collector o-- CommandRunner
    Collector *-- RateCounter
    Collector <|-- CpuCollector
    Collector <|-- MemoryCollector
    Collector <|-- DiskCollector
    Collector <|-- NetworkCollector
    Collector <|-- FilesystemCollector
    Collector <|-- LoadCollector
    Collector <|-- PressureCollector
    Collector <|-- SystemCollector
    Collector <|-- ThermalCollector
    Collector <|-- GpuCollector
    Collector <|-- PowerCollector
    Collector <|-- EnergyCollector
```

`collect(now)` is the Template Method. It calls the subclass hook `_collect(now)` and converts
the expected failure types (`OSError`, `ValueError`, `IndexError`, `KeyError`,
`CommandError`) into `CollectorError(name, message)`. The `sample()` helper refuses a key that
the collector did not declare in `keys`. Any other exception is a bug; `MonitorEngine` still
catches it so that the poll goes on. Each
concrete class is registered with `@COLLECTORS.register("<name>")`. `build_collectors(fs,
runner, clock, only_available=True)` instantiates every registered class and keeps those whose
`available()` is true.

### GPU and power strategies

```mermaid
classDiagram
    class GpuSource {
        <<abstract>>
        +vendor: str
        +available() bool
        +read(now) list
        +drm_cards() list
        +hwmon_dir(card) Optional~str~
    }
    class NvidiaSmiSource {
        +nvidia_pci_devices() list
        +all_suspended() bool
        +read(now) list
    }
    class AmdgpuSource
    class IntelSource
    class GpuReading {
        <<dataclass>>
        +ident: str
        +name: str
        +usage: Optional~float~
        +memory: Optional~float~
        +temperature: Optional~float~
        +power: Optional~float~
    }
    class GpuReader {
        -_shared: dict
        +shared(fs, runner)$ GpuReader
        +active_sources() list
        +available() bool
        +read(now) list
    }
    class GpuCollector
    class RaplDomain {
        <<dataclass>>
        +path: str
        +key: str
        +interface: str
        +top_level: bool
        +max_range_uj: int
        +is_package() bool
        +is_psys() bool
    }
    class RaplReader {
        +permission_denied: bool
        +discover() list
        +readable() bool
        +read(now) dict
    }
    class BatteryReader {
        +battery_paths() list
        +read_battery(path) Battery
        +batteries() list
    }
    class Battery {
        <<dataclass>>
        +name: str
        +status: str
        +capacity: float
        +energy_now: float
        +energy_full: float
        +power_w: float
        +discharging() bool
    }
    class EnergyCollector
    class PowerCollector
    GpuSource <|-- NvidiaSmiSource
    GpuSource <|-- AmdgpuSource
    GpuSource <|-- IntelSource
    GpuSource ..> GpuReading : creates
    GpuReader *-- GpuSource
    GpuCollector o-- GpuReader
    RaplReader *-- RaplDomain
    EnergyCollector *-- RaplReader
    EnergyCollector o-- GpuReader
    EnergyCollector *-- BatteryReader
    PowerCollector *-- BatteryReader
    BatteryReader ..> Battery : creates
```

`GpuReader.shared(fs, runner)` memoizes one reader per runner and `fs.root`, so that
`GpuCollector` and `EnergyCollector` (which adds the GPU power to `power.total`) query the GPU
once per poll.

## config: schema and repository

```mermaid
classDiagram
    class AppConfig {
        <<dataclass>>
        +version: int
        +language: str
        +theme: str
        +interval_s: float
        +history_size: int
        +state_file: bool
        +metrics: dict
        +warnings: list
        +metric(key) MetricConfig
        +needed_keys() list
        +copy() AppConfig
        +to_dict() dict
        +from_dict(raw)$ AppConfig
    }
    class MetricConfig {
        <<dataclass>>
        +enabled: bool
        +color: str
        +default_for(key)$ MetricConfig
    }
    class ThresholdConfig {
        <<dataclass>>
        +enabled: bool
        +comparator: str
        +value: float
        +duration_s: float
        +cooldown_s: float
        +hysteresis: float
        +message: str
        +direction() Comparator
    }
    class AlertActions {
        <<dataclass>>
        +notify: bool
        +beep: bool
        +voice: bool
    }
    class TrayConfig {
        <<dataclass>>
        +icon_size: int
        +window_s: int
        +show_threshold: bool
        +blink_on_alert: bool
    }
    class IndicatorConfig {
        <<dataclass>>
        +id: str
        +label: str
        +metrics: list
        +enabled: bool
        +style: str
        +show_value: bool
    }
    class DashboardConfig {
        <<dataclass>>
        +columns: int
        +range_s: int
    }
    class PanelConfig {
        <<dataclass>>
        +id: str
        +title: str
        +type: str
        +metrics: list
        +width: int
    }
    class NotificationConfig {
        <<dataclass>>
    }
    class BeepConfig {
        <<dataclass>>
    }
    class VoiceConfig {
        <<dataclass>>
    }
    class LogConfig {
        <<dataclass>>
    }
    class ConfigStore {
        +path: Path
        +exists() bool
        +load() AppConfig
        +load_existing() AppConfig or None
        +save(config)
        +add_listener(callback)
        +reset() AppConfig
    }
    AppConfig *-- "46" MetricConfig
    MetricConfig *-- ThresholdConfig
    ThresholdConfig *-- AlertActions
    AppConfig *-- TrayConfig
    TrayConfig *-- "1..*" IndicatorConfig
    AppConfig *-- DashboardConfig
    DashboardConfig *-- "1..*" PanelConfig
    AppConfig *-- NotificationConfig
    AppConfig *-- BeepConfig
    AppConfig *-- VoiceConfig
    AppConfig *-- LogConfig
    ConfigStore ..> AppConfig : loads and saves
```

Every section class has a `from_dict(raw, ..., problems)` class method. It validates each field
with `_get(raw, name, default, check, where, problems)` and keeps the default for an invalid
value. The problems become `AppConfig.warnings` instead of exceptions (see
[chapter 13](13-configuration-reference.md#validation)).

## alerting: rules, dispatcher, outputs

```mermaid
classDiagram
    class AlertEngine {
        -_contexts: dict
        -_lock: Lock
        +update_config(config) list
        +evaluate(samples) list
        +active() dict
        +state_of(key) str
        +reset() list
    }
    class _Context {
        +key: str
        +threshold: ThresholdConfig
        +state: _State
        +since: float
        +last_emit: float
        +last_event: AlertEvent
        +comparator() Comparator
        +event(state, sample) AlertEvent
        +cleared(timestamp) AlertEvent
    }
    class _State {
        <<abstract>>
        +name: str
        +on_sample(ctx, sample, now)* AlertEvent
        #_fire(ctx, sample, now)$ AlertEvent
    }
    class _Normal
    class _Pending
    class _Firing
    class AlertState {
        <<enum>>
        FIRING
        REMINDER
        RESOLVED
        CLEARED
    }
    class AlertEvent {
        <<dataclass frozen>>
        +key: str
        +state: AlertState
        +value: float
        +limit: float
        +comparator: str
        +timestamp: float
        +message: str
        +active: bool
    }
    class AlertDispatcher {
        +notifier: Notifier
        +beeper: Beeper
        +speaker: Speaker
        +failures: list
        +update_config(config)
        +commands_for(event) list
        +handle(event)
        +test(action)
        +join(timeout) bool
        +close(timeout)
    }
    class Command {
        <<abstract>>
        +name: str
        +execute()*
    }
    class NotifyCommand
    class BeepCommand
    class SpeakCommand
    AlertEngine *-- _Context
    _Context --> _State
    _State <|-- _Normal
    _State <|-- _Pending
    _State <|-- _Firing
    AlertEngine ..> AlertEvent : emits
    AlertEvent --> AlertState
    AlertDispatcher ..> Command : creates
    Command <|-- NotifyCommand
    Command <|-- BeepCommand
    Command <|-- SpeakCommand
```

### Alert outputs

The three output families are independent hierarchies, each with a Null Object and a fallback
chain chosen by its factory (`create_notifier`, `create_beeper`, `create_speaker`).

#### Notifiers

```mermaid
classDiagram
    direction TB
    class Notifier {
        <<abstract>>
        +notify(title, body, urgency, timeout_ms, icon)*
    }
    class JeepneyNotifier {
        +probe() bool
    }
    class DBusNotifier {
        +probe() bool
        +command(...) list
    }
    class NotifySendNotifier {
        +probe() bool
        +command(...) list
    }
    class NullNotifier
    Notifier <|-- JeepneyNotifier
    Notifier <|-- DBusNotifier
    Notifier <|-- NotifySendNotifier
    Notifier <|-- NullNotifier
```

#### Soft beep

```mermaid
classDiagram
    direction TB
    class Beeper {
        <<abstract>>
        +beep()*
        +configure(config)
        +close()
    }
    class SoftBeeper {
        +wav_path() str
        +duration_s() float
    }
    class NullBeeper
    class AudioPlayer {
        +installed() list
        +available() bool
        +play(path, timeout)
    }
    Beeper <|-- SoftBeeper
    Beeper <|-- NullBeeper
    SoftBeeper o-- AudioPlayer : pw-play, paplay, aplay
```

#### Text-to-speech

```mermaid
classDiagram
    direction TB
    class Speaker {
        <<abstract>>
        +name: str
        +say(text)*
        +configure(config)
        +close()
    }
    class EngineSpeaker {
        +probe() bool
        #_play_wav(path)
    }
    class PiperSpeaker {
        +find_model(language) str
        +backend() str
    }
    class KokoroSpeaker {
        +model_paths() tuple
        +engine()
    }
    class EspeakSpeaker {
        +program() str
    }
    class SerializedSpeaker {
        +max_pending: int
        +pending() list
        +wait_idle(timeout) bool
    }
    class NullSpeaker
    class AudioPlayer
    Speaker <|-- EngineSpeaker
    Speaker <|-- NullSpeaker
    Speaker <|-- SerializedSpeaker
    EngineSpeaker <|-- PiperSpeaker
    EngineSpeaker <|-- KokoroSpeaker
    EngineSpeaker <|-- EspeakSpeaker
    EngineSpeaker o-- AudioPlayer
    SerializedSpeaker o-- Speaker : wraps
```

`create_notifier()`, `create_beeper()` and `create_speaker()` are factory functions that walk
the chains and return the first working implementation, or the null object. `QtNotifier`
(`ui/app.py`) is a fifth notifier used as a fallback when no D-Bus path works. It shows a tray
balloon through a queued signal.

## logs: sources, follower, buffer

```mermaid
classDiagram
    class LogRecord {
        <<dataclass frozen>>
        +timestamp: float
        +source: str
        +priority: int
        +identifier: str
        +message: str
        +pid: Optional~int~
        +host: str
        +priority_name() str
        +matches_text(text) bool
    }
    class LogSource {
        <<abstract>>
        +name: str
        +kind: str
        +available()* bool
        +backlog(count)* list
        +follow(stop)* Iterator
    }
    class JournalSource {
        +base_args() list
        +follow_args() list
    }
    class FileTailSource {
        +path: str
        +real_path() str
    }
    class KmsgSource {
        +boot_time() float
    }
    class LogFollower {
        +restarts: dict
        +running: bool
        +start()
        +stop(timeout)
    }
    class SourceList {
        +problems: list
    }
    class LogSetup {
        <<dataclass>>
        +sources: list
        +problems: list
        +names() list
    }
    class LogFilter {
        <<dataclass>>
        +text: str
        +regex: bool
        +max_priority: int
        +kinds: set
        +identifiers: set
        +valid() bool
        +matcher() Callable
    }
    class LogBuffer {
        +generation: int
        +max_lines: int
        +resize(n)
        +append(record)
        +extend(records)
        +records(filter) list
        +identifiers() list
    }
    LogSource <|-- JournalSource
    LogSource <|-- FileTailSource
    LogSource <|-- KmsgSource
    LogSource ..> LogRecord : yields
    LogFollower o-- "1..*" LogSource
    SourceList o-- LogSource
    LogSetup o-- LogSource
    LogBuffer *-- LogRecord
    LogBuffer ..> LogFilter : uses
```

`setup_log_sources(config)` returns a `LogSetup`. `create_log_sources(config)` returns the same
sources as a `SourceList`, a `list` subclass that also carries `problems`.

## inventory: composite, builder, visitor

```mermaid
classDiagram
    class InventoryNode {
        +title: str
        +value: str
        +children: list
        +add(title, value) InventoryNode
        +add_if(title, value) Optional
        +section(title) InventoryNode
        +walk() Iterator
        +find(title) Optional
        +find_all(title) list
        +accept(visitor)
        +to_dict() dict
        +from_dict(raw)$ InventoryNode
    }
    class NodeVisitor {
        +enter(node, depth)
        +leave(node, depth)
    }
    class Exporter {
        +export(root) str
        +begin()
        +end()
    }
    class JsonExporter
    class TextExporter
    class MarkdownExporter
    class HtmlExporter
    class InventoryContext {
        +fs: SysFS
        +runner: CommandRunner
        +env: dict
        +uname
        +statvfs
        +platform() PlatformInfo
        +pci_names() dict
        +run_optional(argv) Optional~str~
    }
    class Provider {
        <<abstract>>
        +name: str
        +title: str
        +build(ctx) InventoryNode
        #populate(node, ctx)*
    }
    class OperatingSystemProvider
    class MachineProvider
    class ProcessorProvider
    class MemoryProvider
    class GraphicsProvider
    class StorageProvider
    class NetworkProvider
    class PowerProvider
    class InventoryBuilder {
        +ctx: InventoryContext
        +add_provider(provider) InventoryBuilder
        +add_sections(names) InventoryBuilder
        +build() InventoryNode
    }
    InventoryNode *-- InventoryNode : children
    InventoryNode ..> NodeVisitor : accept
    NodeVisitor <|-- Exporter
    Exporter <|-- JsonExporter
    Exporter <|-- TextExporter
    Exporter <|-- MarkdownExporter
    Exporter <|-- HtmlExporter
    Provider <|-- OperatingSystemProvider
    Provider <|-- MachineProvider
    Provider <|-- ProcessorProvider
    Provider <|-- MemoryProvider
    Provider <|-- GraphicsProvider
    Provider <|-- StorageProvider
    Provider <|-- NetworkProvider
    Provider <|-- PowerProvider
    Provider ..> InventoryContext : reads
    InventoryBuilder o-- Provider
    InventoryBuilder o-- InventoryContext
    InventoryBuilder ..> InventoryNode : builds
```

Four more providers are not drawn to keep the diagram readable: `PciProvider`, `UsbProvider`,
`SensorsProvider` and `KernelProvider`. They follow the same pattern.

## platform: detection

```mermaid
classDiagram
    class DistroRelease {
        <<dataclass>>
        +distro_id: str
        +name: str
        +version: str
        +id_like: tuple
        +source: str
        +family() str
    }
    class PlatformInfo {
        <<dataclass>>
        +distro_id: str
        +distro_name: str
        +distro_version: str
        +distro_family: str
        +package_manager: str
        +desktop: str
        +desktop_raw: str
        +session_type: str
        +init_system: str
        +kernel: str
        +to_dict() dict
    }
    class TraySupport {
        <<dataclass>>
        +available: bool
        +mechanism: str
        +advice: str
    }
    class osrelease {
        <<module>>
        +RELEASE_PARSERS: tuple
        +FAMILY_BY_ID: dict
        +parse_os_release(text) dict
        +read_distro_release(fs) DistroRelease
        +distro_family(id, id_like) str
    }
    class desktop {
        <<module>>
        +detect_desktop(env) tuple
        +detect_session_type(env) str
    }
    class detect {
        <<module>>
        +detect_package_manager(family, runner) str
        +detect_init_system(fs) str
        +detect_kernel(fs) str
        +detect_platform(fs, runner, env) PlatformInfo
    }
    class tray {
        <<module>>
        +tray_support(info) TraySupport
    }
    osrelease ..> DistroRelease : creates
    detect ..> osrelease
    detect ..> desktop
    detect ..> PlatformInfo : creates
    tray ..> PlatformInfo : reads
    tray ..> TraySupport : creates
```

## i18n

```mermaid
classDiagram
    class Translator {
        -_catalogs: dict
        -_listeners: list
        -_dir: Path
        +language: str
        +catalog(code) dict
        +set_language(code) str
        +on_change(callback)
        +tr(text, kwargs) str
    }
    class i18n_module {
        <<module>>
        +LANGUAGES: dict
        +resolve_language(env) str
        +translator() Translator
        +tr(text, kwargs) str
        +N_(text) str
        +set_language(code) str
    }
    class _SafeDict {
        +__missing__(key) str
    }
    i18n_module *-- Translator : singleton
    Translator ..> _SafeDict : format_map
```

## ui: application and tray

```mermaid
classDiagram
    class SysTrailApp {
        +config: AppConfig
        +bus: EventBus
        +history: History
        +engine: MonitorEngine
        +tracker: AlertTracker
        +alerts: AlertPipeline
        +state_writer: StateFileWriter
        +bridge: QtBridge
        +windows: WindowManager
        +tray: TrayController
        +log_follower: LogFollower
        +start()
        +shutdown()
        +apply_config(config)
        +save(config)
        +toggle_indicator(id, enabled)
        +toggle_pause()
        +test_alert(action, config) Thread
        +reload_config() bool
        +handle_command(command)
        +start_logs()
        +restart_logs()
    }
    class Services {
        +build_collectors() tuple
        +create_alerting(config, notifier) tuple
        +create_test_dispatcher(config, notifier) AlertDispatcher
        +tts_engines() list
        +create_log_follower(config, on_record, on_error)
    }
    class AlertPipeline {
        +on_samples(samples)
        +update_config(config)
        +close()
    }
    class AlertTracker {
        +update(event)
        +is_active(key) bool
        +keys() list
        +active() list
        +retain(keys)
        +clear()
    }
    class QtBridge {
        +samples: Signal
        +alert: Signal
        +log_record: Signal
        +status: Signal
        +config: Signal
        +close()
    }
    class WindowManager {
        +dashboard
        +settings
        +logs
        +inventory
        +open(name)
        +apply_config(config)
        +refresh(samples)
        +close_all()
    }
    class TrayController {
        +paused: bool
        +blink_on: bool
        +theme: Theme
        +on_theme_changed() bool
        +sync_icons()
        +model_for(indicator, now) IconModel
        +refresh(samples)
        +update_config(config)
        +set_paused(paused)
        +show_message(title, body, urgency)
        +close()
    }
    class TrayMenuBuilder {
        +build(config, paused) QMenu
    }
    class MenuActions {
        <<dataclass>>
    }
    class IconRenderer {
        +styles() list
        +render(model) QImage
        +render_pixmap(model) QPixmap
    }
    class IconModel {
        <<dataclass>>
    }
    class StateFileWriter {
        +enabled: bool
        +write(config, samples, alerts, language)
        +remove()
    }
    class SingleInstance {
        +acquire() bool
        +release()
    }
    class QtNotifier
    SysTrailApp *-- AlertPipeline
    SysTrailApp *-- QtBridge
    SysTrailApp *-- WindowManager
    SysTrailApp *-- TrayController
    SysTrailApp *-- StateFileWriter
    SysTrailApp *-- QtNotifier
    SysTrailApp --> Services
    AlertPipeline o-- AlertTracker
    TrayController *-- TrayMenuBuilder
    TrayMenuBuilder --> MenuActions
    TrayController *-- IconRenderer
    IconRenderer ..> IconModel : renders
    TrayController --> AlertTracker : reads
```

## ui: windows and panels

```mermaid
classDiagram
    class DashboardWindow {
        +model: DashboardModel
        +apply_config(config)
        +rebuild()
        +refresh(samples, force)
        +set_edit_mode(enabled)
        +add_panel(panel)
        +remove_panel(panel_id)
        +move_panel(panel_id, offset)
        +update_panel(panel)
        +render_image() QImage
    }
    class DashboardModel {
        +config: DashboardConfig
        +panels: list
        +add(panel) DashboardConfig
        +remove(panel_id) DashboardConfig
        +move(panel_id, offset) DashboardConfig
        +update(panel) DashboardConfig
        +set_range(seconds) DashboardConfig
        +set_columns(n) DashboardConfig
    }
    class PanelWidget {
        <<abstract>>
        +set_data(series, start, end, alert_keys)
        +set_theme(theme)
        +set_edit_mode(on)
        +paint(painter, rect)
        #paint_content(painter, rect)*
        +render_image(width, height) QImage
    }
    class TimeseriesPanel {
        +hover_time(x) float
    }
    class GaugePanel
    class StatPanel
    class BarGaugePanel
    class PanelEditorDialog {
        +panel() PanelConfig
    }
    class SettingsDialog {
        +tabs: QTabWidget
        +result_config() AppConfig
        +apply()
        +restore_defaults()
    }
    class SettingsPage {
        <<abstract>>
        +title: str
        +load(config)*
        +store(config)*
    }
    class GeneralPage
    class MetricsPage
    class TrayPage
    class AlertsPage {
        +test_requested: Signal
    }
    class LogsPage
    class LogWindow {
        +model: LogTableModel
        +proxy: LogFilterProxy
        +add_record(record)
        +add_problem(source, message)
    }
    class InventoryWindow {
        +loaded: Signal
        +failed: Signal
        +refresh()
        +set_root(root)
        +export_text(fmt) str
    }
    DashboardWindow *-- DashboardModel
    DashboardWindow *-- "1..*" PanelWidget
    DashboardWindow ..> PanelEditorDialog
    PanelWidget <|-- TimeseriesPanel
    PanelWidget <|-- GaugePanel
    PanelWidget <|-- StatPanel
    PanelWidget <|-- BarGaugePanel
    SettingsDialog *-- "5" SettingsPage
    SettingsPage <|-- GeneralPage
    SettingsPage <|-- MetricsPage
    SettingsPage <|-- TrayPage
    SettingsPage <|-- AlertsPage
    SettingsPage <|-- LogsPage
```

Panel classes are listed in the `PANEL_WIDGETS` dictionary. `create_panel(config, theme)` builds
the widget for `PanelConfig.type` (a time series for an unknown type). `DashboardModel` holds a private deep copy of the
`DashboardConfig`. Each edit validates the request (raising `DashboardEditError` for an unknown
panel or invalid metrics) and returns a new deep copy. The window passes it to its `on_change`
callback, which is `SysTrailApp.save_dashboard`.

## errors

```mermaid
classDiagram
    class Exception
    class SysTrailError
    class ConfigError
    class CollectorError {
        +collector: str
    }
    class CommandError
    class InventoryError
    class LogSourceError
    class AlertError
    class TTSError
    class PlatformError
    class QtUnavailableError
    class StateFileError
    class WizardAborted
    class ValueError
    class DashboardEditError
    Exception <|-- SysTrailError
    SysTrailError <|-- ConfigError
    SysTrailError <|-- CollectorError
    SysTrailError <|-- CommandError
    SysTrailError <|-- InventoryError
    SysTrailError <|-- LogSourceError
    SysTrailError <|-- AlertError
    AlertError <|-- TTSError
    SysTrailError <|-- PlatformError
    SysTrailError <|-- QtUnavailableError
    SysTrailError <|-- StateFileError
    SysTrailError <|-- WizardAborted
    Exception <|-- ValueError
    ValueError <|-- DashboardEditError
```

`QtUnavailableError` is defined in `ui/qt.py`, `StateFileError` in `ui/statefile.py`,
`WizardAborted` in `wizard.py` and `DashboardEditError` in `ui/dashmodel.py`. All others are in
`errors.py`.
