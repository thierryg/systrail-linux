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
VOICE_LANGUAGE_OPT=""
PYTHON_OPT=""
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

# Results of the language steps: the interface language chosen (INSTALL_LANGUAGE, may be
# "auto"), its effective value (UI_LANGUAGE), how it was obtained (LANGUAGE_SOURCE: option,
# chosen or detected) and the language of the spoken alerts (VOICE_LANGUAGE).
INSTALL_LANGUAGE=""
UI_LANGUAGE="en"
LANGUAGE_SOURCE="detected"
VOICE_LANGUAGE=""
VOICE_LANGUAGE_EXPLICIT=0
CHOSEN_LANGUAGE=""

# Interpreter used to build the virtual environment (select_python).
PYTHON=""

# Facts recorded by the steps so that the start step can load what needs loading.
RAPL_GROUP_ADDED=0
GNOME_EXT_INSTALLED=0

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
      --python PATH       Interpreter used to build the virtual environment (default: the
                          distribution's /usr/bin/python3, whose Qt packages are visible)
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
      --language CODE     Interface language without asking: auto, en, fr, de, nl, es, pt,
                          id, zh-Hant, ja, ru, ko (default: asked, proposing the locale's)
      --voice-language CODE
                          Language of the spoken alerts without asking (default: asked,
                          proposing the interface language)

Environment (testing):
  SYSTRAIL_OS_RELEASE     Path of an os-release file to use instead of /etc/os-release
  SYSTRAIL_ROOT           Root directory prepended to /etc/os-release and /sys
  SYSTRAIL_APPLETS_DIR    Directory holding the applets (default: systrail/applets)
  SYSTRAIL_INSTALLED_PACKAGES  Space-separated list replacing the package database query
  SYSTRAIL_PYTHON         Same as --python
  SYSTRAIL_GNOME_RELOAD_TIMEOUT  Seconds to wait for GNOME Shell after a reload (default 15)
  SYSTRAIL_START_CHECK_DELAY     Seconds before checking that SysTrail still runs (default 3)
  SYSTRAIL_FORCE_PROMPTS  1 = ask the questions even when stdin is not a terminal (answers
                          read from stdin, e.g. a pipe)

Messages are shown in the chosen language (catalogs of systrail/i18n/locales); this help is
in English.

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
    error "$(t "installation failed at line {line} (exit status {status}): {command}" line="${line}" status="${status}" command="${command}")"
    note "$(t "Re-run with --verbose for details.")"
    if [[ -n "${MANIFEST:-}" && -s "${MANIFEST}" ]]; then
        note "$(t "Changes made so far are listed in {manifest}; ./uninstall.sh reverts them." manifest="${MANIFEST}")"
    fi
    exit "${status}"
}

on_interrupt() {
    trap - INT TERM
    echo >&2
    error "$(t "installation interrupted")"
    if [[ -n "${MANIFEST:-}" && -s "${MANIFEST}" ]]; then
        note "$(t "Changes made so far are listed in {manifest}; ./uninstall.sh reverts them." manifest="${MANIFEST}")"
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
        die "$(t "option {option} requires a value (see --help)" option="$1")" 2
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
            --python) need_value "$1" "${2:-}"; PYTHON_OPT="$2"; shift ;;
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
            --voice-language) need_value "$1" "${2:-}"; VOICE_LANGUAGE_OPT="$2"; shift ;;
            *) die "$(t "unknown option: {option} (see --help)" option="$1")" 2 ;;
        esac
        shift
    done
}

# --- step 0: language -------------------------------------------------------------------------------

