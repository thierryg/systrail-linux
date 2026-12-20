# 15. Installation and Packaging

SysTrail can be installed in three ways:

| Method | For | Result |
|---|---|---|
| `./install.sh` | End users | Per-user virtual environment, distribution packages, applet, voices, wizard, autostart, all recorded in a manifest for `./uninstall.sh` |
| `pip install .` | Python users, other distributions | The `systrail` package and command only (`[qt]`, `[piper]`, `[kokoro]`, `[dev]` extras) |
| CMake | Distribution packagers | FHS installation under `CMAKE_INSTALL_PREFIX`, `DESTDIR` aware |

## Distribution support

The installer reads `/etc/os-release` (`SYSTRAIL_OS_RELEASE` overrides it for tests) and
normalizes `ID`, then `ID_LIKE`, to one of six identifiers (`normalize_distro` in
`scripts/lib/common.sh`):

| Identifier | Matches | Family | Package manager |
|---|---|---|---|
| `debian` | Debian, Raspbian | debian | `apt` |
| `ubuntu` | Ubuntu, Kubuntu, Xubuntu, Lubuntu, Pop!_OS, elementary OS, Zorin OS, KDE neon | debian | `apt` |
| `linuxmint` | Linux Mint | debian | `apt` |
| `fedora` | Fedora | redhat | `dnf` |
| `rhel` | Red Hat Enterprise Linux, CentOS Stream, Rocky Linux, AlmaLinux, Oracle Linux | redhat | `dnf` (`yum` fallback) |
| `gentoo` | Gentoo | gentoo | `emerge` |

`--distro ID` forces the identifier. An unsupported distribution stops the installer with the
list of supported ones, and `pip install .` remains possible. The 13 `os-release` files in
`tests/fixtures/install/os-release/` cover each case, including rebuilds (AlmaLinux, Rocky,
Pop!_OS) and rejected distributions (Arch, openSUSE).

### Package map

Packages are data, not code: `PKG_MAP["<distro>:<component>"]` in `scripts/lib/packages.sh`.

| Component | Debian / Ubuntu / Mint | Fedora | RHEL | Gentoo |
|---|---|---|---|---|
| `python` | `python3` | `python3` | `python3` | `dev-lang/python` |
| `venv` | `python3-venv python3-pip` | `python3-pip` | `python3-pip` | (built in) |
| `qt` | `python3-pyqt5 python3-pyqt5.qtsvg`, or `python3-pyside6.*` (see below) | `python3-pyside6` | `python3-qt5` (EPEL) | `dev-python/pyqt5` |
| `notify` | `libnotify-bin` | `libnotify` | `libnotify` | `x11-libs/libnotify` |
| `sound` | `pulseaudio-utils alsa-utils` | `pipewire-utils alsa-utils` | `pipewire-utils alsa-utils` | `media-sound/alsa-utils` |
| `tts` | `espeak-ng` | `espeak-ng` | `espeak-ng` (EPEL) | `app-accessibility/espeak-ng` |
| `hwtools` | `pciutils usbutils iproute2` | `pciutils usbutils iproute` | `pciutils usbutils iproute` | `sys-apps/pciutils sys-apps/usbutils sys-apps/iproute2` |
| `desktop-gnome` | `gnome-shell-extension-appindicator` | same | same (EPEL) | `gnome-extra/gnome-shell-extension-appindicator` |
| `desktop-xfce` | `xfce4-genmon-plugin` | same | same (EPEL) | `xfce-extra/xfce4-genmon-plugin` |
| `desktop-kde`, `desktop-lxde` | none (native tray) | none | none | none |

* **Qt binding choice.** `use_pyside6 DISTRO VERSION` selects the split `python3-pyside6.*`
  packages on Debian 13+, Ubuntu 24.04+ and Linux Mint 22+, and PyQt5 on older releases.
  Fedora always uses PySide6. The application supports PySide6, PyQt6 and PyQt5 through
  `ui/qt.py`.
* **EPEL.** On RHEL, `python3-qt5`, `espeak-ng`, the AppIndicator extension and genmon are in
  EPEL. The installer offers to enable it: `epel-release`, plus CodeReady Builder on RHEL, CRB
  on rebuilds 9 or PowerTools on rebuilds 8. If EPEL is declined, those packages are dropped and PySide6 is
  installed from PyPI into the virtual environment.
* **Only missing packages are installed.** Each package is queried first (`dpkg-query`,
  `rpm -q --whatprovides`, the portage database). Only the packages this run actually added
  are written to the manifest, so the uninstaller never offers to remove a package that was
  there before.

