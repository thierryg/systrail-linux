# shellcheck shell=bash disable=SC2034  # globals are consumed by the sourcing scripts
# -----------------------------------------------------------------------------------------------
# SysTrail - shared shell library for install.sh and uninstall.sh.
#
# Provides: terminal output helpers (colored only on a TTY), a dry-run aware command executor,
# interactive yes/no prompts honoring --yes, platform detection (distribution, desktop
# environment, display server) and the install manifest primitives.
#
# This file is sourced, never executed. It expects the caller to have enabled
# `set -Eeuo pipefail` and defines no traps itself (the caller owns error handling).
#
# Global variables read (set by the caller, all optional):
#   DRY_RUN      1 = print actions instead of executing them
#   ASSUME_YES   1 = answer every question with its default (unattended mode)
#   VERBOSE      1 = print debug messages
#   SYSTRAIL_OS_RELEASE / SYSTRAIL_ROOT   test overrides for the os-release file
#
# SPDX-License-Identifier: MIT
# -----------------------------------------------------------------------------------------------

# Guard against double sourcing.
if [[ -n "${_SYSTRAIL_COMMON_SH:-}" ]]; then
    return 0
fi
_SYSTRAIL_COMMON_SH=1

: "${DRY_RUN:=0}"
: "${ASSUME_YES:=0}"
: "${VERBOSE:=0}"

# Supported distribution identifiers (normalized). Order matters for the documentation only.
SUPPORTED_DISTROS=(debian ubuntu linuxmint fedora rhel gentoo)

# --- output ------------------------------------------------------------------------------------

# Initialize the color escape sequences only when stdout is a terminal and NO_COLOR is unset,
# so logs and test captures never contain escape codes.
init_colors() {
    if [[ -t 1 && -z "${NO_COLOR:-}" && "${TERM:-dumb}" != "dumb" ]]; then
        C_RESET=$'\033[0m'; C_BOLD=$'\033[1m'; C_RED=$'\033[31m'; C_GREEN=$'\033[32m'
        C_YELLOW=$'\033[33m'; C_BLUE=$'\033[34m'; C_DIM=$'\033[2m'
    else
        C_RESET=""; C_BOLD=""; C_RED=""; C_GREEN=""; C_YELLOW=""; C_BLUE=""; C_DIM=""
    fi
}
init_colors

info()    { printf '%s==>%s %s\n' "${C_BLUE}${C_BOLD}" "${C_RESET}" "$*"; }
success() { printf '%s OK%s %s\n' "${C_GREEN}${C_BOLD}" "${C_RESET}" "$*"; }
warn()    { printf '%sWARN%s %s\n' "${C_YELLOW}${C_BOLD}" "${C_RESET}" "$*" >&2; }
error()   { printf '%sERROR%s %s\n' "${C_RED}${C_BOLD}" "${C_RESET}" "$*" >&2; }
debug()   { if [[ "${VERBOSE}" == 1 ]]; then printf '%s  .. %s%s\n' "${C_DIM}" "$*" "${C_RESET}"; fi; }
note()    { printf '     %s\n' "$*"; }

# die MESSAGE [EXIT_CODE] - print an error and exit (default status 1).
die() {
    error "$1"
    exit "${2:-1}"
}

# section TITLE - print a visual separator between installation phases.
section() {
    printf '\n%s--- %s ---%s\n' "${C_BOLD}" "$*" "${C_RESET}"
}

# --- command execution ---------------------------------------------------------------------------

# quote_cmd ARGS... - render a command line with shell quoting, for display only.
quote_cmd() {
    local out="" arg
    for arg in "$@"; do
        if [[ "${arg}" =~ ^[A-Za-z0-9_./:=@%+,-]+$ ]]; then
            out+="${arg} "
        else
            out+="$(printf '%q' "${arg}") "
        fi
    done
    printf '%s' "${out% }"
}

# run CMD ARGS... - execute a command, or only print it in dry-run mode.
# Every state-changing action of the scripts goes through this function (or one of the
# helpers below that use it), which is what makes --dry-run trustworthy.
run() {
    if [[ "${DRY_RUN}" == 1 ]]; then
        printf '[dry-run] %s\n' "$(quote_cmd "$@")"
        return 0
    fi
    debug "run: $(quote_cmd "$@")"
    "$@"
}