# print_language_menu - numbered list of the supported languages with their native names.
print_language_menu() {
    local i
    for ((i = 0; i < ${#LANGUAGE_CODES[@]}; i++)); do
        printf '  %2d. %s\n' "$((i + 1))" "$(language_label "${LANGUAGE_CODES[i]}")"
    done
}

# choose_language PROMPT DEFAULT - show the menu and ask for a language (number or code) until
# the answer is valid; the result is stored in CHOSEN_LANGUAGE. An empty answer or the end of
# input keeps DEFAULT, and so do MAX_ATTEMPTS invalid answers (with a warning).
choose_language() {
    local prompt="$1" default="$2" attempt code
    CHOSEN_LANGUAGE="${default}"
    print_language_menu
    for ((attempt = 0; attempt < MAX_ATTEMPTS; attempt++)); do
        prompt_read "${prompt} " || return 0
        [[ -n "${REPLY_TEXT//[[:space:]]/}" ]] || return 0
        if code="$(parse_language_choice "${REPLY_TEXT}")"; then
            CHOSEN_LANGUAGE="${code}"
            return 0
        fi
        printf '%s\n' "$(t "Unknown choice: {choice}" choice="${REPLY_TEXT}")"
    done
    warn "$(t "Too many invalid answers")"
}

# check_language_option OPTION VALUE - fail (exit 2) unless VALUE is "auto" or a language code.
check_language_option() {
    if [[ "$2" != auto ]] && ! is_language_code "$2"; then
        die "$(t "unsupported {option} '{value}'; choose one of: auto {codes}" option="$1" value="$2" codes="${LANGUAGE_CODES[*]}")" 2
    fi
}

# step_language - the very first question: the interface language, which is also the language
# of every following message. The locale's language is proposed; --language skips the question
# and --yes / --non-interactive / no terminal take the proposal.
step_language() {
    local detected
    detected="$(language_from_locale)"
    i18n_load "${detected}"
    [[ -z "${WIZ_LANGUAGE}" ]] || check_language_option --language "${WIZ_LANGUAGE}"
    [[ -z "${VOICE_LANGUAGE_OPT}" ]] || check_language_option --voice-language "${VOICE_LANGUAGE_OPT}"
    section "$(t "Language")"
    if [[ -n "${WIZ_LANGUAGE}" ]]; then
        INSTALL_LANGUAGE="${WIZ_LANGUAGE}"
        LANGUAGE_SOURCE="option"
    elif prompts_enabled; then
        choose_language "$(t "Default language [{language}]:" language="${LANGUAGE_NAMES[${detected}]}")" "${detected}"
        INSTALL_LANGUAGE="${CHOSEN_LANGUAGE}"
        LANGUAGE_SOURCE="chosen"
    else
        INSTALL_LANGUAGE="${detected}"
        LANGUAGE_SOURCE="detected"
    fi
    UI_LANGUAGE="${INSTALL_LANGUAGE}"
    [[ "${UI_LANGUAGE}" != auto ]] || UI_LANGUAGE="${detected}"
    i18n_load "${UI_LANGUAGE}"
    info "$(t "Interface language: {language}" language="$(language_label "${UI_LANGUAGE}")")"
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
        [[ -n "${DISTRO}" ]] || die "$(t "unsupported --distro '{distro}'; choose one of: {distros}" distro="${DISTRO_OVERRIDE}" distros="${SUPPORTED_DISTROS[*]}")" 2
    else
        DISTRO="$(normalize_distro "${OS_ID}" "${OS_ID_LIKE}")"
    fi
    if [[ -z "${DISTRO}" ]]; then
        error "$(t "unsupported distribution: '{name}' (ID={id}, ID_LIKE={id_like})" name="${OS_NAME}" id="${OS_ID:-?}" id_like="${OS_ID_LIKE:-none}")"
        note "$(t "Supported: Debian, Ubuntu, Linux Mint, Fedora, RHEL/Rocky/AlmaLinux/CentOS, Gentoo.")"
        note "$(t "If your distribution is compatible with one of them, retry with --distro ID")"
        note "$(t "({distros}) or install manually with 'pip install .' (see README.md)." distros="${SUPPORTED_DISTROS[*]}")"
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

# field LABEL VALUE - one aligned "Label: value" line (padding counted in characters, so that
# translated labels with accented letters stay aligned).
field() {
    local label="$1:" pad
    pad=$((15 - ${#label}))
    ((pad > 0)) || pad=1
    printf '  %s%*s%s\n' "${label}" "${pad}" "" "$2"
}

print_summary() {
    local mode
    if [[ "${SYSTEM_MODE}" == 1 ]]; then mode="$(t "system")"; else mode="$(t "user")"; fi
    section "$(t "Platform")"
    field "$(t "Distribution")" "${OS_NAME} (${DISTRO}, $(t "{family} family" family="${FAMILY}"), ${PKG_MANAGER})"
    field "$(t "Version")" "${OS_VERSION:-$(t "unknown")}"
    field "$(t "Desktop")" "${DESKTOP} (XDG_CURRENT_DESKTOP=${DESKTOP_RAW:-unset})"
    field "$(t "Display")" "${SESSION}"
    field "$(t "Mode")" "$(t "{mode} (prefix {prefix})" mode="${mode}" prefix="${PREFIX}")"
    field "$(t "Source")" "${SOURCE_DIR}"
    field "Python" "${PYTHON}"
    field "$(t "Language")" "$(language_label "${UI_LANGUAGE}")"
    if [[ "${DRY_RUN}" == 1 ]]; then
        field "$(t "Dry run")" "$(t "yes - nothing will be changed")"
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
    [[ -r "${src}" ]] || die "$(t "template not found: {src}" src="${src}")"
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
    note "$(t "On RHEL-like systems python3-qt5, espeak-ng and the desktop plugins come from EPEL")"
    note "$(t "(Extra Packages for Enterprise Linux, maintained by the Fedora project).")"
    if ! ask_yes_no "$(t "Enable the EPEL repository?")" y; then
        return 1
    fi
    if [[ "${OS_ID}" == rhel ]]; then
        as_root dnf install -y "https://dl.fedoraproject.org/pub/epel/epel-release-latest-${major}.noarch.rpm" \
            || { warn "$(t "could not install epel-release")"; return 1; }
        as_root subscription-manager repos --enable "codeready-builder-for-rhel-${major}-$(uname -m)-rpms" \
            || warn "$(t "could not enable CodeReady Builder; some EPEL packages may be missing")"
    else
        as_root dnf install -y epel-release || { warn "$(t "could not install epel-release")"; return 1; }
        if ((major >= 9)); then
            as_root dnf config-manager --set-enabled crb || warn "$(t "could not enable the CRB repository")"
        elif ((major == 8)); then
            as_root dnf config-manager --set-enabled powertools || warn "$(t "could not enable PowerTools")"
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
    warn "$(t "the batch installation failed; retrying package by package")"
    for pkg in "$@"; do
        mapfile -t cmd < <(pkg_install_cmd "${PKG_MANAGER}" "${pkg}")
        as_root "${cmd[@]}" || { warn "$(t "could not install {pkg}" pkg="${pkg}")"; failed=1; }
    done
    return "${failed}"
}

step_packages() {
    section "$(t "Distribution packages")"
    if [[ "${DO_PACKAGES}" == 0 ]]; then
        info "$(t "skipped (--no-packages)")"
        return 0
    fi
    local -a wanted missing=() kept=()
    local pkg
    read -r -a wanted <<<"$(packages_for "${DISTRO}" "${OS_VERSION}" "${DESKTOP}")"

    if [[ "${DISTRO}" == rhel ]] && ! enable_epel; then
        warn "$(t "EPEL declined: skipping EPEL-only packages; Qt will be installed from PyPI")"
        QT_PIP_FALLBACK=1
        for pkg in "${wanted[@]}"; do
            is_epel_package "${pkg}" || kept+=("${pkg}")
        done
        wanted=("${kept[@]}")
    fi

    for pkg in "${wanted[@]}"; do
        if pkg_is_installed "${PKG_MANAGER}" "${pkg}"; then
            printf '  %-48s %s\n' "${pkg}" "$(t "already installed")"
        else
            printf '  %-48s %s\n' "${pkg}" "$(t "to install")"
            missing+=("${pkg}")
        fi
    done
    if ((${#missing[@]} == 0)); then
        success "$(t "all required packages are already installed")"
        return 0
    fi
    info "$(t "packages to install with {manager}: {missing}" manager="${PKG_MANAGER}" missing="${missing[*]}")"
    if ! ask_yes_no "$(t "Install these {count} packages now (requires sudo)?" count="${#missing[@]}")" y; then
        warn "$(t "package installation skipped; SysTrail may lack some features")"
        return 0
    fi
    if [[ "${PKG_MANAGER}" == apt ]]; then
        as_root apt-get update || warn "$(t "apt-get update failed; using the current package lists")"
    fi
    install_packages "${missing[@]}" || warn "$(t "some packages could not be installed")"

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
    note "$(t "RAPL energy counters give the CPU package / DRAM power draw (power.cpu, power.total).")"
    note "$(t "Since the PLATYPUS fix (CVE-2020-8694, CVE-2020-8695) the kernel makes them readable by")"
    note "$(t "root only. SECURITY NOTE: fine-grained energy readings can leak information through a")"
    note "$(t "power side channel. Granting access is acceptable on a single-user workstation; it is")"
    note "$(t "NOT recommended on shared, multi-user or multi-tenant hosts.")"
    if [[ "${WANT_RAPL}" != yes ]] && ! ask_yes_no "$(t "Let '{user}' read the RAPL energy counters (udev rule + '{group}' group)?" user="${user}" group="${SYSTRAIL_GROUP}")" n; then
        info "$(t "RAPL access not granted (power metrics from batteries and GPUs still work)")"
        return 0
    fi
    if [[ "${DRY_RUN}" == 1 ]] || ! getent group "${SYSTRAIL_GROUP}" >/dev/null 2>&1; then
        as_root groupadd -r "${SYSTRAIL_GROUP}" || { warn "$(t "could not create the {group} group" group="${SYSTRAIL_GROUP}")"; return 0; }
        manifest_add group "${SYSTRAIL_GROUP}"
    fi
    if [[ "${DRY_RUN}" == 1 ]] || ! id -nG "${user}" 2>/dev/null | tr ' ' '\n' | grep -qxF -- "${SYSTRAIL_GROUP}"; then
        as_root usermod -aG "${SYSTRAIL_GROUP}" "${user}" || { warn "$(t "could not add {user} to {group}" user="${user}" group="${SYSTRAIL_GROUP}")"; return 0; }
        manifest_add usergroup "${user}:${SYSTRAIL_GROUP}"
        RAPL_GROUP_ADDED=1
    fi
    rule="$(rapl_udev_rule "${SYSTRAIL_GROUP}")"
    install_content "${rule}" "${RAPL_RULE_PATH}" 0644 root
    manifest_add udev "${RAPL_RULE_PATH}"
    as_root udevadm control --reload || warn "$(t "udevadm control --reload failed")"
    as_root udevadm trigger --subsystem-match=powercap --action=add || warn "$(t "udevadm trigger failed")"
    success "$(t "RAPL energy counters readable by the '{group}' group" group="${SYSTRAIL_GROUP}")"
}

setup_drivetemp() {
    if drivetemp_loaded; then
        debug "drivetemp already loaded"
        return 0
    fi
    note "$(t "SATA/SAS drive temperatures need the 'drivetemp' kernel module (NVMe drives report")"
    note "$(t "their temperature without it).")"
    if [[ "${WANT_DRIVETEMP}" != yes ]] && ! ask_yes_no "$(t "Load the drivetemp module now and at every boot?")" n; then
        info "$(t "drivetemp not loaded")"
        return 0
    fi
    as_root modprobe drivetemp || { warn "$(t "could not load drivetemp (module missing in this kernel?)")"; return 0; }
    install_content "drivetemp"$'\n' "${DRIVETEMP_CONF_PATH}" 0644 root
    manifest_add modules-load "${DRIVETEMP_CONF_PATH}"
    success "$(t "drivetemp loaded and persisted in {path}" path="${DRIVETEMP_CONF_PATH}")"
}

step_sensors() {
    section "$(t "Sensor access (temperature and power)")"
    if [[ "${WANT_RAPL}" == no ]]; then
        info "$(t "RAPL access: skipped (--no-rapl-access)")"
    elif rapl_present || [[ "${WANT_RAPL}" == yes ]]; then
        setup_rapl_access
    else
        info "$(t "no RAPL powercap zone found: nothing to configure")"
    fi
    if [[ "${WANT_DRIVETEMP}" == no ]]; then
        info "$(t "drivetemp: skipped (--no-drivetemp)")"
    else
        setup_drivetemp
    fi
}

# --- step 3: application ---------------------------------------------------------------------------

# select_python - choose the interpreter of the virtual environment: --python / SYSTRAIL_PYTHON,
# else the distribution's /usr/bin/python3. The distribution packages (python3-pyqt5,
# python3-pyside6...) are built for that interpreter and the venv sees them through
# --system-site-packages; another python3 found first in PATH (Homebrew/Linuxbrew, pyenv,
# conda) would hide them and has no access to the distribution's libGL either.
select_python() {
    local found resolved
    if [[ -n "${PYTHON_OPT}" ]]; then
        PYTHON="${PYTHON_OPT}"
    elif [[ -n "${SYSTRAIL_PYTHON:-}" ]]; then
        PYTHON="${SYSTRAIL_PYTHON}"
    elif [[ -x /usr/bin/python3 ]]; then
        PYTHON="/usr/bin/python3"
    else
        found="$(command -v python3 || true)"
        resolved="$(readlink -f -- "${found:-/nonexistent}" 2>/dev/null || true)"
        PYTHON="${found:-python3}"
        if [[ -n "${found}" && "${resolved}" != /usr/* ]]; then
            warn "$(t "{python} is not the distribution's interpreter: the Qt packages of the distribution may be invisible (use --python to choose another one)" python="${found}")"
        fi
    fi
}

check_python() {
    if [[ "${PYTHON}" == */* && ! -x "${PYTHON}" ]] || ! have "${PYTHON}"; then
        [[ "${DRY_RUN}" == 1 ]] && { warn "$(t "{python} not found (it would be installed by the package step)" python="${PYTHON}")"; return 0; }
        die "$(t "{python} is not installed; re-run without --no-packages or install it first" python="${PYTHON}")"
    fi
    if ! "${PYTHON}" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)'; then
        die "$(t "Python >= 3.9 is required (found {version})" version="$("${PYTHON}" -V 2>&1)")"
    fi
    debug "$("${PYTHON}" -V 2>&1)"
}

# qt_available - true when a Qt binding really works in the virtual environment: QtGui and
# QtWidgets import and a QApplication can be created (offscreen). Importing the top-level
# package alone succeeds even when QtGui cannot load its system libraries (libGL, xkbcommon).
qt_available() {
    QT_QPA_PLATFORM=offscreen "$(venv_python)" -c \
        'from systrail.ui.qt import QtGui, QtWidgets; app = QtWidgets.QApplication([])' >/dev/null 2>&1
}

# venv_matches_python - true when the existing virtual environment was built from PYTHON
# (pyvenv.cfg "home" is the directory of the base interpreter).
venv_matches_python() {
    local cfg="${VENV_DIR}/pyvenv.cfg" home wanted
    [[ -r "${cfg}" ]] || return 1
    home="$(awk -F' = ' '$1 == "home" {print $2}' "${cfg}")"
    wanted="$(dirname -- "$(command -v "${PYTHON}" 2>/dev/null || printf '%s' "${PYTHON}")")"
    [[ -n "${home}" && "${home}" == "${wanted}" ]]
}

# project_version - version declared in pyproject.toml.
project_version() {
    awk -F'"' '/^version *=/ {print $2; exit}' "${SOURCE_DIR}/pyproject.toml" 2>/dev/null
}

# verify_installation - the package really imports from the virtual environment with the
# expected version. Old pip/setuptools (no PEP 621 support) build a package named "UNKNOWN"
# that installs "successfully" without any module: this catches it.
verify_installation() {
    local expected found
    if [[ "${DRY_RUN}" == 1 ]]; then
        printf '[dry-run] verify that %s imports systrail and systrail.cli (version %s)\n' \
            "$(venv_python)" "$(project_version)"
        return 0
    fi
    expected="$(project_version)"
    if ! found="$("$(venv_python)" -c 'import systrail, systrail.cli; print(systrail.__version__)' 2>/dev/null)"; then
        die "$(t "SysTrail was not installed correctly: 'import systrail' fails in {venv}. Upgrade pip and setuptools (>= 61) in it and run the installer again." venv="${VENV_DIR}")"
    fi
    if [[ -n "${expected}" && "${found}" != "${expected}" ]]; then
        die "$(t "installed SysTrail version {found} does not match the sources ({expected})" found="${found}" expected="${expected}")"
    fi
    success "$(t "systrail {version} imports from the virtual environment" version="${found}")"
}

# qt_help - explain how to fix a binding that does not load.
qt_help() {
    note "$(t "Qt needs system libraries such as libGL and libxkbcommon:")"
    note "  Debian/Ubuntu/Mint: sudo apt install libgl1 libxkbcommon0 libegl1"
    note "  Fedora/RHEL: sudo dnf install mesa-libGL libxkbcommon mesa-libEGL"
    note "$(t "or install the distribution binding (python3-pyqt5 / python3-pyside6) and use --python /usr/bin/python3.")"
}

step_application() {
    section "$(t "Application")"
    check_python
    if [[ "${DRY_RUN}" == 1 || ! -x "$(venv_python)" ]]; then
        info "$(t "creating the virtual environment {path} with {python}" path="${VENV_DIR}" python="${PYTHON}")"
        fs_run mkdir -p "${APPDIR}"
        fs_run "${PYTHON}" -m venv --system-site-packages "${VENV_DIR}"
    elif ! venv_matches_python; then
        warn "$(t "the virtual environment {path} was built with another interpreter; rebuilding it with {python}" path="${VENV_DIR}" python="${PYTHON}")"
        fs_run rm -rf "${VENV_DIR}"
        fs_run "${PYTHON}" -m venv --system-site-packages "${VENV_DIR}"
    else
        info "$(t "reusing the virtual environment {path}" path="${VENV_DIR}")"
    fi
    manifest_add venv "${VENV_DIR}"

    # The system pip/setuptools may predate PEP 621 (Ubuntu 22.04: pip 22.0, setuptools 59).
    venv_pip install --upgrade pip "setuptools>=61" wheel \
        || warn "$(t "could not upgrade pip and setuptools (offline?); continuing with the current ones")"

    info "$(t "installing SysTrail from {path}" path="${SOURCE_DIR}")"
    if ! venv_pip install --upgrade "${SOURCE_DIR}"; then
        warn "$(t "isolated build failed (offline?); retrying with the system setuptools")"
        venv_pip install --upgrade --no-build-isolation "${SOURCE_DIR}" \
            || die "$(t "pip could not install SysTrail; see the messages above")"
    fi
    verify_installation

    if [[ "${DRY_RUN}" == 1 ]]; then
        printf '[dry-run] verify that a Qt binding (PySide6, PyQt6 or PyQt5) loads QtGui and QtWidgets\n'
        if [[ "${QT_PIP_FALLBACK}" == 1 ]]; then
            venv_pip install "PySide6-Essentials>=6.4"
        fi
    elif [[ "${QT_PIP_FALLBACK}" == 1 ]] || ! qt_available; then
        warn "$(t "no working Qt binding in the virtual environment")"
        if ask_yes_no "$(t "Install PySide6-Essentials from PyPI into the virtual environment (~120 MB)?")" y; then
            venv_pip install "PySide6-Essentials>=6.4" || warn "$(t "pip could not install PySide6-Essentials")"
        fi
        if qt_available; then
            success "$(t "Qt binding available")"
        else
            error "$(t "still no working Qt binding: the tray will not start (CLI commands still work)")"
            qt_help
            NOTES+=("$(t "No working Qt binding: install the system libraries listed above, then run the installer again.")")
        fi
    else
        success "$(t "Qt binding available")"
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
        *) NOTES+=("$(t "{bindir} is not in your PATH: add 'export PATH=\"{bindir}:\$PATH\"' to ~/.profile." bindir="${BINDIR}")") ;;
    esac
    success "$(t "SysTrail installed: {bindir}/systrail" bindir="${BINDIR}")"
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
        warn "$(t "gnome-shell not found: GNOME extension skipped")"
        return 0
    fi
    if ((major < 40)); then
        warn "$(t "GNOME Shell {major} is too old for the SysTrail extension (40 or later required)" major="${major}")"
        return 0
    fi
    if ((major >= 45)); then
        src="$(find_applet "gnome/${GNOME_UUID}" "${GNOME_UUID}" "gnome-shell/${GNOME_UUID}")" || src=""
        info "$(t "GNOME Shell {major}: ES module extension (GNOME 45 and later)" major="${major}")"
        if [[ -n "${src}" ]]; then
            declared="$(gnome_ext_max_version "${src}")"
            if ((declared > 0 && major > declared)); then
                warn "$(t "GNOME Shell {major} is newer than the versions declared by the SysTrail extension (up to {declared}); GNOME may refuse to load it until metadata.json lists {major}" major="${major}" declared="${declared}")"
            fi
        fi
    else
        src="$(find_applet "gnome/legacy/${GNOME_UUID}" "legacy/${GNOME_UUID}" "gnome-shell/legacy/${GNOME_UUID}")" || src=""
        info "$(t "GNOME Shell {major}: legacy extension (GNOME 40-44)" major="${major}")"
    fi
    if [[ -z "${src}" ]]; then
        warn "$(t "GNOME extension sources not found under {path}; skipped" path="${APPLETS_DIR}")"
        return 0
    fi
    dest="${DATADIR}/gnome-shell/extensions/${GNOME_UUID}"
    fs_run rm -rf "${dest}"
    fs_run mkdir -p "$(dirname -- "${dest}")"
    fs_run cp -R "${src}" "${dest}"
    manifest_add gnome-ext "${GNOME_UUID}"
    manifest_add dir "${dest}"
    gnome_enable "${GNOME_UUID}" || warn "$(t "could not enable {uuid}; enable it in the Extensions app" uuid="${GNOME_UUID}")"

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
    # Loading it into the running shell is done (or explained) by the start step.
    GNOME_EXT_INSTALLED=1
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
        warn "$(t "Plasma {major} detected: the SysTrail Plasma widget requires Plasma 6; widget skipped (the tray icons work on Plasma 5)" major="${major}")"
        return 0
    fi
    if have kpackagetool6; then tool=kpackagetool6
    elif [[ "${DRY_RUN}" == 1 ]]; then tool=kpackagetool6
    else
        warn "$(t "kpackagetool6 not found: Plasma widget skipped (the tray icons still work)")"
        return 0
    fi
    src="$(find_applet "kde/${PLASMOID_ID}" "plasma/${PLASMOID_ID}" "plasmoid/${PLASMOID_ID}" "${PLASMOID_ID}")" || {
        warn "$(t "Plasma widget sources not found under {path}; skipped" path="${APPLETS_DIR}")"
        return 0
    }
    [[ "${SYSTEM_MODE}" == 1 ]] && scope=(--global)
    if [[ "${DRY_RUN}" != 1 ]] && "${tool}" "${scope[@]}" --type Plasma/Applet --show "${PLASMOID_ID}" >/dev/null 2>&1; then
        action="--upgrade"
    fi
    fs_run "${tool}" "${scope[@]}" --type Plasma/Applet "${action}" "${src}" \
        || { warn "$(t "{tool} failed; Plasma widget not installed" tool="${tool}")"; return 0; }
    manifest_add plasmoid "${PLASMOID_ID}"
    NOTES+=("$(t "KDE Plasma: right-click the panel > Add Widgets... > 'SysTrail' to add the widget.")")
}

install_xfce_applet() {
    local src
    src="$(find_applet "xfce/systrail-genmon" "systrail-genmon")" || {
        warn "$(t "XFCE genmon script not found under {path}; skipped" path="${APPLETS_DIR}")"
        return 0
    }
    fs_run install -D -m 0755 "${src}" "${BINDIR}/systrail-genmon"
    manifest_add file "${BINDIR}/systrail-genmon"
    NOTES+=("$(t "XFCE: right-click the panel > Panel > Add New Items... > Generic Monitor, then set")")
    NOTES+=("  $(t "Command to '{command}', label off, period 2 s." command="${BINDIR}/systrail-genmon")")
}

step_applet() {
    section "$(t "Desktop integration ({desktop})" desktop="${DESKTOP}")"
    if [[ "${DO_APPLET}" == 0 ]]; then
        info "$(t "skipped (--no-applet)")"
        return 0
    fi
    case "${DESKTOP}" in
        gnome|kde|xfce)
            if ! ask_yes_no "$(t "Install the SysTrail {desktop} panel applet?" desktop="${DESKTOP^^}")" y; then
                info "$(t "applet skipped")"
                return 0
            fi
            ;;
    esac
    case "${DESKTOP}" in
        gnome) install_gnome_applet ;;
        kde) install_kde_applet ;;
        xfce) install_xfce_applet ;;
        lxde) info "$(t "LXDE: the lxpanel system tray shows the SysTrail icons natively; nothing to install")" ;;
        *) info "$(t "desktop '{desktop}': no applet; SysTrail needs a StatusNotifier or XEmbed system tray" desktop="${DESKTOP}")" ;;
    esac
}

# --- step 5: optional voices -----------------------------------------------------------------------

install_piper() {
    local lang="${VOICE_LANGUAGE:-${UI_LANGUAGE}}" spec name base model config size sha url
    spec="$(piper_voice_for "${lang}")"
    if [[ -z "${spec}" ]]; then
        warn "$(t "Piper has no voice for '{lang}'; alerts will use Kokoro or espeak-ng" lang="${lang}")"
        return 0
    fi
    name="$(piper_voice_name "${spec}")"
    base="${VOICES_DIR}/piper"
    model="${base}/${name}.onnx"
    config="${model}.json"
    url="$(piper_voice_url "${spec}" onnx)"
    if [[ "${DRY_RUN}" != 1 ]]; then
        size="$(remote_size "${url}")"
        info "$(t "Piper voice {name} ({size}) from huggingface.co/rhasspy/piper-voices" name="${name}" size="$(human_size "${size}")")"
    else
        info "$(t "Piper voice {name} from huggingface.co/rhasspy/piper-voices" name="${name}")"
    fi
    venv_pip install "piper-tts>=1.2" || { warn "$(t "pip could not install piper-tts")"; return 0; }
    sha=""
    [[ "${DRY_RUN}" == 1 ]] || sha="$(remote_sha256 "${url}")"
    if ! download_file "${url}" "${model}" "${sha}" \
        || ! download_file "$(piper_voice_url "${spec}" onnx.json)" "${config}"; then
        warn "$(t "Piper voice download failed; skipped")"
        return 0
    fi
    if [[ "${DRY_RUN}" != 1 ]] && ! validate_json "${config}"; then
        warn "$(t "invalid voice configuration {config}; voice removed" config="${config}")"
        rm -f -- "${model}" "${config}"
        return 0
    fi
    manifest_add dir "${VOICES_DIR}"
    PIPER_MODEL_PATH="${model}"
    success "$(t "Piper voice installed: {model}" model="${model}")"
}

install_kokoro() {
    local file base="${VOICES_DIR}/kokoro"
    venv_pip install "kokoro-onnx>=0.4" "soundfile>=0.12" || { warn "$(t "pip could not install kokoro-onnx")"; return 0; }
    for file in "${KOKORO_FILES[@]}"; do
        if [[ "${DRY_RUN}" != 1 && -s "${base}/${file}" ]]; then
            info "$(t "{file} already downloaded" file="${file}")"
            continue
        fi
        download_file "${KOKORO_BASE_URL}/${file}" "${base}/${file}" \
            || { warn "$(t "Kokoro download failed; skipped")"; return 0; }
    done
    manifest_add dir "${VOICES_DIR}"
    KOKORO_MODEL_PATH="${base}/kokoro-v1.0.onnx"
    KOKORO_VOICES_PATH="${base}/voices-v1.0.bin"
    success "$(t "Kokoro installed: {base}" base="${base}")"
}

# voice_engine_info LANG - localized description of what will speak LANG: the Piper voice
# downloaded for it, else Kokoro, else espeak-ng (see tts_engine_for).
voice_engine_info() {
    local engine
    if [[ "${DO_VOICES}" == 0 ]]; then
        t "espeak-ng (neural voices skipped with --no-voices)"
        return
    fi
    engine="$(tts_engine_for "$1")"
    case "${engine}" in
        piper:*) t "Piper voice {voice}" voice="${engine#piper:}" ;;
        kokoro:*) t "Kokoro voice {voice} (espeak-ng if Kokoro is not installed)" voice="${engine#kokoro:}" ;;
        *) t "espeak-ng (no Piper or Kokoro voice for this language)" ;;
    esac
}