## Installer

`install.sh` is a Bash 4 script built from libraries in `scripts/lib/`: `common.sh` (output,
prompts, detection, paths, manifest), `packages.sh` (package map), `sensors.sh` (RAPL and
drivetemp) and `voices.sh` (Piper and Kokoro downloads). The applet installers are functions of
`install.sh`. It runs with
`set -Eeuo pipefail` and an `ERR` trap that prints the failing command and points to the
manifest.

```console
$ ./install.sh                                   # interactive
$ ./install.sh --yes --no-voices                 # defaults, no download
$ ./install.sh --non-interactive --metrics cpu,memory,network --colors cpu=red
$ ./install.sh --dry-run --yes                   # print every action, change nothing
```

| Group | Options |
|---|---|
| General | `-h/--help`, `-y/--yes`, `-n/--dry-run`, `-v/--verbose`, `--version` |
| Target | `--prefix DIR` (default `~/.local`), `--system` (`/usr/local`, sudo for every file), `--distro ID`, `--desktop NAME` |
| Steps | `--no-packages`, `--rapl-access`/`--no-rapl-access`, `--drivetemp`/`--no-drivetemp`, `--no-applet`, `--no-voices`, `--piper`, `--kokoro`, `--autostart`/`--no-autostart`, `--systemd`, `--start`/`--no-start` |
| Wizard | `--non-interactive`, `--metrics LIST`, `--colors LIST`, `--language CODE` |
| Test environment | `SYSTRAIL_OS_RELEASE`, `SYSTRAIL_ROOT`, `SYSTRAIL_APPLETS_DIR`, `SYSTRAIL_INSTALLED_PACKAGES` |

The installer refuses to run as root without `--system`: it installs for the user and uses
`sudo` only for the commands that need it (`as_root`).

### Steps

