#!/usr/bin/env bash
# -----------------------------------------------------------------------------------------------
# SysTrail installer.
#
# Detects the distribution, the desktop environment and the display server, installs the
# required distribution packages (with confirmation), optionally grants access to the energy and
# drive temperature sensors, installs SysTrail in a Python virtual environment in user space,
# installs the desktop applet, optional neural TTS voices, runs the setup wizard, configures
# autostart and finally starts the tray.
#
# Every action is recorded in an install manifest so that uninstall.sh reverts exactly what was
# done (and nothing else: packages that were already installed are never recorded).
#
# Run `./install.sh --help` for the options. `--dry-run` prints every action without executing
# anything (no sudo, no pip, no network, no file written).
#
# SPDX-License-Identifier: MIT
# -----------------------------------------------------------------------------------------------

set -Eeuo pipefail

if [[ -z "${BASH_VERSINFO[0]:-}" || "${BASH_VERSINFO[0]}" -lt 4 ]]; then
    echo "ERROR: bash >= 4 is required" >&2
    exit 1
fi

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
readonly SCRIPT_DIR
readonly SOURCE_DIR="${SCRIPT_DIR}"
readonly SYSTRAIL_VERSION="1.0.0"

# shellcheck source=scripts/lib/common.sh
source "${SCRIPT_DIR}/scripts/lib/common.sh"
# shellcheck source=scripts/lib/packages.sh
source "${SCRIPT_DIR}/scripts/lib/packages.sh"
# shellcheck source=scripts/lib/voices.sh
source "${SCRIPT_DIR}/scripts/lib/voices.sh"
# shellcheck source=scripts/lib/sensors.sh
source "${SCRIPT_DIR}/scripts/lib/sensors.sh"

# --- options (defaults) --------------------------------------------------------------------------
DRY_RUN=0
ASSUME_YES=0
VERBOSE=0
SYSTEM_MODE=0
PREFIX=""
DISTRO_OVERRIDE=""
DESKTOP_OVERRIDE=""
NON_INTERACTIVE=0
WIZ_METRICS=""
WIZ_COLORS=""
WIZ_LANGUAGE=""
DO_PACKAGES=1
DO_APPLET=1
DO_VOICES=1
WANT_PIPER="ask"
WANT_KOKORO="ask"
WANT_RAPL="ask"
WANT_DRIVETEMP="ask"
AUTOSTART="ask"
USE_SYSTEMD=0
START_NOW="ask"

# Results of the voice step, passed to the wizard.
PIPER_MODEL_PATH=""
KOKORO_MODEL_PATH=""
KOKORO_VOICES_PATH=""
QT_PIP_FALLBACK=0
TMP_DIR=""
NOTES=()

readonly GNOME_UUID="systrail@systrail.local"
readonly PLASMOID_ID="org.systrail.monitor"
readonly APPINDICATOR_UUIDS=("appindicatorsupport@rgcjonas.gmail.com" "ubuntu-appindicators@ubuntu.com")

usage() {
    cat <<EOF
SysTrail ${SYSTRAIL_VERSION} installer

Usage: ./install.sh [OPTIONS]

General:
  -h, --help              Show this help and exit
  -y, --yes               Answer every question with its default (unattended install)
  -n, --dry-run           Print every action without executing anything
  -v, --verbose           Print debug messages
      --version           Print the version and exit

Installation target:
      --prefix DIR        Installation prefix (default: ~/.local, or /usr/local with --system)
      --system            System-wide install under /usr/local (uses sudo for every file)
      --distro ID         Force the distribution: ${SUPPORTED_DISTROS[*]}
      --desktop NAME      Force the desktop: gnome, kde, xfce, lxde, other

Steps:
      --no-packages       Do not install distribution packages
      --rapl-access       Let your user read the RAPL energy counters (CPU package power);
                          adds a udev rule and the '${SYSTRAIL_GROUP}' group (default: no)
      --no-rapl-access    Do not ask about RAPL access
      --drivetemp         Load the drivetemp module (SATA drive temperatures) now and at boot
      --no-drivetemp      Do not ask about the drivetemp module (default answer: no)
      --no-applet         Do not install the desktop applet / panel extension
      --no-voices         Skip the optional Piper/Kokoro voices (no network access)
      --piper             Install Piper and a voice without asking
      --kokoro            Install Kokoro (~${KOKORO_APPROX_SIZE}) without asking
      --autostart         Start SysTrail at login (XDG autostart entry)
      --no-autostart      Do not start SysTrail at login
      --systemd           Use a systemd user unit instead of the XDG autostart entry
      --start             Start SysTrail at the end of the installation
      --no-start          Do not start SysTrail at the end

Setup wizard:
      --non-interactive   Do not ask anything; implies --yes and a non-interactive wizard
      --metrics LIST      Tray indicators, e.g. cpu,gpu,memory,disk,network,temperature,power
      --colors LIST       Colors, e.g. cpu=#ff0000,memory=orange,network.tx=magenta
      --language CODE     auto, en, fr, de, nl, es, pt, id, zh-Hant, ja, ru, ko

Environment (testing):
  SYSTRAIL_OS_RELEASE     Path of an os-release file to use instead of /etc/os-release
  SYSTRAIL_ROOT           Root directory prepended to /etc/os-release and /sys
  SYSTRAIL_APPLETS_DIR    Directory holding the applets (default: systrail/applets)
  SYSTRAIL_INSTALLED_PACKAGES  Space-separated list replacing the package database query

Examples:
  ./install.sh                                   # interactive installation
  ./install.sh --yes --no-voices                 # defaults, no download
  ./install.sh --non-interactive --metrics cpu,memory,network --colors cpu=red
  ./install.sh --dry-run --yes                   # show what would be done
EOF
}