# voice_language_arg - value saved as voice.language by the wizard: "auto" (follow the
# interface language) when the spoken language is the interface language and was not forced
# with --voice-language, else the language code.
voice_language_arg() {
    if [[ "${VOICE_LANGUAGE}" == "${UI_LANGUAGE}" && "${VOICE_LANGUAGE_EXPLICIT}" == 0 ]]; then
        printf 'auto'
    else
        printf '%s' "${VOICE_LANGUAGE}"
    fi
}

# step_voice_language - confirm the language of the spoken alerts before any download (asked
# even without neural voices: espeak-ng and Kokoro speak a language too). The interface
# language is proposed; refusing shows the language menu, then the new choice is confirmed.
step_voice_language() {
    section "$(t "Spoken alerts language")"
    local candidate="${UI_LANGUAGE}" attempt
    if [[ -n "${VOICE_LANGUAGE_OPT}" ]]; then
        candidate="${VOICE_LANGUAGE_OPT}"
        [[ "${candidate}" != auto ]] || candidate="${UI_LANGUAGE}"
        VOICE_LANGUAGE_EXPLICIT=1
    elif prompts_enabled; then
        for ((attempt = 0; attempt < MAX_ATTEMPTS; attempt++)); do
            info "$(t "Spoken alerts in {language}: {engine}" language="$(language_label "${candidate}")" engine="$(voice_engine_info "${candidate}")")"
            if ask_yes_no "$(t "Use {language} for spoken alerts?" language="${LANGUAGE_NAMES[${candidate}]}")" y; then
                VOICE_LANGUAGE="${candidate}"
                return 0
            fi
            choose_language "$(t "Voice language [{language}]:" language="${LANGUAGE_NAMES[${candidate}]}")" "${candidate}"
            candidate="${CHOSEN_LANGUAGE}"
        done
        warn "$(t "Too many invalid answers")"
    fi
    VOICE_LANGUAGE="${candidate}"
    info "$(t "Spoken alerts in {language}: {engine}" language="$(language_label "${candidate}")" engine="$(voice_engine_info "${candidate}")")"
}