# run_quiet CMD ARGS... - like run, but discard output unless verbose.
run_quiet() {
    if [[ "${DRY_RUN}" == 1 || "${VERBOSE}" == 1 ]]; then
        run "$@"
    else
        "$@" >/dev/null 2>&1
    fi
}

# have CMD - true when CMD is an executable on PATH.
have() {
    command -v "$1" >/dev/null 2>&1
}

# as_root CMD ARGS... - run a command as root: directly when already root, through sudo
# otherwise. In dry-run mode the sudo prefix is shown but never executed.
as_root() {
    if [[ "$(id -u)" == 0 ]]; then
        run "$@"
    else
        if [[ "${DRY_RUN}" != 1 ]] && ! have sudo; then
            die "root privileges are required for '$1' but sudo is not installed"
        fi
        run sudo "$@"
    fi
}

# write_file PATH CONTENT - write CONTENT to PATH (creating parent directories); dry-run aware.
write_file() {
    local path="$1" content="$2"
    if [[ "${DRY_RUN}" == 1 ]]; then
        printf '[dry-run] write %s\n' "${path}"
        return 0
    fi
    mkdir -p -- "$(dirname -- "${path}")"
    printf '%s' "${content}" >"${path}"
}

# render_template SRC DEST KEY=VALUE... - copy a template replacing every @KEY@ token.
# Uses bash parameter expansion (not sed) so that values containing '/', '&' or '|' are safe.
render_template() {
    local src="$1" dest="$2" content pair key value
    shift 2
    [[ -r "${src}" ]] || die "template not found: ${src}"
    content="$(<"${src}")"$'\n'
    for pair in "$@"; do
        key="${pair%%=*}"
        value="${pair#*=}"
        content="${content//@${key}@/${value}}"
    done
    write_file "${dest}" "${content}"
}

# --- prompts -----------------------------------------------------------------------------------

# ask_yes_no QUESTION DEFAULT(y|n) - return 0 for yes, 1 for no.
# With ASSUME_YES=1, or without a terminal on stdin, the default is returned without asking,
# so unattended runs (CI, tests, pipes) never block.
ask_yes_no() {
    local question="$1" default="${2:-y}" hint answer
    if [[ "${default}" == y ]]; then hint="[Y/n]"; else hint="[y/N]"; fi
    if [[ "${ASSUME_YES}" == 1 || ! -t 0 ]]; then
        printf '%s %s %s\n' "${question}" "${hint}" "$([[ "${default}" == y ]] && echo yes || echo no)"
        [[ "${default}" == y ]]
        return
    fi
    while true; do
        read -r -p "${question} ${hint} " answer || answer=""
        answer="${answer,,}"
        case "${answer}" in
            "") [[ "${default}" == y ]]; return ;;
            y|yes|o|oui|j|ja|s|si|sí|sim) return 0 ;;
            n|no|non|nein|nee|nao|não) return 1 ;;
            *) echo "Please answer yes or no." ;;
        esac
    done
}

# --- platform detection ---------------------------------------------------------------------------

# os_release_file - path of the os-release file to read (test overrides first).
os_release_file() {
    if [[ -n "${SYSTRAIL_OS_RELEASE:-}" ]]; then
        printf '%s' "${SYSTRAIL_OS_RELEASE}"
    elif [[ -r "${SYSTRAIL_ROOT:-}/etc/os-release" ]]; then
        printf '%s' "${SYSTRAIL_ROOT:-}/etc/os-release"
    else
        printf '%s' "${SYSTRAIL_ROOT:-}/usr/lib/os-release"
    fi
}

# os_release_get FILE KEY - print the unquoted value of KEY from an os-release file.
# The file is parsed, never sourced: it is untrusted input as far as this script is concerned.
os_release_get() {
    local file="$1" key="$2" line value
    [[ -r "${file}" ]] || return 0
    while IFS= read -r line || [[ -n "${line}" ]]; do
        if [[ "${line}" == "${key}="* ]]; then
            value="${line#*=}"
            value="${value%\"}"; value="${value#\"}"
            value="${value%\'}"; value="${value#\'}"
            printf '%s' "${value}"
            return 0
        fi
    done <"${file}"
}

