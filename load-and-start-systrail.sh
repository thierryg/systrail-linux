#!/usr/bin/env bash
# -----------------------------------------------------------------------------------------------
# SysTrail launcher: load what the tray needs in the current session, then start it.
#
# Run it any time after the installation (it is also installed as `systrail-start` and used by
# the XDG autostart entry and by the end of install.sh, so that this logic exists only once):
#
#   1. locate the installation (install manifest, ~/.local/bin/systrail, PATH);
#   2. check that the virtual environment imports systrail and a working Qt binding;
#   3. check that a graphical session is available;
#   4. GNOME: verify the SysTrail extension (installed, enabled, active) and repair it: enable it
#      when disabled (asked, logged only with --quiet), on X11 reload GNOME Shell when the
#      running shell does not know it yet, on Wayland explain that a new login is needed; once
#      SysTrail runs, check the extension's heartbeat (it really draws the curves);
#   5. drivetemp: hint (or `sudo modprobe` with --sudo) when it is configured but not loaded;
#   6. an instance already runs: open its dashboard (or restart it with --restart);
#   7. start the tray detached (through `sg systrail` when the RAPL group was granted but is not
#      effective in this session yet), rotate the log and check that it keeps running.
#
# Every step is skipped when it is not needed and never requires root (except --sudo). The only
# question (enable the disabled GNOME extension) is not asked with --yes, --quiet or
# --gnome-extension. Messages use the configured SysTrail language (see t in common.sh).
#
# SPDX-License-Identifier: MIT
# -----------------------------------------------------------------------------------------------

set -Eeuo pipefail

if [[ -z "${BASH_VERSINFO[0]:-}" || "${BASH_VERSINFO[0]}" -lt 4 ]]; then
    echo "ERROR: bash >= 4 is required" >&2
    exit 1
fi

# The installed copy is reached through the systrail-start symbolic link: resolve it so that the
# libraries next to the real file are found.
SCRIPT_DIR="$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}")")"
readonly SCRIPT_DIR

# shellcheck source=scripts/lib/common.sh
source "${SCRIPT_DIR}/scripts/lib/common.sh"
# shellcheck source=scripts/lib/sensors.sh
source "${SCRIPT_DIR}/scripts/lib/sensors.sh"
# shellcheck source=scripts/lib/gnome.sh
source "${SCRIPT_DIR}/scripts/lib/gnome.sh"

readonly GNOME_UUID="systrail@systrail.local"
readonly APPINDICATOR_UUIDS=("appindicatorsupport@rgcjonas.gmail.com" "ubuntu-appindicators@ubuntu.com")

# --- options -----------------------------------------------------------------------------------------
DRY_RUN=0
ASSUME_YES=0                 # --yes: take the default answer (enable the GNOME extension)
GNOME_EXT_OPT="ask"          # --gnome-extension=yes|no
GNOME_EXT_ACTIVE=0
VERBOSE=0
QUIET=0
FOREGROUND=0
RESTART=0
OPEN_WINDOW=""
LANGUAGE_OPT=""
MESSAGES_LANGUAGE=""
NO_SHELL_RELOAD=0
USE_SUDO=0
SYSTEM_MODE=0
PREFIX=""
PREFIX_GIVEN=0
# Planning aids for `install.sh --dry-run`, where nothing has been installed yet.
ASSUME_INSTALLED=0
ASSUME_GNOME_EXTENSION=0
ASSUME_GROUP_MEMBER=0

SYSTRAIL_BIN=""
VENV_PY=""