step_voices() {
    step_voice_language
    section "$(t "Neural text-to-speech voices (optional)")"
    if [[ "${DO_VOICES}" == 0 ]]; then
        info "$(t "skipped (--no-voices); espeak-ng remains available for spoken alerts")"
        return 0
    fi
    local spec
    spec="$(piper_voice_for "${VOICE_LANGUAGE}")"
    if [[ "${WANT_PIPER}" == yes ]]; then
        install_piper
    elif [[ -z "${spec}" ]]; then
        info "$(t "Piper has no voice for {language}: Piper is not offered" language="$(language_label "${VOICE_LANGUAGE}")")"
    elif ask_yes_no "$(t "Install Piper TTS and the {voice} voice (~65 MB download)?" voice="$(piper_voice_name "${spec}")")" y; then
        install_piper
    fi
    if [[ "${WANT_KOKORO}" == yes ]] || ask_yes_no "$(t "Install Kokoro TTS (~{size} download)?" size="${KOKORO_APPROX_SIZE}")" n; then
        install_kokoro
    fi
}

# --- step 6: setup wizard --------------------------------------------------------------------------

step_wizard() {
    section "$(t "Setup wizard")"
    local -a args=()
    if [[ "${NON_INTERACTIVE}" == 1 || ! -t 0 ]]; then
        args+=(--non-interactive)
    fi
    [[ -n "${WIZ_METRICS}" ]] && args+=(--metrics "${WIZ_METRICS}")
    [[ -n "${WIZ_COLORS}" ]] && args+=(--colors "${WIZ_COLORS}")
    # A language chosen here is passed on so that the wizard does not ask it again; a detected
    # default is not, so that the configuration keeps following the system locale ("auto").
    [[ "${LANGUAGE_SOURCE}" != detected ]] && args+=(--language "${INSTALL_LANGUAGE}")
    args+=(--voice-language "$(voice_language_arg)")
    [[ -n "${PIPER_MODEL_PATH}" ]] && args+=(--piper-model "${PIPER_MODEL_PATH}")
    [[ -n "${KOKORO_MODEL_PATH}" ]] && args+=(--kokoro-model "${KOKORO_MODEL_PATH}" --kokoro-voices "${KOKORO_VOICES_PATH}")
    manifest_add config "${CONFIG_DIR}"
    # The wizard writes the user configuration: it always runs as the user, even in system mode.
    if ! run "$(venv_python)" -m systrail.wizard "${args[@]}"; then
        warn "$(t "the setup wizard did not complete; run 'systrail wizard' later")"
    fi
}

