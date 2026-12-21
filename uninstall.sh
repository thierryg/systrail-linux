#!/usr/bin/env bash
# -----------------------------------------------------------------------------------------------
# SysTrail uninstaller.
#
# Reverts what install.sh did, driven by the install manifest
# (~/.local/share/systrail/install-manifest). Without a manifest, the default installation paths
# are cleaned instead. Distribution packages are removed only when they were added by the
# installer (recorded as pkg: lines) and only after explicit consent (default: no). The user
# configuration is kept unless the user agrees, or --purge is given.
#
# The script is idempotent: running it twice is harmless.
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

# shellcheck source=scripts/lib/common.sh
source "${SCRIPT_DIR}/scripts/lib/common.sh"
# shellcheck source=scripts/lib/packages.sh
source "${SCRIPT_DIR}/scripts/lib/packages.sh"
# shellcheck source=scripts/lib/sensors.sh
source "${SCRIPT_DIR}/scripts/lib/sensors.sh"
# shellcheck source=scripts/lib/gnome.sh
source "${SCRIPT_DIR}/scripts/lib/gnome.sh"

DRY_RUN=0
ASSUME_YES=0
VERBOSE=0
SYSTEM_MODE=0
PREFIX=""
CONFIG_POLICY="ask"      # ask | purge | keep
REMOVE_PACKAGES="ask"    # ask | yes | no
MANIFEST_FILE=""
PREFIX_OPTION=""
HAVE_MANIFEST=0
LANGUAGE_OPT=""

readonly GNOME_UUID="systrail@systrail.local"
readonly PLASMOID_ID="org.systrail.monitor"

usage() {
    cat <<'EOF'
SysTrail uninstaller

Usage: ./uninstall.sh [OPTIONS]

  -h, --help              Show this help and exit
  -y, --yes               Answer every question with its default (keeps the configuration and
                          the distribution packages)
  -n, --dry-run           Print every action without executing anything
  -v, --verbose           Print debug messages
      --purge             Also delete the user configuration (~/.config/systrail)
      --keep-config       Keep the user configuration without asking
      --remove-packages   Remove the distribution packages added by the installer
      --keep-packages     Keep the distribution packages without asking
      --system            Uninstall a system-wide installation (--system install)
      --prefix DIR        Installation prefix used at install time
      --manifest FILE     Use this manifest instead of the default one
      --language CODE     Language of the messages: en, fr, de, nl, es, pt, id, zh-Hant, ja,
                          ru, ko (default: the configured SysTrail language, else the locale)

Only packages recorded by the installer (that were not installed before) can be removed, and
only after confirmation. Without a manifest, the default installation paths are cleaned.
EOF
}

on_error() {
    local status=$? line="$1" command="$2"
    trap - ERR
    error "$(t "uninstallation failed at line {line} (exit status {status}): {command}" line="${line}" status="${status}" command="${command}")"
    note "$(t "Re-run with --verbose for details; the script can safely be run again.")"
    exit "${status}"
}

trap 'on_error "${LINENO}" "${BASH_COMMAND}"' ERR
trap 'echo >&2; error "$(t "interrupted")"; exit 130' INT TERM

parse_args() {
    while (($#)); do
        case "$1" in
            -h|--help) usage; exit 0 ;;
            -y|--yes) ASSUME_YES=1 ;;
            -n|--dry-run) DRY_RUN=1 ;;
            -v|--verbose) VERBOSE=1 ;;
            --purge) CONFIG_POLICY="purge" ;;
            --keep-config) CONFIG_POLICY="keep" ;;
            --remove-packages) REMOVE_PACKAGES="yes" ;;
            --keep-packages) REMOVE_PACKAGES="no" ;;
            --system) SYSTEM_MODE=1 ;;
            --prefix)
                [[ -n "${2:-}" ]] || die "$(t "option --prefix requires a value")" 2
                PREFIX="$2"; shift ;;
            --prefix=*) PREFIX="${1#*=}" ;;
            --manifest)
                [[ -n "${2:-}" ]] || die "$(t "option --manifest requires a value")" 2
                MANIFEST_FILE="$2"; shift ;;
            --manifest=*) MANIFEST_FILE="${1#*=}" ;;
            --language)
                [[ -n "${2:-}" ]] || die "option --language requires a value" 2
                LANGUAGE_OPT="$2"; shift ;;
            --language=*) LANGUAGE_OPT="${1#*=}" ;;
            *) die "$(t "unknown option: {option} (see --help)" option="$1")" 2 ;;
        esac
        shift
    done
}