usage() {
    cat <<'EOF'
SysTrail launcher: load what the tray needs in this session, then start it

Usage: load-and-start-systrail.sh [OPTIONS]     (installed as: systrail-start)

  -h, --help              Show this help and exit
  -n, --dry-run           Print every action without executing anything
  -v, --verbose           Print debug messages
  -q, --quiet             For autostart: no output on the terminal (written to
                          ~/.local/state/systrail/launcher.log); an instance that already
                          runs is left alone
      --restart           Stop the running instance (SIGTERM, then SIGKILL after 5 s) and start
                          it again
      --foreground        Run the tray attached to the terminal (debugging)
      --dashboard         Open the dashboard once the tray runs
      --settings          Open the settings dialog once the tray runs
      --language CODE     Interface language for this session only (systrail --lang CODE):
                          en, fr, de, nl, es, pt, id, zh-Hant, ja, ru, ko
  -y, --yes               Enable a disabled SysTrail GNOME extension without asking
      --gnome-extension=yes|no
                          Enable (yes) or leave alone (no) the SysTrail GNOME extension
      --no-shell-reload   Never reload GNOME Shell (X11) to load the SysTrail extension
      --sudo              Load the drivetemp module with sudo when it is configured but not
                          loaded (otherwise only a hint is printed)
      --system            Use a system-wide installation (install.sh --system)
      --prefix DIR        Installation prefix used at install time

Used by install.sh (planning): --messages-language CODE, --assume-installed,
--assume-gnome-extension, --assume-group-member.

Exit status: 0 started or already running, 1 failure, 2 usage error.
EOF
}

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
            -n|--dry-run) DRY_RUN=1 ;;
            -v|--verbose) VERBOSE=1 ;;
            -q|--quiet) QUIET=1 ;;
            -y|--yes) ASSUME_YES=1 ;;
            --gnome-extension)
                need_value "$1" "${2:-}"
                case "$2" in
                    yes|no) GNOME_EXT_OPT="$2" ;;
                    *) die "invalid value for --gnome-extension: $2 (yes or no)" 2 ;;
                esac
                shift ;;
            --restart) RESTART=1 ;;
            --foreground) FOREGROUND=1 ;;
            --dashboard) OPEN_WINDOW="dashboard" ;;
            --settings) OPEN_WINDOW="settings" ;;
            --language) need_value "$1" "${2:-}"; LANGUAGE_OPT="$2"; shift ;;
            --messages-language) need_value "$1" "${2:-}"; MESSAGES_LANGUAGE="$2"; shift ;;
            --no-shell-reload) NO_SHELL_RELOAD=1 ;;
            --sudo) USE_SUDO=1 ;;
            --system) SYSTEM_MODE=1 ;;
            --prefix) need_value "$1" "${2:-}"; PREFIX="$2"; PREFIX_GIVEN=1; shift ;;
            --assume-installed) ASSUME_INSTALLED=1 ;;
            --assume-gnome-extension) ASSUME_GNOME_EXTENSION=1 ;;
            --assume-group-member) ASSUME_GROUP_MEMBER=1 ;;
            *) die "unknown option: $1 (see --help)" 2 ;;
        esac
        shift
    done
    if [[ -n "${LANGUAGE_OPT}" ]] && ! is_language_code "${LANGUAGE_OPT}"; then
        die "unsupported --language '${LANGUAGE_OPT}'; choose one of: ${LANGUAGE_CODES[*]}" 2
    fi
}

# --- step 1: installation ------------------------------------------------------------------------------

# manifest_prefix FILE - "user|system PREFIX" from an install manifest header ("" if none).
manifest_prefix() {
    local line
    line="$(grep -m1 '^# mode: ' "$1" 2>/dev/null || true)"
    [[ -n "${line}" && "${line}" == *prefix=* ]] || return 0
    printf '%s %s' "$(awk '{print $3}' <<<"${line}")" "${line##*prefix=}"
}

# locate_installation - find BINDIR and the virtual environment: --prefix/--system, else the
# install manifest, else ~/.local/bin/systrail, else systrail in PATH.
locate_installation() {
    local data="${XDG_DATA_HOME:-${HOME}/.local/share}" found mode_prefix manifest
    if [[ "${PREFIX_GIVEN}" == 0 ]]; then
        for manifest in "${data}/systrail/install-manifest-system" "${HOME}/.local/share/systrail/install-manifest"; do
            mode_prefix="$(manifest_prefix "${manifest}")"
            if [[ -n "${mode_prefix}" ]]; then
                [[ "${mode_prefix%% *}" == system ]] && SYSTEM_MODE=1
                PREFIX="${mode_prefix#* }"
                break
            fi
        done
    fi
    compute_paths
    SYSTRAIL_BIN="${BINDIR}/systrail"
    VENV_PY="${VENV_DIR}/bin/python"
    if [[ "${ASSUME_INSTALLED}" == 1 ]]; then
        return 0
    fi
    if [[ ! -x "${SYSTRAIL_BIN}" && "${PREFIX_GIVEN}" == 0 ]] && found="$(command -v systrail 2>/dev/null)"; then
        SYSTRAIL_BIN="${found}"
        VENV_PY="$(dirname -- "$(readlink -f -- "${found}")")/python"
    fi
    if [[ ! -x "${SYSTRAIL_BIN}" || ! -x "${VENV_PY}" ]]; then
        error "$(t "SysTrail is not installed (no {path})." path="${SYSTRAIL_BIN}")"
        note "$(t "Install it first: ./install.sh (from the source directory).")"
        exit 1
    fi
    debug "installation: ${SYSTRAIL_BIN} (${VENV_PY})"
}