# --- step 7: autostart -----------------------------------------------------------------------------

step_autostart() {
    section "$(t "Autostart")"
    local enable=0
    case "${AUTOSTART}" in
        yes) enable=1 ;;
        no) enable=0 ;;
        *) if ask_yes_no "$(t "Start SysTrail automatically when you log in?")" y; then enable=1; fi ;;
    esac
    if [[ "${enable}" == 0 ]]; then
        info "$(t "autostart not configured (re-run the installer with --autostart to enable it)")"
        return 0
    fi
    if [[ "${USE_SYSTEMD}" == 1 ]]; then
        install_user_content "$(render_string "${SOURCE_DIR}/packaging/systrail.service.in" "BINDIR=${BINDIR}")" \
            "${SYSTEMD_UNIT}"
        manifest_add systemd-unit "${SYSTEMD_UNIT}"
        run systemctl --user daemon-reload || warn "$(t "systemctl --user daemon-reload failed")"
        run systemctl --user enable systrail.service || warn "$(t "could not enable systrail.service")"
        success "$(t "systemd user unit enabled: {path}" path="${SYSTEMD_UNIT}")"
    else
        install_user_content "$(render_string "${SOURCE_DIR}/packaging/systrail-autostart.desktop.in" "BINDIR=${BINDIR}")" \
            "${AUTOSTART_FILE}"
        manifest_add autostart "${AUTOSTART_FILE}"
        success "$(t "autostart entry created: {path}" path="${AUTOSTART_FILE}")"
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