The order is shown in the [installer sequence](04-sequence-diagrams.md#installer) and the
[installer state machine](05-state-machines.md#installer-steps).

1. **Detection** (`detect_platform`): distribution, version, package manager, desktop (from
   `XDG_CURRENT_DESKTOP` and the session variables, as in
   [chapter 12](12-desktop-integration.md#desktop-and-session-detection)) and session type.
   A summary is printed and confirmed.
2. **Packages** (`step_packages`): missing packages from the package map, after confirmation.
3. **Sensors** (`step_sensors`):
   * *RAPL access.* Asked with default **no**, after a security note about CVE-2020-8694
     (power side channel). If accepted, the installer creates the `systrail` group, adds the
     user to it, and writes `/etc/udev/rules.d/70-systrail-rapl.rules`, which gives the group
     read access to the powercap `energy_uj` files. It then reloads udev rules.
   * *drivetemp.* Asked with default no. If accepted, the installer loads the module and
     writes `/etc/modules-load.d/systrail-drivetemp.conf`.
4. **Application** (`step_application`): checks Python ≥ 3.9, creates
   `~/.local/share/systrail/venv` with `--system-site-packages`, so the distribution's Qt
   binding is visible, and runs `pip install` on the source tree. If the isolated build fails
   (offline), it retries with `--no-build-isolation`. It checks that a Qt binding imports and
   offers `PySide6-Essentials` from PyPI if none does. It links `~/.local/bin/systrail` and
   installs the `.desktop` entry, the SVG icon and the man page.
5. **Applet** (`step_applet`): the panel applet of the detected desktop (see
   [chapter 12](12-desktop-integration.md#panel-applets)). GNOME: the ES module extension for
   Shell 45 and later (declared up to 49, a warning for newer versions), the legacy one for 40
   to 44. KDE: the plasmoid on Plasma 6 only; on Plasma 5 the step is skipped with a message.
6. **Voices** (`step_voices`): optional Piper (default yes, about 65 MB) and Kokoro (default no,
   about 330 MB). Downloads come only from the upstream locations (Hugging Face
   `rhasspy/piper-voices`, `kokoro-onnx` releases). The SHA-256 from the `x-linked-etag`
   header is checked when present, and every failure is non-fatal: eSpeak NG remains.
7. **Wizard** (`step_wizard`): `python -m systrail.wizard`, run as the user even in system
   mode. Non-interactive when `--non-interactive` is given or standard input is not a
   terminal.
8. **Autostart** (`step_autostart`): "Start SysTrail automatically when you log in?" (default
   yes). It writes an XDG autostart entry, or a systemd user unit with `--systemd` (see
   [Autostart](#autostart)).
9. **Start** (`step_start`): "Start SysTrail now?" (default yes). Only in a graphical session.
   It runs `setsid -f systrail run`, with output appended to `~/.local/state/systrail/systrail.log`.

Final notes (PATH, re-login for group membership or a GNOME extension, how to add a panel
applet) are collected in `NOTES` and printed at the end.

### Manifest

Every change is recorded, in order, in `~/.local/share/systrail/install-manifest` (system mode:
`install-manifest-system` in the user's data directory). Each line is `kind:argument`, and a
line is never recorded twice, so a re-installation appends to the same manifest.

```text
# SysTrail install manifest v1
# created: 2026-12-20T09:14:03Z
# mode: user prefix=/home/alice/.local
pkg:apt:gnome-shell-extension-appindicator
group:systrail
usergroup:alice:systrail
udev:/etc/udev/rules.d/70-systrail-rapl.rules
venv:/home/alice/.local/share/systrail/venv
file:/home/alice/.local/bin/systrail
file:/home/alice/.local/share/applications/systrail.desktop
gnome-ext:systrail@systrail.local
dir:/home/alice/.local/share/gnome-shell/extensions/systrail@systrail.local
gnome-ext-enable:appindicatorsupport@rgcjonas.gmail.com
config:/home/alice/.config/systrail
autostart:/home/alice/.config/autostart/systrail.desktop
dir:/home/alice/.local/state/systrail
```

| Kind | Recorded when | Reverted by `uninstall.sh` |
|---|---|---|
| `pkg:<manager>:<name>` | A package was missing and has been installed | Offered for removal, default **no** |
| `group`, `usergroup` | The `systrail` group was created, the user added | `gpasswd -d`; `groupdel` after confirmation (default yes) |
| `udev`, `modules-load` | RAPL rule, drivetemp configuration | File deleted, udev reloaded |
| `venv`, `file`, `dir` | Virtual environment, links, desktop entry, icon, man page, applet files | Deleted |
| `gnome-ext`, `plasmoid` | SysTrail applet installed | `gnome-extensions disable`, `kpackagetool6/5 --remove` |
| `gnome-ext-enable` | The installer enabled an existing AppIndicator extension | Disabled again |
| `config` | The wizard wrote the configuration | Deleted only with `--purge` or after confirmation |
| `autostart`, `systemd-unit` | Login start configured | Unit disabled and stopped; file deleted |

## Autostart

| | XDG autostart (default) | systemd user unit (`--systemd`) |
|---|---|---|
| File | `~/.config/autostart/systrail.desktop` (from `packaging/systrail-autostart.desktop.in`) | `~/.config/systemd/user/systrail.service` (from `packaging/systrail.service.in`) |
| Started by | The session manager (all desktops) | `graphical-session.target` |
| Delay | `X-GNOME-Autostart-Delay=5`, `X-KDE-autostart-after=panel` | `After=graphical-session.target` |
| Crash | Not restarted | `Restart=on-failure`, `RestartSec=5` |
| Disable | Delete the file, or untick it in the desktop's startup settings | `systemctl --user disable systrail` |

Both run `@BINDIR@/systrail run`. The template is filled in by `render_string`, or by CMake's
`configure_file`. SysTrail also waits up to 30 s for the tray, because at login the panel may
start after it.

## Setup wizard

`systrail wizard` (`systrail/wizard.py`) is a terminal dialog that edits the configuration.
The installer runs it, and it can be run again at any time. It has five steps:

1. **Language**: the 11 languages with their native names.
2. **Tray indicators**: grouped choices (`cpu`, `gpu`, `memory`, `disk`, `network`,
   `temperature`, `power`) or any of the 46 single metrics, as a comma-separated list.
3. **Colors**: one color for all the chosen indicators, or `metric=color` pairs. CSS names
   (`orange`) and `#rrggbb` are accepted.
4. **Alert outputs**: notification, soft beep, voice (and voice engine). The answers set the
   global switches and, always, the notify/beep/voice actions of every metric whose threshold
   is enabled, so accepting the defaults takes effect (a "yes" to the beep makes every enabled
   threshold beep). `--alerts` applies the same rule. Per-metric fine tuning is done afterwards
   in the settings dialog.
5. **Summary** and confirmation. Nothing is written before the confirmation.

![Setup wizard terminal capture](assets/screenshots/wizard.png)

The capture is the real output of a scripted run (`tools/screenshots.py`), drawn as a terminal
window.

Non-interactive form, used by the installer and for scripted deployments:

```console
$ systrail wizard --non-interactive --language fr \
      --metrics cpu,memory,network,temperature --colors cpu=#ff0000,network.tx=magenta \
      --alerts notify,beep --voice-engine piper
```

Exit codes: `0` saved, `1` cancelled (nothing saved), `2` invalid option or configuration
error, `130` interrupted (Ctrl+C).

## Uninstaller

`uninstall.sh` reverts what the manifest lists, step by step:

1. **Load the manifest.** The header gives the mode and prefix used at install time. Without a
   manifest, the default locations are cleaned.
2. **Stop SysTrail**: disable the systemd unit, then `pkill -f "^<venv>/bin/python"`. Only the
   SysTrail interpreter of this installation matches.
3. **Desktop integration**: GNOME extensions (SysTrail, and the AppIndicator extension only if
   the installer enabled it), plasmoid, genmon script.
4. **Files**: autostart entry, unit, links, desktop entry, icon, man page, virtual environment.
5. **Sensor access**: udev rule, modules-load file, group membership, group.
6. **Configuration**: kept by default; deleted with `--purge` or after confirmation.
7. **Packages**: those recorded as `pkg:` are listed with a warning that other software may now
   depend on them, and removed only after confirmation (default no, `--remove-packages` to
   force).

Every deletion goes through `safe_path`. It refuses relative paths, `/`, `$HOME`, paths with
`..` and any path that does not contain `systrail`. A corrupted manifest therefore cannot
delete unrelated files. The uninstaller supports the same `--dry-run`, `--yes`, `--system` and
`--prefix` options as the installer, plus `--manifest FILE`, `--purge`/`--keep-config` and
`--remove-packages`/`--keep-packages`.

## Build systems

### Makefile (developers)

| Target | Action |
|---|---|
| `make venv` | `.venv` with `--system-site-packages` and the `[dev]` extra |
| `make test` | `pytest` with `QT_QPA_PLATFORM=offscreen` (`PYTEST_ARGS=` to pass options) |
| `make coverage` | Tests with `pytest-cov`, HTML report in `htmlcov/` |
| `make lint` | `compileall`, `pyflakes` (if present), `bash -n` and `shellcheck` (if present) on the scripts |
| `make check` | `lint` + `test` |
| `make run`, `make dashboard` | Start the tray or the dashboard from the source tree |
| `make docs` | `tools/md2pdf.py $(DOCS_ARGS)` → `docs/SysTrail-Architecture.pdf` |
| `make install`, `make dry-run`, `make uninstall` | Run the scripts (`ARGS=` to pass options) |
| `make dist` | sdist and wheel in `dist/` |
| `make clean`, `make distclean` | Remove build artifacts (and `.venv`) |

### CMake (packagers)

```console
$ cmake -S . -B build -DCMAKE_INSTALL_PREFIX=/usr
$ cmake --build build                       # byte-compiles the package (target "compile")
$ ctest --test-dir build                    # pytest, bash -n, shellcheck
$ DESTDIR=$PWD/pkgroot cmake --install build
$ cmake --build build --target docs         # architecture PDF
```

| Option | Default | Effect |
|---|---|---|
| `SYSTRAIL_USE_PIP` | `OFF` | `OFF`: copy the package to `<libdir>/systrail` and generate a launcher script. `ON`: `pip install --no-deps --root $DESTDIR --prefix <prefix>` |
| `SYSTRAIL_INSTALL_APPLETS` | `ON` | Install the GNOME extension (both variants), the plasmoid and the genmon script (`cmake/SysTrailHelpers.cmake`) |
| `SYSTRAIL_BUILD_TESTS` | `ON` | Register `pytest`, `shell-syntax` and, if found, `shellcheck` with CTest |

Installed files: the package (or the pip installation), the `systrail` launcher,
`share/applications/systrail.desktop`, `share/icons/hicolor/scalable/apps/systrail.svg`,
`share/man/man1/systrail.1`, `lib/systemd/user/systrail.service` (installed, not enabled),
`LICENSE` and `README.md`. Distribution-wide changes (udev rule, group) are left to the package
scripts or to the administrator. CMake never runs `sudo`.

### Packaging files

| File | Use |
|---|---|
| `pyproject.toml` | setuptools metadata, `systrail` console script, extras, package data (locales, applets) |
| `packaging/systrail.desktop.in` | Application menu entry |
| `packaging/systrail-autostart.desktop.in` | XDG autostart entry (`X-SysTrail-Installer=1` marks it) |
| `packaging/systrail.service.in` | systemd user unit |
| `packaging/systrail.svg` | Application icon |
| `packaging/systrail.1` | Man page |