# select_language - messages: --messages-language, --language, the configured language, the
# locale. The catalogs come from the source tree, or from the installed package.
select_language() {
    local code="${MESSAGES_LANGUAGE:-${LANGUAGE_OPT}}" root
    if [[ ! -d "${SCRIPT_DIR}/systrail/i18n/locales" && -z "${SYSTRAIL_SOURCE_ROOT:-}" && -x "${VENV_PY}" ]]; then
        root="$("${VENV_PY}" -c 'import os, systrail; print(os.path.dirname(os.path.dirname(systrail.__file__)))' 2>/dev/null || true)"
        [[ -z "${root}" ]] || export SYSTRAIL_SOURCE_ROOT="${root}"
    fi
    if [[ -z "${code}" || "${code}" == auto ]]; then
        code="$(configured_language "${CONFIG_DIR}/config.json")"
    fi
    is_language_code "${code}" || code="$(language_from_locale)"
    i18n_load "${code}"
}

# --- step 2: sanity check ----------------------------------------------------------------------------------

check_installation() {
    local err
    if [[ "${ASSUME_INSTALLED}" == 1 ]]; then
        printf '[dry-run] check that %s imports systrail and a working Qt binding\n' "${VENV_PY}"
        return 0
    fi
    if ! err="$("${VENV_PY}" -c 'import systrail, systrail.cli' 2>&1 >/dev/null)"; then
        error "$(t "SysTrail cannot be imported by {python}." python="${VENV_PY}")"
        [[ -z "${err}" ]] || tail -n 3 <<<"${err}" | sed 's/^/     /' >&2
        note "$(t "Repair the installation: run ./install.sh again.")"
        exit 1
    fi
    if ! err="$(QT_QPA_PLATFORM=offscreen "${VENV_PY}" -c \
        'from systrail.ui.qt import QtGui, QtWidgets; app = QtWidgets.QApplication([])' 2>&1 >/dev/null)"; then
        error "$(t "no working Qt binding in the virtual environment")"
        [[ -z "${err}" ]] || tail -n 3 <<<"${err}" | sed 's/^/     /' >&2
        note "$(t "Qt needs system libraries such as libGL and libxkbcommon:")"
        note "  Debian/Ubuntu/Mint: sudo apt install libgl1 libxkbcommon0 libegl1"
        note "  Fedora/RHEL: sudo dnf install mesa-libGL libxkbcommon mesa-libEGL"
        note "$(t "Repair the installation: run ./install.sh again.")"
        exit 1
    fi
    debug "systrail and Qt import fine"
}

# --- step 3: graphical session ----------------------------------------------------------------------------

check_session() {
    if ! has_graphical_session; then
        error "$(t "no graphical session (DISPLAY and WAYLAND_DISPLAY are unset); start it later with 'systrail run'")"
        exit 1
    fi
    if [[ -z "${XDG_RUNTIME_DIR:-}" ]]; then
        warn "$(t "XDG_RUNTIME_DIR is not set: the applets will not find the tray state")"
    fi
}

# --- step 4: GNOME extension --------------------------------------------------------------------------------

gnome_ext_known() {
    gnome_ext_state "$1" >/dev/null
}

# gnome_ext_loaded UUID - the running shell reports the extension ENABLED (40-44) or ACTIVE (45+).
gnome_ext_loaded() {
    local state
    state="$(gnome_ext_state "$1")" && gnome_state_loaded "${state}"
}

gnome_ext_enabled() {
    have gnome-extensions || return 1
    gnome-extensions list --enabled 2>/dev/null | grep -qxF -- "$1"
}