# rapl_group_effective - true when the current session already has the SysTrail group (the
# membership added by usermod only applies to processes started after the next login).
rapl_group_effective() {
    id -nG 2>/dev/null | tr ' ' '\n' | grep -qxF -- "${SYSTRAIL_GROUP}"
}

# gnome_ext_loaded UUID - true when the running GNOME Shell knows the extension and reports it
# ENABLED (GNOME 40-44) or ACTIVE (GNOME 45+).
gnome_ext_loaded() {
    have gnome-extensions || return 1
    gnome-extensions info "$1" 2>/dev/null | grep -qiE '^[[:space:]]*State:[[:space:]]*(ENABLED|ACTIVE)'
}

# gnome_shell_ready - true when GNOME Shell answers on the session bus.
gnome_shell_ready() {
    have gdbus || return 1
    gdbus call --session --dest org.gnome.Shell --object-path /org/gnome/Shell \
        --method org.freedesktop.DBus.Peer.Ping >/dev/null 2>&1
}

# reload_gnome_shell - replace the running GNOME Shell (X11 only: windows stay open), wait for
# the new instance on D-Bus, then enable the SysTrail and AppIndicator extensions and check that
# SysTrail's is loaded. Return 1 on any failure (the caller falls back to a note).
reload_gnome_shell() {
    local timeout="${SYSTRAIL_GNOME_RELOAD_TIMEOUT:-15}" waited=0 uuid
    info "$(t "Reloading GNOME Shell to load the extension (X11, windows stay open)…")"
    if [[ "${DRY_RUN}" == 1 ]]; then
        printf '[dry-run] setsid gnome-shell --replace >/dev/null 2>&1 </dev/null &\n'
        printf '[dry-run] wait for org.gnome.Shell on the session bus (up to %s s)\n' "${timeout}"
        run gnome-extensions enable "${GNOME_UUID}"
        for uuid in "${APPINDICATOR_UUIDS[@]}"; do
            run gnome-extensions enable "${uuid}"
            break
        done
        return 0
    fi
    have gnome-shell && have setsid && have gnome-extensions || return 1
    setsid gnome-shell --replace >/dev/null 2>&1 </dev/null &
    disown || true
    sleep 2                          # let the old instance hand over before probing the bus
    until gnome_shell_ready && gnome-extensions info "${GNOME_UUID}" >/dev/null 2>&1; do
        ((waited >= timeout)) && return 1
        sleep 1
        waited=$((waited + 1))
    done
    gnome-extensions enable "${GNOME_UUID}" 2>/dev/null || true
    for uuid in "${APPINDICATOR_UUIDS[@]}"; do
        if gnome_ext_present "${uuid}" && ! gnome_ext_enabled "${uuid}"; then
            gnome-extensions enable "${uuid}" 2>/dev/null || true
        fi
    done
    for ((waited = 0; waited < 5; waited++)); do
        gnome_ext_loaded "${GNOME_UUID}" && return 0
        sleep 1
    done
    return 1
}