# --- error handling ------------------------------------------------------------------------------

on_error() {
    local status=$? line="$1" command="$2"
    trap - ERR
    error "installation failed at line ${line} (exit status ${status}): ${command}"
    note "Re-run with --verbose for details."
    if [[ -n "${MANIFEST:-}" && -s "${MANIFEST}" ]]; then
        note "Changes made so far are listed in ${MANIFEST}; ./uninstall.sh reverts them."
    fi
    exit "${status}"
}

on_interrupt() {
    trap - INT TERM
    echo >&2
    error "installation interrupted"
    if [[ -n "${MANIFEST:-}" && -s "${MANIFEST}" ]]; then
        note "Changes made so far are listed in ${MANIFEST}; ./uninstall.sh reverts them."
    fi
    exit 130
}

cleanup() {
    if [[ -n "${TMP_DIR}" && -d "${TMP_DIR}" ]]; then
        rm -rf -- "${TMP_DIR}"
    fi
}

trap 'on_error "${LINENO}" "${BASH_COMMAND}"' ERR
trap on_interrupt INT TERM
trap cleanup EXIT

# --- argument parsing ------------------------------------------------------------------------------

# need_value OPTION VALUE - fail when an option that requires a value has none.
need_value() {
    if [[ -z "$2" || "$2" == --* ]]; then
        die "option $1 requires a value (see --help)" 2
    fi
}

parse_args() {
    local opt value
    while (($#)); do
        opt="$1"
        if [[ "${opt}" == --*=* ]]; then
            value="${opt#*=}"
            opt="${opt%%=*}"
            set -- "${opt}" "${value}" "${@:2}"
        fi
        case "${opt}" in
            -h|--help) usage; exit 0 ;;
            --version) echo "SysTrail installer ${SYSTRAIL_VERSION}"; exit 0 ;;
            -y|--yes) ASSUME_YES=1 ;;
            -n|--dry-run) DRY_RUN=1 ;;
            -v|--verbose) VERBOSE=1 ;;
            --system) SYSTEM_MODE=1 ;;
            --prefix) need_value "$1" "${2:-}"; PREFIX="$2"; shift ;;
            --distro) need_value "$1" "${2:-}"; DISTRO_OVERRIDE="$2"; shift ;;
            --desktop) need_value "$1" "${2:-}"; DESKTOP_OVERRIDE="$2"; shift ;;
            --no-packages) DO_PACKAGES=0 ;;
            --rapl-access) WANT_RAPL="yes" ;;
            --no-rapl-access) WANT_RAPL="no" ;;
            --drivetemp) WANT_DRIVETEMP="yes" ;;
            --no-drivetemp) WANT_DRIVETEMP="no" ;;
            --no-applet) DO_APPLET=0 ;;
            --no-voices) DO_VOICES=0 ;;
            --piper) WANT_PIPER="yes" ;;
            --kokoro) WANT_KOKORO="yes" ;;
            --autostart) AUTOSTART="yes" ;;
            --no-autostart) AUTOSTART="no" ;;
            --systemd) USE_SYSTEMD=1 ;;
            --start) START_NOW="yes" ;;
            --no-start) START_NOW="no" ;;
            --non-interactive) NON_INTERACTIVE=1; ASSUME_YES=1 ;;
            --metrics) need_value "$1" "${2:-}"; WIZ_METRICS="$2"; shift ;;
            --colors) need_value "$1" "${2:-}"; WIZ_COLORS="$2"; shift ;;
            --language) need_value "$1" "${2:-}"; WIZ_LANGUAGE="$2"; shift ;;
            *) die "unknown option: $1 (see --help)" 2 ;;
        esac
        shift
    done
}

# --- platform detection ----------------------------------------------------------------------------

detect_platform() {
    local file
    file="$(os_release_file)"
    OS_ID="$(os_release_get "${file}" ID)"
    OS_ID_LIKE="$(os_release_get "${file}" ID_LIKE)"
    OS_NAME="$(os_release_get "${file}" PRETTY_NAME)"
    OS_VERSION="$(os_release_get "${file}" VERSION_ID)"
    [[ -n "${OS_NAME}" ]] || OS_NAME="${OS_ID:-unknown}"

    if [[ -n "${DISTRO_OVERRIDE}" ]]; then
        DISTRO="$(normalize_distro "${DISTRO_OVERRIDE}" "")"
        [[ -n "${DISTRO}" ]] || die "unsupported --distro '${DISTRO_OVERRIDE}'; choose one of: ${SUPPORTED_DISTROS[*]}" 2
    else
        DISTRO="$(normalize_distro "${OS_ID}" "${OS_ID_LIKE}")"
    fi
    if [[ -z "${DISTRO}" ]]; then
        error "unsupported distribution: '${OS_NAME}' (ID=${OS_ID:-?}, ID_LIKE=${OS_ID_LIKE:-none})"
        note "Supported: Debian, Ubuntu, Linux Mint, Fedora, RHEL/Rocky/AlmaLinux/CentOS, Gentoo."
        note "If your distribution is compatible with one of them, retry with --distro ID"
        note "(${SUPPORTED_DISTROS[*]}) or install manually with 'pip install .' (see README.md)."
        exit 3
    fi
    FAMILY="$(distro_family "${DISTRO}")"
    PKG_MANAGER="$(package_manager "${DISTRO}")"

    DESKTOP_RAW="${XDG_CURRENT_DESKTOP:-${XDG_SESSION_DESKTOP:-${DESKTOP_SESSION:-}}}"
    if [[ -n "${DESKTOP_OVERRIDE}" ]]; then
        DESKTOP="$(detect_desktop "${DESKTOP_OVERRIDE}")"
    else
        DESKTOP="$(detect_desktop "${DESKTOP_RAW}")"
    fi
    SESSION="$(detect_session)"
}