gnome_shell_ready() {
    have gdbus || return 1
    gdbus call --session --dest org.gnome.Shell --object-path /org/gnome/Shell \
        --method org.freedesktop.DBus.Peer.Ping >/dev/null 2>&1
}

# enable_appindicator - the tray icons need AppIndicator/StatusNotifier support in GNOME Shell.
enable_appindicator() {
    local uuid
    for uuid in "${APPINDICATOR_UUIDS[@]}"; do
        if [[ "${DRY_RUN}" == 1 ]]; then
            run gnome-extensions enable "${uuid}"
            return 0
        fi
        if gnome_ext_known "${uuid}" && ! gnome_ext_enabled "${uuid}"; then
            gnome-extensions enable "${uuid}" 2>/dev/null || true
        fi
    done
}

# reload_gnome_shell - replace the running GNOME Shell (X11 only: windows stay open), wait for
# it on D-Bus until it knows the extension, and enable the extensions. 1 on failure.
reload_gnome_shell() {
    local timeout="${SYSTRAIL_GNOME_RELOAD_TIMEOUT:-15}" waited=0
    info "$(t "Reloading GNOME Shell to load the extension (X11, windows stay open)…")"
    if [[ "${DRY_RUN}" == 1 ]]; then
        printf '[dry-run] setsid gnome-shell --replace >/dev/null 2>&1 </dev/null &\n'
        printf '[dry-run] wait for org.gnome.Shell on the session bus (up to %s s)\n' "${timeout}"
        run gnome-extensions enable "${GNOME_UUID}"
        enable_appindicator
        return 0
    fi
    have gnome-shell && have setsid && have gnome-extensions || return 1
    setsid gnome-shell --replace >/dev/null 2>&1 </dev/null &
    disown || true
    sleep "${SYSTRAIL_GNOME_RELOAD_DELAY:-2}"   # let the old instance hand over first
    until gnome_shell_ready && gnome_ext_known "${GNOME_UUID}"; do
        ((waited >= timeout)) && return 1
        sleep 1
        waited=$((waited + 1))
    done
    gnome-extensions enable "${GNOME_UUID}" 2>/dev/null || true
    enable_appindicator
}

gnome_note() {
    if [[ "${SESSION}" == wayland ]]; then
        note "$(t "GNOME on Wayland: log out and back in to load the SysTrail extension.")"
    else
        note "$(t "GNOME on X11: press Alt+F2, type 'r' and Enter (or log out) to load the extension.")"
    fi
}

# gnome_ext_dir - installed copy of the extension (user, then system data directories).
gnome_ext_dir() {
    local dir
    for dir in "${DATADIR}" "${SYSTRAIL_ROOT:-}/usr/local/share" "${SYSTRAIL_ROOT:-}/usr/share"; do
        if [[ -d "${dir}/gnome-shell/extensions/${GNOME_UUID}" ]]; then
            printf '%s' "${dir}/gnome-shell/extensions/${GNOME_UUID}"
            return 0
        fi
    done
    return 1
}

# gnome_ext_in_enabled_list - the user's enabled-extensions setting lists SysTrail's extension
# (true for a fresh copy enabled through gsettings that the shell has not loaded yet).
gnome_ext_in_enabled_list() {
    gnome_ext_enabled "${GNOME_UUID}" && return 0
    have gsettings || return 1
    gsettings get org.gnome.shell enabled-extensions 2>/dev/null | grep -qF -- "'${GNOME_UUID}'"
}

# gnome_active - record that the extension runs; the AppIndicator one is then only a fallback.
gnome_active() {
    GNOME_EXT_ACTIVE=1
    info "$(t "the AppIndicator extension is only used as a fallback for the SysTrail tray icons")"
}