# gnome_note - why and how to load the extension by hand.
gnome_note() {
    if [[ "${SESSION}" == wayland ]]; then
        NOTES+=("$(t "GNOME on Wayland: log out and back in to load the SysTrail extension.")")
    else
        NOTES+=("$(t "GNOME on X11: press Alt+F2, type 'r' and Enter (or log out) to load the extension.")")
    fi
}

# load_gnome_extension - make the extension installed by this run live: nothing to do when the
# shell already runs it; on X11 reload the shell; on Wayland (a reload would end the session)
# only explain that a new login is needed.
load_gnome_extension() {
    [[ "${GNOME_EXT_INSTALLED}" == 1 ]] || return 0
    if gnome_ext_loaded "${GNOME_UUID}"; then
        info "$(t "the SysTrail GNOME extension is already active")"
        return 0
    fi
    if [[ "${SESSION}" != x11 || -z "${DISPLAY:-}" ]]; then
        gnome_note
        return 0
    fi
    if reload_gnome_shell; then
        [[ "${DRY_RUN}" == 1 ]] || success "$(t "GNOME Shell reloaded: the SysTrail extension is active")"
        return 0
    fi
    warn "$(t "could not reload GNOME Shell automatically")"
    gnome_note
}

# rapl_note - the RAPL group only applies to programs started after the next login.
rapl_note() {
    NOTES+=("$(t "RAPL: the '{group}' group membership takes effect at your next login (restart SysTrail then to read the CPU power)." group="${SYSTRAIL_GROUP}")")
}