setup_paths() {
    compute_paths
    APPLETS_DIR="${SYSTRAIL_APPLETS_DIR:-${SOURCE_DIR}/systrail/applets}"
}

print_summary() {
    section "Platform"
    printf '  %-14s %s\n' "Distribution:" "${OS_NAME} (${DISTRO}, ${FAMILY} family, ${PKG_MANAGER})"
    printf '  %-14s %s\n' "Version:" "${OS_VERSION:-unknown}"
    printf '  %-14s %s\n' "Desktop:" "${DESKTOP} (XDG_CURRENT_DESKTOP=${DESKTOP_RAW:-unset})"
    printf '  %-14s %s\n' "Display:" "${SESSION}"
    printf '  %-14s %s\n' "Mode:" "$([[ "${SYSTEM_MODE}" == 1 ]] && echo system || echo user) (prefix ${PREFIX})"
    printf '  %-14s %s\n' "Source:" "${SOURCE_DIR}"
    if [[ "${DRY_RUN}" == 1 ]]; then
        printf '  %-14s %s\n' "Dry run:" "yes - nothing will be changed"
    fi
}

# --- helpers ---------------------------------------------------------------------------------------

# fs_run CMD... - run a file-system command, as root in system mode.
fs_run() {
    if [[ "${SYSTEM_MODE}" == 1 ]]; then as_root "$@"; else run "$@"; fi
}

# install_content CONTENT DEST MODE [root] - install generated content with permissions; the
# optional 4th argument "root" forces root privileges (files under /etc).
install_content() {
    local content="$1" dest="$2" mode="${3:-0644}" privilege="${4:-}" tmp
    if [[ "${DRY_RUN}" == 1 ]]; then
        local sudo_prefix=""
        if [[ "${privilege}" == root || "${SYSTEM_MODE}" == 1 ]] && [[ "$(id -u)" != 0 ]]; then
            sudo_prefix="sudo "
        fi
        printf '[dry-run] %sinstall -D -m %s <generated> %s\n' "${sudo_prefix}" "${mode}" "${dest}"
        return 0
    fi
    [[ -n "${TMP_DIR}" ]] || TMP_DIR="$(mktemp -d -t systrail-install.XXXXXX)"
    tmp="$(mktemp -p "${TMP_DIR}")"
    printf '%s' "${content}" >"${tmp}"
    if [[ "${privilege}" == root ]]; then
        as_root install -D -m "${mode}" "${tmp}" "${dest}"
    else
        fs_run install -D -m "${mode}" "${tmp}" "${dest}"
    fi
}

# render_string SRC KEY=VALUE... - print a template with every @KEY@ replaced (no side effect).
render_string() {
    local src="$1" content pair
    shift
    [[ -r "${src}" ]] || die "template not found: ${src}"
    content="$(<"${src}")"$'\n'
    for pair in "$@"; do
        content="${content//@${pair%%=*}@/${pair#*=}}"
    done
    printf '%s' "${content}"
}

# find_applet CANDIDATE... - print the first existing path below APPLETS_DIR.
find_applet() {
    local candidate
    for candidate in "$@"; do
        if [[ -e "${APPLETS_DIR}/${candidate}" ]]; then
            printf '%s' "${APPLETS_DIR}/${candidate}"
            return 0
        fi
    done
    return 1
}

# venv_python - path of the virtual environment's interpreter.
venv_python() {
    printf '%s/bin/python' "${VENV_DIR}"
}

# venv_pip ARGS... - pip inside the virtual environment (quiet unless verbose).
venv_pip() {
    local -a flags=(--disable-pip-version-check)
    [[ "${VERBOSE}" == 1 ]] || flags+=(--quiet)
    fs_run "$(venv_python)" -m pip "$@" "${flags[@]}"
}

# current_user - login name of the user being installed for.
current_user() {
    id -un
}

# --- step 1: distribution packages ----------------------------------------------------------------

# enable_epel - offer to enable EPEL (and CRB/PowerTools) on RHEL-like systems.
# Return 0 when EPEL is (or becomes) available.
enable_epel() {
    local major
    major="$(version_major "${OS_VERSION}")"
    if pkg_is_installed dnf epel-release; then
        debug "EPEL already enabled"
        return 0
    fi
    note "On RHEL-like systems python3-qt5, espeak-ng and the desktop plugins come from EPEL"
    note "(Extra Packages for Enterprise Linux, maintained by the Fedora project)."
    if ! ask_yes_no "Enable the EPEL repository?" y; then
        return 1
    fi
    if [[ "${OS_ID}" == rhel ]]; then
        as_root dnf install -y "https://dl.fedoraproject.org/pub/epel/epel-release-latest-${major}.noarch.rpm" \
            || { warn "could not install epel-release"; return 1; }
        as_root subscription-manager repos --enable "codeready-builder-for-rhel-${major}-$(uname -m)-rpms" \
            || warn "could not enable CodeReady Builder; some EPEL packages may be missing"
    else
        as_root dnf install -y epel-release || { warn "could not install epel-release"; return 1; }
        if ((major >= 9)); then
            as_root dnf config-manager --set-enabled crb || warn "could not enable the CRB repository"
        elif ((major == 8)); then
            as_root dnf config-manager --set-enabled powertools || warn "could not enable PowerTools"
        fi
    fi
    manifest_add pkg "dnf:epel-release"
    return 0
}