# normalize_distro ID ID_LIKE - map an os-release ID (and ID_LIKE fallback) to one of
# SUPPORTED_DISTROS; print nothing for an unsupported distribution.
# RHEL rebuilds (Rocky, AlmaLinux, CentOS Stream, Oracle) are handled as "rhel".
normalize_distro() {
    local id="${1,,}" like="${2,,}" candidate
    for candidate in ${id} ${like}; do
        case "${candidate}" in
            debian|raspbian) echo debian; return ;;
            ubuntu|pop|elementary|zorin|neon|kubuntu|xubuntu|lubuntu) echo ubuntu; return ;;
            linuxmint|mint) echo linuxmint; return ;;
            fedora) echo fedora; return ;;
            rhel|centos|rocky|almalinux|ol|redhat) echo rhel; return ;;
            gentoo) echo gentoo; return ;;
        esac
    done
}

# distro_family DISTRO - "debian", "redhat" or "gentoo".
distro_family() {
    case "$1" in
        debian|ubuntu|linuxmint) echo debian ;;
        fedora|rhel) echo redhat ;;
        gentoo) echo gentoo ;;
        *) echo unknown ;;
    esac
}

# package_manager DISTRO - "apt", "dnf" or "emerge".
package_manager() {
    case "$(distro_family "$1")" in
        debian) echo apt ;;
        redhat) echo dnf ;;
        gentoo) echo emerge ;;
        *) echo "" ;;
    esac
}

# version_major VERSION - integer major component ("22.04" -> 22, "9.3" -> 9, "" -> 0).
version_major() {
    local v="${1%%.*}"
    v="${v//[!0-9]/}"
    printf '%s' "${v:-0}"
}

# version_ge A B - true when dotted version A >= B (numeric, component-wise).
version_ge() {
    local IFS=.
    local -a a b
    read -r -a a <<<"$1"
    read -r -a b <<<"$2"
    local i x y
    for ((i = 0; i < ${#a[@]} || i < ${#b[@]}; i++)); do
        x="${a[i]:-0}"; y="${b[i]:-0}"
        x="${x//[!0-9]/}"; y="${y//[!0-9]/}"
        x=$((10#${x:-0})); y=$((10#${y:-0}))
        if ((x > y)); then return 0; fi
        if ((x < y)); then return 1; fi
    done
    return 0
}

# detect_desktop [RAW] - normalize XDG_CURRENT_DESKTOP (or DESKTOP_SESSION) to
# gnome | kde | xfce | lxde | other | unknown. Ubuntu's "ubuntu:GNOME" and "Unity" map to gnome.
detect_desktop() {
    local raw="${1-${XDG_CURRENT_DESKTOP:-${XDG_SESSION_DESKTOP:-${DESKTOP_SESSION:-}}}}"
    raw="${raw,,}"
    case "${raw}" in
        "") echo unknown ;;
        *gnome*|*unity*|*pop*) echo gnome ;;
        *kde*|*plasma*) echo kde ;;
        *xfce*) echo xfce ;;
        *lxde*) echo lxde ;;
        *) echo other ;;
    esac
}

# detect_session - x11 | wayland | tty | unknown, from XDG_SESSION_TYPE then the display
# environment variables.
detect_session() {
    local type="${XDG_SESSION_TYPE:-}"
    type="${type,,}"
    case "${type}" in
        x11|wayland|tty) echo "${type}"; return ;;
    esac
    if [[ -n "${WAYLAND_DISPLAY:-}" ]]; then
        echo wayland
    elif [[ -n "${DISPLAY:-}" ]]; then
        echo x11
    else
        echo unknown
    fi
}

# has_graphical_session - true when a graphical display is reachable.
has_graphical_session() {
    [[ -n "${DISPLAY:-}" || -n "${WAYLAND_DISPLAY:-}" ]]
}

# --- installation paths ----------------------------------------------------------------------------