# pending_notes - notes for what the start step did not load (start declined or impossible).
pending_notes() {
    if [[ "${RAPL_GROUP_ADDED}" == 1 ]] && ! rapl_group_effective; then
        rapl_note
    fi
    if [[ "${GNOME_EXT_INSTALLED}" == 1 ]]; then
        gnome_note
    fi
}

# start_command - the detached start command line, for sh -c (used through sg).
start_command() {
    printf 'setsid -f %q run >>%q 2>&1 </dev/null' "${BINDIR}/systrail" "${LOG_FILE}"
}

# launch_systrail - start the tray detached; through `sg GROUP` when the RAPL group was just
# granted, so that the energy counters are readable without a new login.
launch_systrail() {
    local use_sg=0
    if [[ "${RAPL_GROUP_ADDED}" == 1 ]] && ! rapl_group_effective; then
        if have sg; then
            use_sg=1
        else
            rapl_note
        fi
    fi
    if [[ "${DRY_RUN}" == 1 ]]; then
        if [[ "${use_sg}" == 1 ]]; then
            info "$(t "starting SysTrail with the '{group}' group active, so that the RAPL counters are readable now" group="${SYSTRAIL_GROUP}")"
            printf '[dry-run] sg %s -c %q\n' "${SYSTRAIL_GROUP}" "$(start_command)"
        else
            printf '[dry-run] setsid -f %s run >>%s 2>&1 </dev/null\n' "${BINDIR}/systrail" "${LOG_FILE}"
        fi
        printf '[dry-run] check that SysTrail still runs after %s s\n' "${SYSTRAIL_START_CHECK_DELAY:-3}"
        return 0
    fi
    if [[ "${use_sg}" == 1 ]]; then
        info "$(t "starting SysTrail with the '{group}' group active, so that the RAPL counters are readable now" group="${SYSTRAIL_GROUP}")"
        if sg "${SYSTRAIL_GROUP}" -c "$(start_command)"; then
            NOTES+=("$(t "RAPL: other programs get the '{group}' group at your next login." group="${SYSTRAIL_GROUP}")")
            check_started
            return 0
        fi
        warn "$(t "sg failed; starting SysTrail without the new group")"
        rapl_note
    fi
    if have setsid; then
        setsid -f "${BINDIR}/systrail" run >>"${LOG_FILE}" 2>&1 </dev/null
    else
        nohup "${BINDIR}/systrail" run >>"${LOG_FILE}" 2>&1 </dev/null &
        disown || true
    fi
    check_started
}

# check_started - after a short delay, verify that the tray process is alive; otherwise show
# the end of its log and how to investigate.
check_started() {
    local pattern
    sleep "${SYSTRAIL_START_CHECK_DELAY:-3}"
    pattern="$(printf '%s' "${VENV_DIR}/bin/" | sed -e 's/[][\.*^$+?(){}|]/\\&/g')"
    if pgrep -f -- "${pattern}(python[0-9.]* .*systrail|systrail) run" >/dev/null 2>&1 \
        || pgrep -f -- "${BINDIR}/systrail run" >/dev/null 2>&1; then
        success "$(t "SysTrail started (log: {log})" log="${LOG_FILE}")"
        return 0
    fi
    error "$(t "SysTrail exited right after starting; end of {log}:" log="${LOG_FILE}")"
    tail -n 15 -- "${LOG_FILE}" 2>/dev/null | sed 's/^/     /' >&2 || true
    note "$(t "Run '{command}' in a terminal to see the error, or 'systrail doctor' for a diagnosis." command="${BINDIR}/systrail run")"
}

step_start() {
    section "$(t "Start")"
    local start=0
    case "${START_NOW}" in
        yes) start=1 ;;
        no) start=0 ;;
        *) if ask_yes_no "$(t "Start SysTrail now?")" y; then start=1; fi ;;
    esac
    if [[ "${start}" == 0 ]]; then
        info "$(t "start it later from the application menu or with: {bindir}/systrail run" bindir="${BINDIR}")"
        pending_notes
        return 0
    fi
    if ! has_graphical_session; then
        warn "$(t "no graphical session (DISPLAY and WAYLAND_DISPLAY are unset); start it later with 'systrail run'")"
        pending_notes
        return 0
    fi
    # The shell first: the tray icons then register with the fresh AppIndicator host.
    load_gnome_extension
    run mkdir -p "${STATE_DIR}"
    manifest_add dir "${STATE_DIR}"
    launch_systrail
}

# print_language_summary - the two language choices, at the end of the installation.
print_language_summary() {
    local ui
    ui="$(language_label "${UI_LANGUAGE}")"
    [[ "${LANGUAGE_SOURCE}" != detected ]] || ui="${ui} - $(t "follows the system locale")"
    field "$(t "Interface language")" "${ui}"
    field "$(t "Voice language")" "$(language_label "${VOICE_LANGUAGE}") - $(voice_engine_info "${VOICE_LANGUAGE}")"
}

# --- main ------------------------------------------------------------------------------------------

main() {
    parse_args "$@"
    if [[ "$(id -u)" == 0 && "${SYSTEM_MODE}" == 0 && -z "${PREFIX}" ]]; then
        die "$(t "do not run the installer as root: it installs for the current user (use --system for a system-wide install)")"
    fi
    step_language
    detect_platform
    setup_paths
    select_python
    print_summary
    if [[ "${DRY_RUN}" != 1 && "${ASSUME_YES}" != 1 ]] && ! ask_yes_no "$(t "Continue with the installation?")" y; then
        info "$(t "nothing changed")"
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

    section "$(t "Done")"
    success "$(t "SysTrail {version} is installed" version="${SYSTRAIL_VERSION}")"
    note "$(t "Manifest: {manifest} (used by ./uninstall.sh)" manifest="${MANIFEST_PATH}")"
    print_language_summary
    local line
    for line in "${NOTES[@]}"; do
        note "${line}"
    done
}

# Run only when executed: tests source the script to call its functions with stub commands.
if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    main "$@"
fi