# install_packages PKGS... - install in one transaction, then one by one on failure so that a
# single unavailable package does not prevent the others from being installed.
install_packages() {
    local -a cmd
    local pkg failed=0
    mapfile -t cmd < <(pkg_install_cmd "${PKG_MANAGER}" "$@")
    if as_root "${cmd[@]}"; then
        return 0
    fi
    warn "the batch installation failed; retrying package by package"
    for pkg in "$@"; do
        mapfile -t cmd < <(pkg_install_cmd "${PKG_MANAGER}" "${pkg}")
        as_root "${cmd[@]}" || { warn "could not install ${pkg}"; failed=1; }
    done
    return "${failed}"
}

step_packages() {
    section "Distribution packages"
    if [[ "${DO_PACKAGES}" == 0 ]]; then
        info "skipped (--no-packages)"
        return 0
    fi
    local -a wanted missing=() kept=()
    local pkg
    read -r -a wanted <<<"$(packages_for "${DISTRO}" "${OS_VERSION}" "${DESKTOP}")"

    if [[ "${DISTRO}" == rhel ]] && ! enable_epel; then
        warn "EPEL declined: skipping EPEL-only packages; Qt will be installed from PyPI"
        QT_PIP_FALLBACK=1
        for pkg in "${wanted[@]}"; do
            is_epel_package "${pkg}" || kept+=("${pkg}")
        done
        wanted=("${kept[@]}")
    fi

    for pkg in "${wanted[@]}"; do
        if pkg_is_installed "${PKG_MANAGER}" "${pkg}"; then
            printf '  %-48s %s\n' "${pkg}" "already installed"
        else
            printf '  %-48s %s\n' "${pkg}" "to install"
            missing+=("${pkg}")
        fi
    done
    if ((${#missing[@]} == 0)); then
        success "all required packages are already installed"
        return 0
    fi
    info "packages to install with ${PKG_MANAGER}: ${missing[*]}"
    if ! ask_yes_no "Install these ${#missing[@]} packages now (requires sudo)?" y; then
        warn "package installation skipped; SysTrail may lack some features"
        return 0
    fi
    if [[ "${PKG_MANAGER}" == apt ]]; then
        as_root apt-get update || warn "apt-get update failed; using the current package lists"
    fi
    install_packages "${missing[@]}" || warn "some packages could not be installed"

    # Record only what this run added, so that uninstall never removes pre-existing packages.
    for pkg in "${missing[@]}"; do
        if [[ "${DRY_RUN}" == 1 ]] || pkg_is_installed "${PKG_MANAGER}" "${pkg}"; then
            manifest_add pkg "${PKG_MANAGER}:${pkg}"
        fi
    done
}

# --- step 2: sensor access (RAPL energy counters, drive temperatures) -------------------------------

setup_rapl_access() {
    local user rule
    user="$(current_user)"
    note "RAPL energy counters give the CPU package / DRAM power draw (power.cpu, power.total)."
    note "Since the PLATYPUS fix (CVE-2020-8694, CVE-2020-8695) the kernel makes them readable by"
    note "root only. SECURITY NOTE: fine-grained energy readings can leak information through a"
    note "power side channel. Granting access is acceptable on a single-user workstation; it is"
    note "NOT recommended on shared, multi-user or multi-tenant hosts."
    if [[ "${WANT_RAPL}" != yes ]] && ! ask_yes_no "Let '${user}' read the RAPL energy counters (udev rule + '${SYSTRAIL_GROUP}' group)?" n; then
        info "RAPL access not granted (power metrics from batteries and GPUs still work)"
        return 0
    fi
    if [[ "${DRY_RUN}" == 1 ]] || ! getent group "${SYSTRAIL_GROUP}" >/dev/null 2>&1; then
        as_root groupadd -r "${SYSTRAIL_GROUP}" || { warn "could not create the ${SYSTRAIL_GROUP} group"; return 0; }
        manifest_add group "${SYSTRAIL_GROUP}"
    fi
    if [[ "${DRY_RUN}" == 1 ]] || ! id -nG "${user}" 2>/dev/null | tr ' ' '\n' | grep -qxF -- "${SYSTRAIL_GROUP}"; then
        as_root usermod -aG "${SYSTRAIL_GROUP}" "${user}" || { warn "could not add ${user} to ${SYSTRAIL_GROUP}"; return 0; }
        manifest_add usergroup "${user}:${SYSTRAIL_GROUP}"
    fi
    rule="$(rapl_udev_rule "${SYSTRAIL_GROUP}")"
    install_content "${rule}" "${RAPL_RULE_PATH}" 0644 root
    manifest_add udev "${RAPL_RULE_PATH}"
    as_root udevadm control --reload || warn "udevadm control --reload failed"
    as_root udevadm trigger --subsystem-match=powercap --action=add || warn "udevadm trigger failed"
    NOTES+=("RAPL: the '${SYSTRAIL_GROUP}' group membership takes effect at your next login.")
    success "RAPL energy counters readable by the '${SYSTRAIL_GROUP}' group"
}

setup_drivetemp() {
    if drivetemp_loaded; then
        debug "drivetemp already loaded"
        return 0
    fi
    note "SATA/SAS drive temperatures need the 'drivetemp' kernel module (NVMe drives report"
    note "their temperature without it)."
    if [[ "${WANT_DRIVETEMP}" != yes ]] && ! ask_yes_no "Load the drivetemp module now and at every boot?" n; then
        info "drivetemp not loaded"
        return 0
    fi
    as_root modprobe drivetemp || { warn "could not load drivetemp (module missing in this kernel?)"; return 0; }
    install_content "drivetemp"$'\n' "${DRIVETEMP_CONF_PATH}" 0644 root
    manifest_add modules-load "${DRIVETEMP_CONF_PATH}"
    success "drivetemp loaded and persisted in ${DRIVETEMP_CONF_PATH}"
}

step_sensors() {
    section "Sensor access (temperature and power)"
    if [[ "${WANT_RAPL}" == no ]]; then
        info "RAPL access: skipped (--no-rapl-access)"
    elif rapl_present || [[ "${WANT_RAPL}" == yes ]]; then
        setup_rapl_access
    else
        info "no RAPL powercap zone found: nothing to configure"
    fi
    if [[ "${WANT_DRIVETEMP}" == no ]]; then
        info "drivetemp: skipped (--no-drivetemp)"
    else
        setup_drivetemp
    fi
}

# --- step 3: application ---------------------------------------------------------------------------

check_python() {
    if ! have python3; then
        [[ "${DRY_RUN}" == 1 ]] && { warn "python3 not found (it would be installed by the package step)"; return 0; }
        die "python3 is not installed; re-run without --no-packages or install it first"
    fi
    if ! python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)'; then
        die "Python >= 3.9 is required (found $(python3 -V 2>&1))"
    fi
    debug "$(python3 -V 2>&1)"
}

# qt_available - true when a supported Qt binding imports in the virtual environment.
qt_available() {
    "$(venv_python)" - <<'PY' >/dev/null 2>&1
import importlib
for name in ("PySide6.QtWidgets", "PyQt6.QtWidgets", "PyQt5.QtWidgets"):
    try:
        importlib.import_module(name)
        raise SystemExit(0)
    except ImportError:
        continue
raise SystemExit(1)
PY
}

step_application() {
    section "Application"
    check_python
    if [[ "${DRY_RUN}" == 1 || ! -x "$(venv_python)" ]]; then
        info "creating the virtual environment ${VENV_DIR}"
        fs_run mkdir -p "${APPDIR}"
        fs_run python3 -m venv --system-site-packages "${VENV_DIR}"
    else
        info "reusing the virtual environment ${VENV_DIR}"
    fi
    manifest_add venv "${VENV_DIR}"

    info "installing SysTrail from ${SOURCE_DIR}"
    if ! venv_pip install --upgrade "${SOURCE_DIR}"; then
        warn "isolated build failed (offline?); retrying with the system setuptools"
        venv_pip install --upgrade --no-build-isolation "${SOURCE_DIR}" \
            || die "pip could not install SysTrail; see the messages above"
    fi

    if [[ "${DRY_RUN}" == 1 ]]; then
        printf '[dry-run] verify that a Qt binding (PySide6, PyQt6 or PyQt5) imports\n'
        if [[ "${QT_PIP_FALLBACK}" == 1 ]]; then
            venv_pip install "PySide6-Essentials>=6.4"
        fi
    elif [[ "${QT_PIP_FALLBACK}" == 1 ]] || ! qt_available; then
        warn "no Qt binding is importable from the virtual environment"
        if ask_yes_no "Install PySide6-Essentials from PyPI into the virtual environment (~120 MB)?" y; then
            venv_pip install "PySide6-Essentials>=6.4" || warn "pip could not install PySide6-Essentials"
        fi
        if qt_available; then
            success "Qt binding available"
        else
            warn "still no Qt binding: the tray will not start (CLI commands still work)"
        fi
    else
        success "Qt binding available"
    fi

    fs_run mkdir -p "${BINDIR}"
    fs_run ln -sfn "${VENV_DIR}/bin/systrail" "${BINDIR}/systrail"
    manifest_add file "${BINDIR}/systrail"

    install_content "$(render_string "${SOURCE_DIR}/packaging/systrail.desktop.in" "BINDIR=${BINDIR}")" \
        "${DATADIR}/applications/systrail.desktop" 0644
    manifest_add file "${DATADIR}/applications/systrail.desktop"

    fs_run install -D -m 0644 "${SOURCE_DIR}/packaging/systrail.svg" \
        "${DATADIR}/icons/hicolor/scalable/apps/systrail.svg"
    manifest_add file "${DATADIR}/icons/hicolor/scalable/apps/systrail.svg"

    if [[ -r "${SOURCE_DIR}/packaging/systrail.1" ]]; then
        fs_run install -D -m 0644 "${SOURCE_DIR}/packaging/systrail.1" "${DATADIR}/man/man1/systrail.1"
        manifest_add file "${DATADIR}/man/man1/systrail.1"
    fi

    if [[ "${DRY_RUN}" != 1 ]] && have update-desktop-database; then
        run_quiet update-desktop-database "${DATADIR}/applications" || true
    fi
    if [[ "${DRY_RUN}" != 1 ]] && have gtk-update-icon-cache && [[ -f "${DATADIR}/icons/hicolor/index.theme" ]]; then
        run_quiet gtk-update-icon-cache -q -t "${DATADIR}/icons/hicolor" || true
    fi
    case ":${PATH}:" in
        *":${BINDIR}:"*) ;;
        *) NOTES+=("${BINDIR} is not in your PATH: add 'export PATH=\"${BINDIR}:\$PATH\"' to ~/.profile.") ;;
    esac
    success "SysTrail installed: ${BINDIR}/systrail"
}