# load_gnome_extension - verify the installed extension and make it live; never fatal. Each
# check prints a ✓/✗ line; when the extension cannot run, the Qt tray icons stay (the tray's
# native_applet = auto falls back to them by itself).
load_gnome_extension() {
    local dir state rc
    [[ "$(detect_desktop)" == gnome ]] || return 0
    dir="$(gnome_ext_dir)" || dir=""
    if [[ "${ASSUME_GNOME_EXTENSION}" == 0 && -z "${dir}" ]]; then
        return 0
    fi
    info "$(t "Checking the SysTrail GNOME extension")"
    check_ok "$(t "installed: {path}" path="${dir:-${DATADIR}/gnome-shell/extensions/${GNOME_UUID}}")"
    if [[ "${GNOME_EXT_OPT}" == no ]]; then
        info "$(t "SysTrail GNOME extension not enabled: the SysTrail tray icons are used (enable it later in the Extensions app)")"
        return 0
    fi
    if state="$(gnome_ext_state "${GNOME_UUID}")"; then
        if gnome_state_loaded "${state}"; then
            check_ok "$(t "SysTrail GNOME extension: {state}" state="${state}")"
            info "$(t "the SysTrail GNOME extension is already active")"
            gnome_active
            return 0
        fi
        if [[ "${state}" == ERROR || "${state}" == "OUT OF DATE" ]]; then
            gnome_ext_verify_state "${GNOME_UUID}" "${SESSION}" || true
            return 0
        fi
    fi
    if [[ "${DRY_RUN}" == 0 ]]; then
        if ! gnome_ext_in_enabled_list; then
            check_fail "$(t "the SysTrail GNOME extension is disabled")"
            if [[ "${QUIET}" == 1 && "${GNOME_EXT_OPT}" != yes ]]; then
                info "$(t "not enabled automatically (--quiet): run systrail-start in a terminal to enable it")"
                return 0
            fi
            if [[ "${GNOME_EXT_OPT}" != yes ]] \
                    && ! ask_yes_no "$(t "Enable the SysTrail GNOME extension (live curves in the top bar)?")" y; then
                info "$(t "SysTrail GNOME extension not enabled: the SysTrail tray icons are used (enable it later in the Extensions app)")"
                return 0
            fi
            if ! gnome_ext_enable "${GNOME_UUID}" 0; then
                check_fail "$(t "could not enable {uuid}; enable it in the Extensions app" uuid="${GNOME_UUID}")"
                return 0
            fi
        else
            check_ok "$(t "SysTrail GNOME extension enabled")"
        fi
        enable_appindicator
        if gnome_ext_known "${GNOME_UUID}"; then
            # Known to the running shell: enabling is enough.
            rc=0
            gnome_ext_verify_state "${GNOME_UUID}" "${SESSION}" || rc=$?
            if [[ "${rc}" == 0 ]]; then
                success "$(t "the SysTrail GNOME extension is enabled")"
                gnome_active
                return 0
            fi
            [[ "${rc}" == 1 ]] && return 0
        fi
    fi
    if [[ "${SESSION}" != x11 || -z "${DISPLAY:-}" ]]; then
        [[ "${SESSION}" != wayland ]] || check_ok "$(t "SysTrail GNOME extension: enabled, active after the next login (Wayland)")"
        gnome_note
        return 0
    fi
    if [[ "${NO_SHELL_RELOAD}" == 1 ]]; then
        info "$(t "GNOME Shell not reloaded (--no-shell-reload)")"
        gnome_note
        return 0
    fi
    if reload_gnome_shell; then
        rc=0
        gnome_ext_verify_state "${GNOME_UUID}" "${SESSION}" || rc=$?
        if [[ "${rc}" == 0 ]]; then
            [[ "${DRY_RUN}" == 1 ]] || success "$(t "GNOME Shell reloaded: the SysTrail extension is active")"
            [[ "${DRY_RUN}" == 1 ]] || gnome_active
            [[ "${DRY_RUN}" == 0 ]] || GNOME_EXT_ACTIVE=1
            return 0
        fi
        [[ "${rc}" == 1 ]] && return 0
    fi
    warn "$(t "could not reload GNOME Shell automatically")"
    gnome_note
}

# check_gnome_heartbeat - once SysTrail runs with the extension active, the extension must write
# its heartbeat (it then draws the curves and the tray hides its own icons).
check_gnome_heartbeat() {
    [[ "${GNOME_EXT_ACTIVE}" == 1 && "${FOREGROUND}" == 0 ]] || return 0
    gnome_check_heartbeat || true
}

# --- step 5: drivetemp --------------------------------------------------------------------------------------

check_drivetemp() {
    [[ -e "${SYSTRAIL_ROOT:-}${DRIVETEMP_CONF_PATH}" ]] || return 0
    drivetemp_loaded && return 0
    if [[ "${USE_SUDO}" == 1 ]]; then
        as_root modprobe drivetemp || warn "$(t "could not load drivetemp (module missing in this kernel?)")"
    else
        note "$(t "drivetemp is configured but not loaded: run 'sudo modprobe drivetemp' (or use --sudo) for the SATA drive temperatures.")"
    fi
}

