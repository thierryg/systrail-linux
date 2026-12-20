# 16. Testing

SysTrail has **1327 unit tests** in 62 files. They run in under two minutes on a laptop, with
no root access, no real hardware dependency, no network and no display.

```console
$ make test                                      # creates .venv on first use
$ make coverage                                  # HTML report in htmlcov/
$ QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q tests/test_alerting_engine.py
$ ctest --test-dir build                         # through CMake: pytest + bash -n + shellcheck
```

Last full run (this document's build machine, Python 3.10, PyQt5, `QT_QPA_PLATFORM=offscreen`):

```text
1464 passed in 144.47s (0:02:24)
```

## Strategy

| Principle | How |
|---|---|
| **Real data, fake root** | Collectors and inventory providers read `/proc`, `/sys`, `/etc` and `/run` through `SysFS(root)`. Tests point `root` at a recorded tree in `tests/fixtures/`, so the production code paths parse real kernel files |
| **Commands are injected** | Everything that runs a program (`nvidia-smi`, `lspci`, `journalctl`, `notify-send`, `pw-play`, `espeak-ng`, …) receives a `CommandRunner`. Tests use `FakeRunner({("lspci", "-mm"): "...", "nvidia-smi": CommandError(...)})` |
| **Time is a parameter** | `collect(now)`, `AlertEngine.evaluate(samples, now)` and the energy integration take the time as an argument, so durations and rates are tested without waiting |
| **Pure functions first** | `tray_support`, `detect_desktop`, `resolve_language`, `build_state`, `render_icon`, message formatting, log parsing and `AppConfig.from_dict` are pure and tested exhaustively |
| **Qt off screen** | Widgets are created with the `offscreen` platform plugin. Rendering tests inspect the pixel colors of `QImage` results (`has_color_near`) instead of comparing screenshots |
| **Scripts in dry-run** | The installer runs with `--dry-run` in a fake `$HOME`, with stub commands first in `PATH` (sudo, apt-get, dnf, emerge, pip, curl, systemctl, udevadm, gnome-extensions, kpackagetool, …). Tests check the planned actions and that nothing was executed |
| **Optional dependencies** | Tests needing Qt call `require_qt()` (skip when no binding imports); `bash` and real journal tests are skipped when not available |

## Test inventory

| Package | Files | Tests | Main subjects |
|---|:-:|:-:|---|
| `core` | 2 | 111 | `EventBus` isolation, `History` ring buffer, `MonitorEngine` polling, error containment, interval clamping |
| `collectors` | 13 | 180 | Every collector on three machines, counter wrap-around, rate computation, RAPL permission handling, GPU strategies, registry |
| `config` | 1 | 51 | Validation of every field, corrupt file recovery, atomic save, listeners |
| `alerting` | 7 | 152 | Rule state machine, hysteresis, cooldown, messages, routing, dispatcher queue, notifiers, beep synthesis, TTS engines and fallback |
| `logs` | 6 | 121 | Journal JSON, RFC 3164/5424 and `/dev/kmsg` parsing, source selection, follower threads, buffer |
| `inventory` | 8 | 117 | Every provider on three machines, tree nodes, builder, exporters (text, Markdown, HTML, JSON) |
| `platform` | 4 | 124 | `os-release` parsing (50 cases), desktop and session detection, tray support, package manager |
| `i18n` | 2 | 44 | Language resolution, fallback, placeholders, completeness of the 10 catalogs |
| `ui` | 19 | 226 | Icon rendering, tray, dashboard model and window, widgets, settings, log and inventory windows, state file, single instance and its Qt-free client, configuration file watcher, theme detection, Qt bridge, application wiring |
| `wizard` | 1 | 102 | Interactive and non-interactive flows, indicator, color and alert parsing, exit codes |
| `cli` | 1 | 65 | Every command with fakes (metrics, logs and `--follow`, doctor probes, tray start and `--window`, inventory export), `config get/set` paths and values, `reload-config` notification, table formatting |
| Scripts | 1 | 171 | `install.sh`, `uninstall.sh` and `scripts/lib/*.sh` |
| **Total** | **65** | **1464** | |

### Tests per file

| File | Tests | File | Tests |
|---|:-:|---|:-:|
| `test_alerting_audio.py` | 21 | `test_inventory_power.py` | 16 |
| `test_alerting_beep.py` | 7 | `test_inventory_system.py` | 13 |
| `test_alerting_dispatcher.py` | 24 | `test_logs_buffer.py` | 13 |
| `test_alerting_engine.py` | 27 | `test_logs_factory.py` | 13 |
| `test_alerting_messages.py` | 8 | `test_logs_follower.py` | 10 |
| `test_alerting_notify.py` | 24 | `test_logs_model.py` | 11 |
| `test_alerting_tts.py` | 41 | `test_logs_parsing.py` | 37 |
| `test_cli.py` | 65 | `test_logs_sources.py` | 37 |
| `test_collectors_cpu.py` | 20 | `test_platform_desktop.py` | 32 |
| `test_collectors_disk.py` | 11 | `test_platform_detect.py` | 25 |
| `test_collectors_energy.py` | 16 | `test_platform_osrelease.py` | 50 |
| `test_collectors_filesystem.py` | 12 | `test_platform_tray.py` | 17 |
| `test_collectors_gpu.py` | 17 | `test_ui_alertstate.py` | 5 |
| `test_collectors_load.py` | 6 | `test_ui_app.py` | 24 |
| `test_collectors_memory.py` | 9 | `test_ui_applets.py` | 9 |
| `test_collectors_network.py` | 11 | `test_ui_bridge.py` | 3 |
| `test_collectors_power.py` | 10 | `test_ui_configwatch.py` | 6 |
| `test_collectors_pressure.py` | 7 | `test_ui_dashboard.py` | 11 |
| `test_collectors_registry.py` | 34 | `test_ui_dashmodel.py` | 10 |
| `test_collectors_system.py` | 11 | `test_ui_inventory_view.py` | 10 |
| `test_collectors_thermal.py` | 16 | `test_ui_ipc.py` | 8 |
| `test_config.py` | 51 | `test_ui_log_view.py` | 10 |
| `test_core_engine.py` | 25 | `test_ui_render.py` | 17 |
| `test_core_foundation.py` | 86 | `test_ui_series.py` | 13 |
| `test_i18n.py` | 22 | `test_ui_services.py` | 9 |
| `test_i18n_catalogs.py` | 22 | `test_ui_settings.py` | 16 |
| `test_install_scripts.py` | 171 | `test_ui_single.py` | 6 |
| `test_inventory_base.py` | 12 | `test_ui_statefile.py` | 9 |
| `test_inventory_builder.py` | 9 | `test_ui_theme.py` | 9 |
| `test_inventory_devices.py` | 19 | `test_ui_tray.py` | 18 |
| `test_inventory_exporters.py` | 16 | `test_ui_widgets.py` | 33 |
| `test_inventory_hardware.py` | 17 | `test_wizard.py` | 102 |
| `test_inventory_node.py` | 15 | | |


## Fixtures

`tests/fixtures/` holds 790 files recorded on real systems and reduced to what the code reads:

| Directory | Content |
|---|---|
| `collectors/workstation/` | Dell mobile workstation: Intel CPU (`coretemp`, RAPL), Intel and NVIDIA GPUs, NVMe drive, `dell_smm` fans, AC adapter, PSI |
| `collectors/laptop_amd/` | AMD laptop: `amdgpu`, `k10temp`, `drivetemp` (SATA) and NVMe, two batteries, a HID++ peripheral battery and the AC adapter |
| `collectors/vm_old/` | Virtual machine with an old kernel: no PSI, no hwmon, no powercap, no GPU, no battery |
| `inventory/dell-precision/` | Workstation: DMI, CPU, memory, PCI and USB devices, network, storage, `os-release` |
| `inventory/amd-laptop/` | Laptop with battery |
| `inventory/qemu-vm/` | QEMU guest (virtual devices, `hypervisor` flag) |
| `install/os-release/` | 13 `os-release` files: Debian 12 and 13, Ubuntu 22.04 and 24.04, Pop!_OS, Linux Mint 21, Fedora 40, RHEL 9, Rocky 9, AlmaLinux 8, Gentoo, Arch and openSUSE (rejected) |
| `install/manifest-full` | A manifest with every entry kind, for the uninstaller |
| `install/applets/` | Minimal applet sources |
| `platform/os-release/`, `platform/environments.json` | `os-release` variants (including CentOS Stream, openSUSE Leap and edge cases); 22 desktop session environments |
| `logs/journal_*.jsonl` | `journalctl -o json` output of kernel and syslog entries |

Shared helpers (there is no `conftest.py`; tests import them explicitly):

* `tests/collectors_helpers.py`: `fixture_fs(scenario)`, `copy_fixture()` (writable copy in
  `tmp_path` to simulate counter changes), `write()`, `remove()`, `by_key()`, `FakeStatvfs`.
* `tests/inventory_helpers.py`: `machine_fs()`, `make_ctx()`, `build(provider, root)`,
  `write_tree()`, `values(node, title)`, `fake_uname()`, `fake_statvfs()`.
* `tests/ui_helpers.py`: `require_qt()`, `qapp()`, `process_events()`, `make_history()`,
  `FakeTrayIcon`, `FakeSignal`, `FakeNode`, `FakeRecord`, `FakeAlert`, `pixel_colors()`,
  `has_color_near()`.

`FakeRunner` lives in `systrail/collectors/base.py` because it is part of the public test
support of the collector API.

## Coverage

Measured with `pytest-cov` (statement coverage):

| Package | Coverage | Package | Coverage |
|---|:-:|---|:-:|
| `core` | 99.5 % | `alerting` | 96.2 % |
| `collectors` | 99.1 % | `platform` | 95.7 % |
| `i18n` | 98.9 % | `wizard` | 95.7 % |
| `inventory` | 97.9 % | `logs` | 93.8 % |
| `config` | 97.2 % | `ui` | 91.1 % |
| `cli` | 96.6 % | **Total** | **95.0 %** (10226 statements) |

The weak spots are intentional or known:

* `cli.py` (97 %): `test_cli.py` replaces the slow or interactive parts with fakes:
  `_build_engine` for `metrics`, the log source factory and `LogFollower` for `logs` (including
  `--follow`, stopped by a simulated Ctrl+C), every `doctor` probe (success and each failure),
  `run_tray` for `run`, `dashboard`, `settings` and the `--window` options, and the
  `QtUnavailableError` path. A fixture stubs `ipc.send_command`, so the tests never talk to a
  tray running on the test machine.
* `ui/app.py` (68 %) and `ui/services.py` (71 %): the composition root and the real D-Bus and
  audio services. `test_ui_app.py` replaces the dispatcher and the engine with fakes; the
  **Test alert** path is covered with a fake test dispatcher (dedicated dispatcher, worker
  thread, closed after the action), and the configuration reload with a real file watcher.
* `__main__.py`: two lines that call `cli.main()`.

## Writing a test

* Put hardware in a fixture tree, not in mocks. Copy the files you need from a real machine
  (`/sys/class/hwmon/hwmon3/temp1_input`, …) under the scenario, keeping the paths.
* Inject time and commands instead of sleeping. The few thread tests wait with short
  polling loops or `threading.Event` timeouts.
* For a new collector, `test_collectors_registry.py` already checks that every catalog metric
  is produced by exactly one registered collector (46 keys), and runs every collector on each
  scenario. Add the files it reads to the fixtures first.
* Run `python3 tools/extract_strings.py --sync` after adding a translatable string:
  `test_i18n_catalogs.py` fails until every catalog has a translation.