# --- step 4: desktop applet ------------------------------------------------------------------------

# gnome_shell_major - major version of GNOME Shell (0 when not installed).
gnome_shell_major() {
    local out
    have gnome-shell || { echo 0; return; }
    out="$(gnome-shell --version 2>/dev/null || true)"
    out="$(grep -oE '[0-9]+(\.[0-9]+)*' <<<"${out}" | head -n1 || true)"
    version_major "${out:-0}"
}

# gnome_ext_enabled UUID - true when the extension is in the enabled list.
gnome_ext_enabled() {
    have gnome-extensions || return 1
    gnome-extensions list --enabled 2>/dev/null | grep -qxF -- "$1"
}

# gnome_ext_present UUID - true when GNOME Shell knows the extension.
gnome_ext_present() {
    have gnome-extensions || return 1
    gnome-extensions list 2>/dev/null | grep -qxF -- "$1"
}

# gnome_enable UUID - enable an extension; fall back to editing the gsettings list directly when
# the running shell does not know the extension yet (always the case right after copying it on
# Wayland). The change then takes effect at the next login.
gnome_enable() {
    local uuid="$1" current updated
    if [[ "${DRY_RUN}" == 1 ]]; then
        run gnome-extensions enable "${uuid}"
        return 0
    fi
    if have gnome-extensions && gnome-extensions enable "${uuid}" 2>/dev/null; then
        return 0
    fi
    have gsettings || return 1
    current="$(gsettings get org.gnome.shell enabled-extensions 2>/dev/null)" || return 1
    updated="$(python3 - "${current}" "${uuid}" <<'PY'
import ast
import sys
raw, uuid = sys.argv[1].strip(), sys.argv[2]
if raw.startswith("@as"):
    raw = raw[3:].strip()
items = list(ast.literal_eval(raw or "[]"))
if uuid not in items:
    items.append(uuid)
print(str(items))
PY
)" || return 1
    gsettings set org.gnome.shell enabled-extensions "${updated}"
}