# --- step 6: running instance -------------------------------------------------------------------------------

# instance_pattern - pgrep -f pattern of the tray process of this installation.
instance_pattern() {
    local venv
    venv="$(dirname -- "$(dirname -- "${VENV_PY}")")"
    venv="$(printf '%s' "${venv}" | sed -e 's/[][\.*^$+?(){}|]/\\&/g')"
    printf '^%s/bin/python[0-9.]* [^ ]*systrail( .*)? run( |$)' "${venv}"
}

instance_pids() {
    have pgrep || return 0
    pgrep -u "$(id -u)" -f -- "$(instance_pattern)" 2>/dev/null || true
}

# instance_running - the single-instance socket answers, or a tray process exists.
instance_running() {
    [[ "${ASSUME_INSTALLED}" == 1 ]] && return 1
    if "${VENV_PY}" -c 'import sys; from systrail.ui.ipc import send_command; sys.exit(0 if send_command("ping") else 1)' \
        >/dev/null 2>&1; then
        return 0
    fi
    [[ -n "$(instance_pids)" ]]
}

stop_instance() {
    local -a pids
    local waited
    mapfile -t pids < <(instance_pids)
    ((${#pids[@]})) || return 0
    info "$(t "stopping the running instance (PID {pids})" pids="${pids[*]}")"
    run kill -TERM "${pids[@]}" || true
    [[ "${DRY_RUN}" == 1 ]] && return 0
    for ((waited = 0; waited < 10; waited++)); do
        kill -0 "${pids[@]}" 2>/dev/null || return 0
        sleep 0.5
    done
    warn "$(t "the instance did not stop within 5 s; killing it")"
    kill -KILL "${pids[@]}" 2>/dev/null || true
}

# open_window NAME - forward "dashboard" / "settings" to the running instance.
open_window() {
    run "${SYSTRAIL_BIN}" "${LANG_ARGS[@]}" "$1" || warn "$(t "could not open the {window}" window="$1")"
}

# --- step 7: start ------------------------------------------------------------------------------------------

# group_member - the user belongs to the SysTrail group in the group database.
group_member() {
    [[ "${ASSUME_GROUP_MEMBER}" == 1 ]] && return 0
    id -nG "$(id -un)" 2>/dev/null | tr ' ' '\n' | grep -qxF -- "${SYSTRAIL_GROUP}"
}

# group_effective - the current session already has the group (granted before this login).
group_effective() {
    id -nG 2>/dev/null | tr ' ' '\n' | grep -qxF -- "${SYSTRAIL_GROUP}"
}

# start_command - the tray command line for sh -c (detached unless --foreground).
start_command() {
    local cmd arg
    cmd="$(printf '%q' "${SYSTRAIL_BIN}")"
    for arg in "${LANG_ARGS[@]}"; do cmd+=" $(printf '%q' "${arg}")"; done
    if [[ "${FOREGROUND}" == 1 ]]; then
        printf 'exec %s run' "${cmd}"
    else
        printf 'setsid -f %s run >>%q 2>&1 </dev/null' "${cmd}" "${LOG_FILE}"
    fi
}

rotate_log() {
    if [[ -s "${LOG_FILE}" ]]; then
        run mv -f -- "${LOG_FILE}" "${LOG_FILE}.1"
    fi
}

# check_started - after a short delay the tray must still run; else show the end of its log.
check_started() {
    local state="${XDG_RUNTIME_DIR:-/tmp/systrail-$(id -u)}/systrail/state.json"
    if [[ "${DRY_RUN}" == 1 ]]; then
        printf '[dry-run] check that SysTrail still runs after %s s\n' "${SYSTRAIL_START_CHECK_DELAY:-3}"
        return 0
    fi
    sleep "${SYSTRAIL_START_CHECK_DELAY:-3}"
    if instance_running; then
        [[ -e "${state}" ]] || debug "no state file yet (${state}); written when the applet export is on"
        success "$(t "SysTrail started (log: {log})" log="${LOG_FILE}")"
        return 0
    fi
    error "$(t "SysTrail exited right after starting; end of {log}:" log="${LOG_FILE}")"
    tail -n 15 -- "${LOG_FILE}" 2>/dev/null | sed 's/^/     /' >&2 || true
    note "$(t "Run '{command}' in a terminal to see the error, or 'systrail doctor' for a diagnosis." command="${SYSTRAIL_BIN} run")"
    exit 1
}

# start_tray - through `sg GROUP` when the RAPL group is granted but not effective yet, so that
# the energy counters are readable without a new login; else directly.
start_tray() {
    local use_sg=0 cmd
    if group_member && ! group_effective; then
        if have sg || [[ "${DRY_RUN}" == 1 && "${ASSUME_GROUP_MEMBER}" == 1 ]]; then
            use_sg=1
        else
            note "$(t "RAPL: the '{group}' group membership takes effect at your next login (restart SysTrail then to read the CPU power)." group="${SYSTRAIL_GROUP}")"
        fi
    fi
    run mkdir -p "${STATE_DIR}"
    rotate_log
    cmd="$(start_command)"
    if [[ "${use_sg}" == 1 ]]; then
        info "$(t "starting SysTrail with the '{group}' group active, so that the RAPL counters are readable now" group="${SYSTRAIL_GROUP}")"
        if [[ "${DRY_RUN}" == 1 ]]; then
            printf "[dry-run] sg %s -c '%s'\n" "${SYSTRAIL_GROUP}" "${cmd}"
        elif [[ "${FOREGROUND}" == 1 ]]; then
            exec sg "${SYSTRAIL_GROUP}" -c "${cmd}"
        elif sg "${SYSTRAIL_GROUP}" -c "${cmd}"; then
            note "$(t "RAPL: other programs get the '{group}' group at your next login." group="${SYSTRAIL_GROUP}")"
            check_started
            return 0
        else
            warn "$(t "sg failed; starting SysTrail without the new group")"
            note "$(t "RAPL: the '{group}' group membership takes effect at your next login (restart SysTrail then to read the CPU power)." group="${SYSTRAIL_GROUP}")"
        fi
        if [[ "${DRY_RUN}" == 1 ]]; then
            check_started
            return 0
        fi
    fi
    if [[ "${FOREGROUND}" == 1 ]]; then
        if [[ "${DRY_RUN}" == 1 ]]; then
            printf '[dry-run] %s\n' "${cmd#exec }"
            return 0
        fi
        exec "${SYSTRAIL_BIN}" "${LANG_ARGS[@]}" run
    fi
    if [[ "${DRY_RUN}" == 1 ]]; then
        printf '[dry-run] %s\n' "${cmd}"
    elif have setsid; then
        setsid -f "${SYSTRAIL_BIN}" "${LANG_ARGS[@]}" run >>"${LOG_FILE}" 2>&1 </dev/null
    else
        nohup "${SYSTRAIL_BIN}" "${LANG_ARGS[@]}" run >>"${LOG_FILE}" 2>&1 </dev/null &
        disown || true
    fi
    check_started
}

# --- main ----------------------------------------------------------------------------------------------------

main() {
    parse_args "$@"
    LANG_ARGS=()
    [[ -z "${LANGUAGE_OPT}" ]] || LANG_ARGS=(--lang "${LANGUAGE_OPT}")
    locate_installation
    if [[ "${QUIET}" == 1 && "${DRY_RUN}" == 0 ]]; then
        mkdir -p -- "${STATE_DIR}"
        exec >"${STATE_DIR}/launcher.log" 2>&1
    fi
    select_language
    SESSION="$(detect_session)"
    section "$(t "Starting SysTrail")"
    check_installation
    check_session
    load_gnome_extension
    check_drivetemp
    if instance_running; then
        if [[ "${RESTART}" == 1 ]]; then
            stop_instance
        else
            info "$(t "SysTrail is already running")"
            check_gnome_heartbeat
            if [[ "${QUIET}" == 0 ]]; then
                open_window "${OPEN_WINDOW:-dashboard}"
            fi
            return 0
        fi
    fi
    start_tray
    check_gnome_heartbeat
    if [[ -n "${OPEN_WINDOW}" ]]; then
        open_window "${OPEN_WINDOW}"
    fi
}

# Run only when executed: tests source the script to call its functions with stub commands.
if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    main "$@"
fi