# --- safety helpers --------------------------------------------------------------------------------

# safe_path PATH - refuse to delete anything that is not clearly a SysTrail path: the name must
# contain "systrail" and the path must not be "/", the home directory or a relative path.
safe_path() {
    local path="${1%/}"
    [[ -n "${path}" && "${path}" == /* ]] || return 1
    [[ "${path}" != "/" && "${path}" != "${HOME%/}" ]] || return 1
    [[ "${path,,}" == *systrail* ]] || return 1
    [[ "${path}" != *"/../"* && "${path}" != *"/.." ]] || return 1
}

# fs_run CMD... - run a file-system command, as root for a system-wide installation.
fs_run() {
    if [[ "${SYSTEM_MODE}" == 1 ]]; then as_root "$@"; else run "$@"; fi
}

# remove_path PATH [root] - delete a file, symlink or directory if it exists (dry-run aware).
remove_path() {
    local path="$1" privilege="${2:-}"
    if ! safe_path "${path}"; then
        warn "$(t "refusing to delete suspicious path: {path}" path="${path}")"
        return 0
    fi
    if [[ "${DRY_RUN}" != 1 && ! -e "${path}" && ! -L "${path}" ]]; then
        debug "already absent: ${path}"
        return 0
    fi
    if [[ "${privilege}" == root ]]; then
        as_root rm -rf -- "${path}"
    else
        fs_run rm -rf -- "${path}"
    fi
    if [[ "${DRY_RUN}" != 1 ]]; then
        success "$(t "removed {path}" path="${path}")"
    fi
}

# regex_escape TEXT - escape a literal for an extended regular expression (pkill -f).
regex_escape() {
    printf '%s' "$1" | sed -e 's/[][\.*^$+?(){}|]/\\&/g'
}

# --- steps -----------------------------------------------------------------------------------------

load_manifest() {
    [[ -n "${MANIFEST_FILE}" ]] || MANIFEST_FILE="${MANIFEST_PATH}"
    if [[ -r "${MANIFEST_FILE}" ]]; then
        HAVE_MANIFEST=1
        info "$(t "using the install manifest {manifest}" manifest="${MANIFEST_FILE}")"
        # The header records the mode and prefix used at install time ("# mode: user prefix=...").
        local mode_line prefix
        mode_line="$(grep -m1 '^# mode: ' "${MANIFEST_FILE}" || true)"
        prefix="${mode_line##*prefix=}"
        if [[ "${mode_line}" == "# mode: system"* ]]; then
            SYSTEM_MODE=1
        fi
        if [[ -z "${PREFIX_OPTION}" && "${mode_line}" == *prefix=* && -n "${prefix}" ]]; then
            PREFIX="${prefix}"
        fi
    else
        warn "$(t "no install manifest found ({manifest}); cleaning the default locations" manifest="${MANIFEST_FILE}")"
    fi
}

# entries KIND - manifest entries of a kind (nothing without a manifest).
entries() {
    if [[ "${HAVE_MANIFEST}" == 1 ]]; then
        manifest_entries "${MANIFEST_FILE}" "$1"
    fi
}

stop_instance() {
    section "$(t "Stopping SysTrail")"
    local unit pattern
    while IFS= read -r unit; do
        [[ -n "${unit}" ]] || continue
        run systemctl --user disable --now systrail.service || true
    done < <(entries systemd-unit)
    pattern="^$(regex_escape "${VENV_DIR}")/bin/python"
    if [[ "${DRY_RUN}" == 1 ]]; then
        run pkill -f -- "${pattern}"
        return 0
    fi
    if have pkill && pkill -f -- "${pattern}" 2>/dev/null; then
        success "$(t "stopped the running instance")"
    else
        info "$(t "no running instance")"
    fi
}

# gs_restore ACTION KEY ITEM - revert one org.gnome.shell list change (printed in a dry run).
gs_restore() {
    local action="$1" key="$2" item="$3" rc=0
    if [[ "${DRY_RUN}" == 1 ]]; then
        printf '[dry-run] gsettings: %s %s in %s %s\n' "${action}" "${item}" "${GNOME_SHELL_SCHEMA}" "${key}"
        return 0
    fi
    gs_list_change "${action}" "${key}" "${item}" || rc=$?
    case "${rc}" in
        0) info "$(t "GNOME setting {key} restored" key="${key}")" ;;
        1) ;;
        *) debug "cannot edit ${key}" ;;
    esac
}

# restore_gnome_settings COUNT - undo the gsettings changes recorded by the installer: SysTrail's
# uuid leaves enabled-extensions (also when it was enabled through gnome-extensions, COUNT > 0
# means some extension was installed), a uuid removed from disabled-extensions is put back and
# disable-user-extensions gets its previous value.
restore_gnome_settings() {
    local count="$1" uuid
    local -a enabled=() disabled=() user=()
    mapfile -t enabled < <(entries gnome-gsettings-enabled)
    mapfile -t disabled < <(entries gnome-gsettings-disabled)
    mapfile -t user < <(entries gnome-gsettings-user-extensions)
    if [[ "${count}" -gt 0 || -n "${enabled[0]:-}" ]]; then
        [[ "${DRY_RUN}" == 1 ]] || have gsettings || return 0
        gs_restore remove enabled-extensions "${GNOME_UUID}"
    fi
    for uuid in "${enabled[@]}"; do
        [[ -n "${uuid}" && "${uuid}" != "${GNOME_UUID}" ]] && gs_restore remove enabled-extensions "${uuid}"
    done
    for uuid in "${disabled[@]}"; do
        [[ -n "${uuid}" ]] && gs_restore add disabled-extensions "${uuid}"
    done
    if [[ "${user[0]:-}" == true ]]; then
        run gsettings set "${GNOME_SHELL_SCHEMA}" disable-user-extensions true || true
    fi
}

remove_desktop_integration() {
    section "$(t "Desktop integration")"
    local uuid id tool="" path
    # GNOME extensions enabled by the installer (AppIndicator support) are disabled again;
    # SysTrail's own extension is disabled then deleted.
    local -a uuids=()
    mapfile -t uuids < <(entries gnome-ext-enable)
    if [[ "${HAVE_MANIFEST}" == 1 ]]; then
        while IFS= read -r uuid; do uuids+=("${uuid}"); done < <(entries gnome-ext)
    elif [[ -d "${DATADIR}/gnome-shell/extensions/${GNOME_UUID}" ]]; then
        uuids+=("${GNOME_UUID}")
    fi
    for uuid in "${uuids[@]}"; do
        [[ -n "${uuid}" ]] || continue
        if [[ "${DRY_RUN}" == 1 ]] || have gnome-extensions; then
            run gnome-extensions disable "${uuid}" 2>/dev/null || debug "could not disable ${uuid}"
        fi
    done
    remove_path "${DATADIR}/gnome-shell/extensions/${GNOME_UUID}"
    restore_gnome_settings "${#uuids[@]}"

    local -a plasmoids=()
    mapfile -t plasmoids < <(entries plasmoid)
    if [[ "${HAVE_MANIFEST}" == 0 ]]; then plasmoids=("${PLASMOID_ID}"); fi
    if have kpackagetool6; then tool=kpackagetool6; elif have kpackagetool5; then tool=kpackagetool5; fi
    [[ -z "${tool}" && "${DRY_RUN}" == 1 ]] && tool=kpackagetool6
    for id in "${plasmoids[@]}"; do
        [[ -n "${id}" && -n "${tool}" ]] || continue
        if [[ "${DRY_RUN}" == 1 ]] || "${tool}" --type Plasma/Applet --show "${id}" >/dev/null 2>&1; then
            local -a scope=()
            [[ "${SYSTEM_MODE}" == 1 ]] && scope=(--global)
            fs_run "${tool}" "${scope[@]}" --type Plasma/Applet --remove "${id}" || warn "$(t "could not remove the Plasma widget {id}" id="${id}")"
        fi
    done

    # Autostart entry and systemd user unit always belong to the user.
    local -a autostart=() units=()
    mapfile -t autostart < <(entries autostart)
    mapfile -t units < <(entries systemd-unit)
    [[ "${HAVE_MANIFEST}" == 1 ]] || { autostart=("${AUTOSTART_FILE}"); units=("${SYSTEMD_UNIT}"); }
    for path in "${autostart[@]}"; do
        if [[ -n "${path}" ]]; then SYSTEM_MODE=0 remove_path "${path}"; fi
    done
    for path in "${units[@]}"; do
        [[ -n "${path}" ]] || continue
        SYSTEM_MODE=0 remove_path "${path}"
        if [[ "${DRY_RUN}" == 1 ]] || have systemctl; then
            run systemctl --user daemon-reload || true
        fi
    done
}

remove_files() {
    section "$(t "Application files")"
    local path
    local -a files=() dirs=() venvs=()
    mapfile -t files < <(entries file)
    mapfile -t dirs < <(entries dir)
    mapfile -t venvs < <(entries venv)
    if [[ "${HAVE_MANIFEST}" == 0 ]]; then
        files=("${BINDIR}/systrail" "${BINDIR}/systrail-start" "${BINDIR}/systrail-genmon" "${DATADIR}/applications/systrail.desktop"
               "${DATADIR}/icons/hicolor/scalable/apps/systrail.svg" "${DATADIR}/man/man1/systrail.1")
        dirs=("${APPDIR}/launcher" "${VOICES_DIR}" "${STATE_DIR}")
        venvs=("${VENV_DIR}")
    fi
    for path in "${files[@]}" "${dirs[@]}" "${venvs[@]}"; do
        if [[ -n "${path}" ]]; then remove_path "${path}"; fi
    done
    # Voices and state may live outside the manifest when a step was interrupted.
    if [[ "${HAVE_MANIFEST}" == 1 ]]; then
        remove_path "${VOICES_DIR}"
        remove_path "${STATE_DIR}"
    fi
    if [[ "${DRY_RUN}" != 1 ]] && have update-desktop-database && [[ -d "${DATADIR}/applications" ]]; then
        update-desktop-database "${DATADIR}/applications" >/dev/null 2>&1 || true
    fi
}

remove_sensor_access() {
    local -a rules=() modules=() memberships=() groups=()
    mapfile -t rules < <(entries udev)
    mapfile -t modules < <(entries modules-load)
    mapfile -t memberships < <(entries usergroup)
    mapfile -t groups < <(entries group)
    if [[ "${HAVE_MANIFEST}" == 0 ]]; then
        # Existence is checked below SYSTRAIL_ROOT (test override), like the other probes.
        [[ -e "${SYSTRAIL_ROOT:-}${RAPL_RULE_PATH}" ]] && rules=("${RAPL_RULE_PATH}")
        [[ -e "${SYSTRAIL_ROOT:-}${DRIVETEMP_CONF_PATH}" ]] && modules=("${DRIVETEMP_CONF_PATH}")
    fi
    if ((${#rules[@]} + ${#modules[@]} + ${#memberships[@]} + ${#groups[@]} == 0)); then
        return 0
    fi
    section "$(t "Sensor access")"
    local path entry user group
    for path in "${rules[@]}"; do
        remove_path "${path}" root
    done
    if ((${#rules[@]})); then
        as_root udevadm control --reload || warn "$(t "udevadm control --reload failed")"
        as_root udevadm trigger --subsystem-match=powercap --action=change || true
        note "$(t "RAPL counters return to root-only access after the next reboot or module reload.")"
    fi
    for path in "${modules[@]}"; do
        remove_path "${path}" root
        note "$(t "drivetemp will no longer be loaded at boot (it stays loaded until reboot).")"
    done
    for entry in "${memberships[@]}"; do
        user="${entry%%:*}"
        group="${entry#*:}"
        as_root gpasswd -d "${user}" "${group}" || warn "$(t "could not remove {user} from {group}" user="${user}" group="${group}")"
    done
    for group in "${groups[@]}"; do
        if ask_yes_no "$(t "Delete the system group '{group}' created by the installer?" group="${group}")" y; then
            as_root groupdel "${group}" || warn "$(t "could not delete the group {group}" group="${group}")"
        fi
    done
}

remove_config() {
    section "$(t "User configuration")"
    local -a configs=()
    mapfile -t configs < <(entries config)
    ((${#configs[@]})) || configs=("${CONFIG_DIR}")
    local path remove=0
    case "${CONFIG_POLICY}" in
        purge) remove=1 ;;
        keep) remove=0 ;;
        *) if ask_yes_no "$(t "Delete your SysTrail configuration ({configs})?" configs="${configs[*]}")" n; then remove=1; fi ;;
    esac
    if [[ "${remove}" == 0 ]]; then
        info "$(t "configuration kept: {configs}" configs="${configs[*]}")"
        return 0
    fi
    for path in "${configs[@]}"; do
        SYSTEM_MODE=0 remove_path "${path}"
    done
}

remove_packages() {
    local -a entries_pkg=()
    mapfile -t entries_pkg < <(entries pkg)
    if ((${#entries_pkg[@]} == 0)); then
        return 0
    fi
    section "$(t "Distribution packages")"
    local entry manager name
    local -A by_manager=()
    for entry in "${entries_pkg[@]}"; do
        manager="${entry%%:*}"
        name="${entry#*:}"
        by_manager[${manager}]+="${name} "
    done
    for manager in "${!by_manager[@]}"; do
        note "${manager}: ${by_manager[${manager}]}"
    done
    note "$(t "These packages were installed by the SysTrail installer (packages that were already present are never listed). Other software may have started to depend on them.")"
    local remove=0
    case "${REMOVE_PACKAGES}" in
        yes) remove=1 ;;
        no) remove=0 ;;
        *) if ask_yes_no "$(t "Remove these packages?")" n; then remove=1; fi ;;
    esac
    if [[ "${remove}" == 0 ]]; then
        info "$(t "packages kept")"
        return 0
    fi
    local -a cmd pkgs
    for manager in "${!by_manager[@]}"; do
        read -r -a pkgs <<<"${by_manager[${manager}]}"
        mapfile -t cmd < <(pkg_remove_cmd "${manager}" "${pkgs[@]}") || { warn "$(t "unknown package manager {manager}" manager="${manager}")"; continue; }
        as_root "${cmd[@]}" || warn "$(t "{manager} could not remove some packages" manager="${manager}")"
    done
}

finish() {
    section "$(t "Done")"
    if [[ "${HAVE_MANIFEST}" == 1 ]]; then
        if [[ "${DRY_RUN}" == 1 ]]; then
            run rm -f -- "${MANIFEST_FILE}"
        else
            rm -f -- "${MANIFEST_FILE}"
        fi
    fi
    # Remove the application data directory when nothing else is left in it.
    if [[ "${DRY_RUN}" != 1 && -d "${APPDIR}" ]]; then
        if [[ "${SYSTEM_MODE}" == 1 ]]; then
            as_root rmdir -- "${APPDIR}" 2>/dev/null || true
        else
            rmdir -- "${APPDIR}" 2>/dev/null || true
        fi
    fi
    local user_app="${XDG_DATA_HOME:-${HOME}/.local/share}/systrail"
    if [[ "${DRY_RUN}" != 1 && -d "${user_app}" ]]; then
        rmdir -- "${user_app}" 2>/dev/null || true
    fi
    success "$(t "SysTrail has been uninstalled")"
}

# select_language - message language: --language, else the interface language configured in
# SysTrail (unless "auto"), else the locale's.
select_language() {
    local code="${LANGUAGE_OPT}"
    if [[ -z "${code}" || "${code}" == auto ]]; then
        code="$(configured_language "${CONFIG_DIR}/config.json")"
    fi
    if ! is_language_code "${code}"; then
        code="$(language_from_locale)"
    fi
    i18n_load "${code}"
}

main() {
    parse_args "$@"
    PREFIX_OPTION="${PREFIX}"
    compute_paths
    select_language
    load_manifest
    # The manifest header may have changed the mode or the prefix: derive the paths again.
    compute_paths
    [[ "${DRY_RUN}" == 1 ]] && info "$(t "dry run: nothing will be changed")"

    stop_instance
    remove_desktop_integration
    remove_files
    remove_sensor_access
    remove_config
    remove_packages
    finish
}

main "$@"