# gnome_ext_max_version DIR - highest shell-version declared by DIR/metadata.json (0 if unknown).
gnome_ext_max_version() {
    python3 - "$1/metadata.json" <<'PY' 2>/dev/null || echo 0
import json
import sys
try:
    with open(sys.argv[1], encoding="utf-8") as handle:
        versions = json.load(handle).get("shell-version", [])
    print(max(int(str(v).split(".")[0]) for v in versions))
except (OSError, ValueError, TypeError):
    print(0)
PY
}

install_gnome_applet() {
    local major src dest uuid declared
    major="$(gnome_shell_major)"
    if ((major == 0)); then
        warn "gnome-shell not found: GNOME extension skipped"
        return 0
    fi
    if ((major < 40)); then
        warn "GNOME Shell ${major} is too old for the SysTrail extension (40 or later required)"
        return 0
    fi
    if ((major >= 45)); then
        src="$(find_applet "gnome/${GNOME_UUID}" "${GNOME_UUID}" "gnome-shell/${GNOME_UUID}")" || src=""
        info "GNOME Shell ${major}: ES module extension (GNOME 45 and later)"
        if [[ -n "${src}" ]]; then
            declared="$(gnome_ext_max_version "${src}")"
            if ((declared > 0 && major > declared)); then
                warn "GNOME Shell ${major} is newer than the versions declared by the SysTrail extension (up to ${declared}); GNOME may refuse to load it until metadata.json lists ${major}"
            fi
        fi
    else
        src="$(find_applet "gnome/legacy/${GNOME_UUID}" "legacy/${GNOME_UUID}" "gnome-shell/legacy/${GNOME_UUID}")" || src=""
        info "GNOME Shell ${major}: legacy extension (GNOME 40-44)"
    fi
    if [[ -z "${src}" ]]; then
        warn "GNOME extension sources not found under ${APPLETS_DIR}; skipped"
        return 0
    fi
    dest="${DATADIR}/gnome-shell/extensions/${GNOME_UUID}"
    fs_run rm -rf "${dest}"
    fs_run mkdir -p "$(dirname -- "${dest}")"
    fs_run cp -R "${src}" "${dest}"
    manifest_add gnome-ext "${GNOME_UUID}"
    manifest_add dir "${dest}"
    gnome_enable "${GNOME_UUID}" || warn "could not enable ${GNOME_UUID}; enable it in the Extensions app"

    # The tray icons themselves need AppIndicator/StatusNotifier support in GNOME Shell.
    for uuid in "${APPINDICATOR_UUIDS[@]}"; do
        if [[ "${DRY_RUN}" == 1 ]]; then
            run gnome-extensions enable "${uuid}"
            manifest_add gnome-ext-enable "${uuid}"
            break
        fi
        if gnome_ext_present "${uuid}" && ! gnome_ext_enabled "${uuid}"; then
            if gnome_enable "${uuid}"; then
                manifest_add gnome-ext-enable "${uuid}"
            fi
        fi
    done
    if [[ "${SESSION}" == wayland ]]; then
        NOTES+=("GNOME on Wayland: log out and back in to load the SysTrail extension.")
    else
        NOTES+=("GNOME on X11: press Alt+F2, type 'r' and Enter (or log out) to load the extension.")
    fi
}

# plasma_major - major version of the Plasma desktop (0 when unknown): plasmashell --version,
# else the kpackagetool generation that is installed.
plasma_major() {
    local out
    if have plasmashell; then
        out="$(plasmashell --version 2>/dev/null || true)"
        out="$(grep -oE '[0-9]+(\.[0-9]+)*' <<<"${out}" | head -n1 || true)"
        if [[ -n "${out}" ]]; then
            version_major "${out}"
            return
        fi
    fi
    if have kpackagetool6; then echo 6
    elif have kpackagetool5; then echo 5
    else echo 0
    fi
}