# compute_paths - derive every installation path from PREFIX and SYSTEM_MODE (shared by the
# installer and the uninstaller so both always agree). Sets PREFIX, BINDIR, DATADIR, APPDIR,
# VENV_DIR, VOICES_DIR, CONFIG_DIR, AUTOSTART_FILE, SYSTEMD_UNIT, STATE_DIR, LOG_FILE and
# MANIFEST_PATH.
compute_paths() {
    : "${SYSTEM_MODE:=0}"
    if [[ -z "${PREFIX:-}" ]]; then
        if [[ "${SYSTEM_MODE}" == 1 ]]; then PREFIX="/usr/local"; else PREFIX="${HOME}/.local"; fi
    fi
    PREFIX="${PREFIX%/}"
    BINDIR="${PREFIX}/bin"
    DATADIR="${PREFIX}/share"
    APPDIR="${DATADIR}/systrail"
    VENV_DIR="${APPDIR}/venv"
    local user_data="${XDG_DATA_HOME:-${HOME}/.local/share}"
    local user_config="${XDG_CONFIG_HOME:-${HOME}/.config}"
    VOICES_DIR="${user_data}/systrail/voices"
    CONFIG_DIR="${user_config}/systrail"
    AUTOSTART_FILE="${user_config}/autostart/systrail.desktop"
    SYSTEMD_UNIT="${user_config}/systemd/user/systrail.service"
    STATE_DIR="${XDG_STATE_HOME:-${HOME}/.local/state}/systrail"
    LOG_FILE="${STATE_DIR}/systrail.log"
    if [[ "${SYSTEM_MODE}" == 1 ]]; then
        # The manifest stays in user space so that it can always be written without root.
        MANIFEST_PATH="${user_data}/systrail/install-manifest-system"
    else
        MANIFEST_PATH="${APPDIR}/install-manifest"
    fi
}

# --- install manifest ----------------------------------------------------------------------------
#
# One action per line, "kind:argument", in the order performed. Kinds:
#   file:<path>  dir:<path>  venv:<path>  config:<path>  autostart:<path>  systemd-unit:<path>
#   pkg:<manager>:<name>  gnome-ext:<uuid>  gnome-ext-enable:<uuid>  plasmoid:<id>
#   udev:<path>  modules-load:<path>  group:<name>  usergroup:<user>:<group>
# Lines starting with '#' are comments (header with version, date and mode).

MANIFEST_VERSION=1

# manifest_init PATH MODE - create the manifest with its header unless it already exists
# (a re-installation appends to the existing manifest so nothing is forgotten).
manifest_init() {
    MANIFEST="$1"
    local mode="$2"
    if [[ "${DRY_RUN}" == 1 ]]; then
        printf '[dry-run] manifest %s\n' "${MANIFEST}"
        return 0
    fi
    mkdir -p -- "$(dirname -- "${MANIFEST}")"
    if [[ ! -s "${MANIFEST}" ]]; then
        {
            printf '# SysTrail install manifest v%s\n' "${MANIFEST_VERSION}"
            printf '# created: %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
            printf '# mode: %s\n' "${mode}"
        } >"${MANIFEST}"
    fi
}

# manifest_add KIND ARG - append an action unless the exact line is already recorded.
manifest_add() {
    local line="$1:$2"
    if [[ "${DRY_RUN}" == 1 ]]; then
        printf '[dry-run] manifest += %s\n' "${line}"
        return 0
    fi
    [[ -n "${MANIFEST:-}" ]] || die "internal error: manifest not initialized"
    if ! grep -qxF -- "${line}" "${MANIFEST}" 2>/dev/null; then
        printf '%s\n' "${line}" >>"${MANIFEST}"
    fi
}

# manifest_entries PATH KIND - print the arguments of every KIND line (in file order).
manifest_entries() {
    local file="$1" kind="$2" line
    [[ -r "${file}" ]] || return 0
    while IFS= read -r line || [[ -n "${line}" ]]; do
        [[ -z "${line}" || "${line}" == \#* ]] && continue
        if [[ "${line}" == "${kind}:"* ]]; then
            printf '%s\n' "${line#"${kind}":}"
        fi
    done <"${file}"
}