install_kde_applet() {
    local tool="" src action="--install" major
    local -a scope=()
    major="$(plasma_major)"
    if ((major > 0 && major < 6)); then
        warn "Plasma ${major} detected: the SysTrail Plasma widget requires Plasma 6; widget skipped (the tray icons work on Plasma 5)"
        return 0
    fi
    if have kpackagetool6; then tool=kpackagetool6
    elif [[ "${DRY_RUN}" == 1 ]]; then tool=kpackagetool6
    else
        warn "kpackagetool6 not found: Plasma widget skipped (the tray icons still work)"
        return 0
    fi
    src="$(find_applet "kde/${PLASMOID_ID}" "plasma/${PLASMOID_ID}" "plasmoid/${PLASMOID_ID}" "${PLASMOID_ID}")" || {
        warn "Plasma widget sources not found under ${APPLETS_DIR}; skipped"
        return 0
    }
    [[ "${SYSTEM_MODE}" == 1 ]] && scope=(--global)
    if [[ "${DRY_RUN}" != 1 ]] && "${tool}" "${scope[@]}" --type Plasma/Applet --show "${PLASMOID_ID}" >/dev/null 2>&1; then
        action="--upgrade"
    fi
    fs_run "${tool}" "${scope[@]}" --type Plasma/Applet "${action}" "${src}" \
        || { warn "${tool} failed; Plasma widget not installed"; return 0; }
    manifest_add plasmoid "${PLASMOID_ID}"
    NOTES+=("KDE Plasma: right-click the panel > Add Widgets... > 'SysTrail' to add the widget.")
}

install_xfce_applet() {
    local src
    src="$(find_applet "xfce/systrail-genmon" "systrail-genmon")" || {
        warn "XFCE genmon script not found under ${APPLETS_DIR}; skipped"
        return 0
    }
    fs_run install -D -m 0755 "${src}" "${BINDIR}/systrail-genmon"
    manifest_add file "${BINDIR}/systrail-genmon"
    NOTES+=("XFCE: right-click the panel > Panel > Add New Items... > Generic Monitor, then set")
    NOTES+=("  Command to '${BINDIR}/systrail-genmon', label off, period 2 s.")
}

step_applet() {
    section "Desktop integration (${DESKTOP})"
    if [[ "${DO_APPLET}" == 0 ]]; then
        info "skipped (--no-applet)"
        return 0
    fi
    case "${DESKTOP}" in
        gnome|kde|xfce)
            if ! ask_yes_no "Install the SysTrail ${DESKTOP^^} panel applet?" y; then
                info "applet skipped"
                return 0
            fi
            ;;
    esac
    case "${DESKTOP}" in
        gnome) install_gnome_applet ;;
        kde) install_kde_applet ;;
        xfce) install_xfce_applet ;;
        lxde) info "LXDE: the lxpanel system tray shows the SysTrail icons natively; nothing to install" ;;
        *) info "desktop '${DESKTOP}': no applet; SysTrail needs a StatusNotifier or XEmbed system tray" ;;
    esac
}

# --- step 5: optional voices -----------------------------------------------------------------------

install_piper() {
    local lang spec name base model config size sha url
    lang="${WIZ_LANGUAGE:-auto}"
    [[ "${lang}" == auto ]] && lang="$(language_from_locale)"
    spec="$(piper_voice_for "${lang}")"
    if [[ -z "${spec}" ]]; then
        warn "Piper has no voice for '${lang}'; alerts will use Kokoro or espeak-ng"
        return 0
    fi
    name="$(piper_voice_name "${spec}")"
    base="${VOICES_DIR}/piper"
    model="${base}/${name}.onnx"
    config="${model}.json"
    url="$(piper_voice_url "${spec}" onnx)"
    if [[ "${DRY_RUN}" != 1 ]]; then
        size="$(remote_size "${url}")"
        info "Piper voice ${name} ($(human_size "${size}")) from huggingface.co/rhasspy/piper-voices"
    else
        info "Piper voice ${name} from huggingface.co/rhasspy/piper-voices"
    fi
    venv_pip install "piper-tts>=1.2" || { warn "pip could not install piper-tts"; return 0; }
    sha=""
    [[ "${DRY_RUN}" == 1 ]] || sha="$(remote_sha256 "${url}")"
    if ! download_file "${url}" "${model}" "${sha}" \
        || ! download_file "$(piper_voice_url "${spec}" onnx.json)" "${config}"; then
        warn "Piper voice download failed; skipped"
        return 0
    fi
    if [[ "${DRY_RUN}" != 1 ]] && ! validate_json "${config}"; then
        warn "invalid voice configuration ${config}; voice removed"
        rm -f -- "${model}" "${config}"
        return 0
    fi
    manifest_add dir "${VOICES_DIR}"
    PIPER_MODEL_PATH="${model}"
    success "Piper voice installed: ${model}"
}

install_kokoro() {
    local file base="${VOICES_DIR}/kokoro"
    venv_pip install "kokoro-onnx>=0.4" "soundfile>=0.12" || { warn "pip could not install kokoro-onnx"; return 0; }
    for file in "${KOKORO_FILES[@]}"; do
        if [[ "${DRY_RUN}" != 1 && -s "${base}/${file}" ]]; then
            info "${file} already downloaded"
            continue
        fi
        download_file "${KOKORO_BASE_URL}/${file}" "${base}/${file}" \
            || { warn "Kokoro download failed; skipped"; return 0; }
    done
    manifest_add dir "${VOICES_DIR}"
    KOKORO_MODEL_PATH="${base}/kokoro-v1.0.onnx"
    KOKORO_VOICES_PATH="${base}/voices-v1.0.bin"
    success "Kokoro installed: ${base}"
}

step_voices() {
    section "Neural text-to-speech voices (optional)"
    if [[ "${DO_VOICES}" == 0 ]]; then
        info "skipped (--no-voices); espeak-ng remains available for spoken alerts"
        return 0
    fi
    if [[ "${WANT_PIPER}" == yes ]] || ask_yes_no "Install Piper TTS and a voice for your language (~65 MB download)?" y; then
        install_piper
    fi
    if [[ "${WANT_KOKORO}" == yes ]] || ask_yes_no "Install Kokoro TTS (~${KOKORO_APPROX_SIZE} download)?" n; then
        install_kokoro
    fi
}

# --- step 6: setup wizard --------------------------------------------------------------------------

step_wizard() {
    section "Setup wizard"
    local -a args=()
    if [[ "${NON_INTERACTIVE}" == 1 || ! -t 0 ]]; then
        args+=(--non-interactive)
    fi
    [[ -n "${WIZ_METRICS}" ]] && args+=(--metrics "${WIZ_METRICS}")
    [[ -n "${WIZ_COLORS}" ]] && args+=(--colors "${WIZ_COLORS}")
    [[ -n "${WIZ_LANGUAGE}" ]] && args+=(--language "${WIZ_LANGUAGE}")
    [[ -n "${PIPER_MODEL_PATH}" ]] && args+=(--piper-model "${PIPER_MODEL_PATH}")
    [[ -n "${KOKORO_MODEL_PATH}" ]] && args+=(--kokoro-model "${KOKORO_MODEL_PATH}" --kokoro-voices "${KOKORO_VOICES_PATH}")
    manifest_add config "${CONFIG_DIR}"
    # The wizard writes the user configuration: it always runs as the user, even in system mode.
    if ! run "$(venv_python)" -m systrail.wizard "${args[@]}"; then
        warn "the setup wizard did not complete; run 'systrail wizard' later"
    fi
}

# --- step 7: autostart -----------------------------------------------------------------------------

step_autostart() {
    section "Autostart"
    local enable=0
    case "${AUTOSTART}" in
        yes) enable=1 ;;
        no) enable=0 ;;
        *) if ask_yes_no "Start SysTrail automatically when you log in?" y; then enable=1; fi ;;
    esac
    if [[ "${enable}" == 0 ]]; then
        info "autostart not configured (re-run the installer with --autostart to enable it)"
        return 0
    fi
    if [[ "${USE_SYSTEMD}" == 1 ]]; then
        install_user_content "$(render_string "${SOURCE_DIR}/packaging/systrail.service.in" "BINDIR=${BINDIR}")" \
            "${SYSTEMD_UNIT}"
        manifest_add systemd-unit "${SYSTEMD_UNIT}"
        run systemctl --user daemon-reload || warn "systemctl --user daemon-reload failed"
        run systemctl --user enable systrail.service || warn "could not enable systrail.service"
        success "systemd user unit enabled: ${SYSTEMD_UNIT}"
    else
        install_user_content "$(render_string "${SOURCE_DIR}/packaging/systrail-autostart.desktop.in" "BINDIR=${BINDIR}")" \
            "${AUTOSTART_FILE}"
        manifest_add autostart "${AUTOSTART_FILE}"
        success "autostart entry created: ${AUTOSTART_FILE}"
    fi
}

# install_user_content CONTENT DEST - write a file owned by the user (never through sudo).
install_user_content() {
    local saved="${SYSTEM_MODE}"
    SYSTEM_MODE=0
    install_content "$1" "$2" 0644
    SYSTEM_MODE="${saved}"
}

# --- step 8: start now -----------------------------------------------------------------------------

step_start() {
    section "Start"
    local start=0
    case "${START_NOW}" in
        yes) start=1 ;;
        no) start=0 ;;
        *) if ask_yes_no "Start SysTrail now?" y; then start=1; fi ;;
    esac
    if [[ "${start}" == 0 ]]; then
        info "start it later from the application menu or with: ${BINDIR}/systrail run"
        return 0
    fi
    if ! has_graphical_session; then
        warn "no graphical session (DISPLAY and WAYLAND_DISPLAY are unset); start it later with 'systrail run'"
        return 0
    fi
    run mkdir -p "${STATE_DIR}"
    manifest_add dir "${STATE_DIR}"
    if [[ "${DRY_RUN}" == 1 ]]; then
        printf '[dry-run] setsid -f %s run >>%s 2>&1 </dev/null\n' "${BINDIR}/systrail" "${LOG_FILE}"
        return 0
    fi
    if have setsid; then
        setsid -f "${BINDIR}/systrail" run >>"${LOG_FILE}" 2>&1 </dev/null
    else
        nohup "${BINDIR}/systrail" run >>"${LOG_FILE}" 2>&1 </dev/null &
        disown || true
    fi
    success "SysTrail started (log: ${LOG_FILE})"
}

# --- main ------------------------------------------------------------------------------------------

main() {
    parse_args "$@"
    if [[ "$(id -u)" == 0 && "${SYSTEM_MODE}" == 0 && -z "${PREFIX}" ]]; then
        die "do not run the installer as root: it installs for the current user (use --system for a system-wide install)"
    fi
    detect_platform
    setup_paths
    print_summary
    if [[ "${DRY_RUN}" != 1 && "${ASSUME_YES}" != 1 ]] && ! ask_yes_no "Continue with the installation?" y; then
        info "nothing changed"
        exit 0
    fi
    manifest_init "${MANIFEST_PATH}" "$([[ "${SYSTEM_MODE}" == 1 ]] && echo "system prefix=${PREFIX}" || echo "user prefix=${PREFIX}")"

    step_packages
    step_sensors
    step_application
    step_applet
    step_voices
    step_wizard
    step_autostart
    step_start

    section "Done"
    success "SysTrail ${SYSTRAIL_VERSION} is installed"
    note "Manifest: ${MANIFEST_PATH} (used by ./uninstall.sh)"
    local line
    for line in "${NOTES[@]}"; do
        note "${line}"
    done
}

main "$@"
