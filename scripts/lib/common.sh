# shellcheck shell=bash disable=SC2034  # globals are consumed by the sourcing scripts
# -----------------------------------------------------------------------------------------------
# SysTrail - shared shell library for install.sh and uninstall.sh.
#
# Provides: terminal output helpers (colored only on a TTY), message translation (t) from the
# application's JSON catalogs, a dry-run aware command executor, localized yes/no prompts
# honoring --yes, platform detection (distribution, desktop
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
# check_ok / check_fail TEXT - one line of a verification list.
check_ok()   { printf '  %s✓%s %s\n' "${C_GREEN}${C_BOLD}" "${C_RESET}" "$*"; }
check_fail() { printf '  %s✗%s %s\n' "${C_RED}${C_BOLD}" "${C_RESET}" "$*"; }
debug()   { if [[ "${VERBOSE}" == 1 ]]; then printf '%s  .. %s%s\n' "${C_DIM}" "$*" "${C_RESET}"; fi; }
# note TEXT - indented explanatory text, word-wrapped at 92 columns (characters, not bytes,
# so translated text wraps correctly; text without spaces, e.g. Japanese, is not split).
note() {
    local text="$*" line="" word
    local -a words
    if ((${#text} <= 87)); then
        printf '     %s\n' "${text}"
        return
    fi
    read -r -a words <<<"${text}"
    for word in "${words[@]}"; do
        # A long word (a path) stays on a short line instead of leaving a lone label behind.
        if [[ -n "${line}" ]] && ((${#line} + 1 + ${#word} > 87 && ${#line} >= 30)); then
            printf '     %s\n' "${line}"
            line="${word}"
        else
            line="${line:+${line} }${word}"
        fi
    done
    [[ -z "${line}" ]] || printf '     %s\n' "${line}"
}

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
            die "$(t "root privileges are required for '{option}' but sudo is not installed" option="$1")"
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
    [[ -r "${src}" ]] || die "$(t "template not found: {src}" src="${src}")"
    content="$(<"${src}")"$'\n'
    for pair in "$@"; do
        key="${pair%%=*}"
        value="${pair#*=}"
        content="${content//@${key}@/${value}}"
    done
    write_file "${dest}" "${content}"
}

# --- internationalization ---------------------------------------------------------------------
#
# User-facing messages go through t, backed by the same JSON catalogs as the application
# (systrail/i18n/locales/<code>.json). Message keys are the US English source strings; dynamic
# parts use named placeholders written {name}, exactly like the Python tr() keys, so that the
# translations may reorder them:
#
#     info "$(t "Piper voice {voice} installed" voice="${name}")"
#
# Keys must be literal double-quoted strings without shell expansions: tools/extract_strings.py
# collects them from install.sh, uninstall.sh and scripts/lib/*.sh. i18n_load loads a catalog
# with a single call to the system python3; without python3 or without the catalog every
# message silently stays in English. Developer output (debug, [dry-run] lines, --help) is not
# translated.

# SysTrail language codes in display order, and their native names (systrail.i18n.LANGUAGES).
LANGUAGE_CODES=(en fr de nl es pt id zh-Hant ja ru ko)
declare -gA LANGUAGE_NAMES=(
    [en]="English"
    [fr]="Français"
    [de]="Deutsch"
    [nl]="Nederlands"
    [es]="Español"
    [pt]="Português"
    [id]="Bahasa Indonesia"
    [zh-Hant]="繁體中文"
    [ja]="日本語"
    [ru]="Русский"
    [ko]="한국어"
)

# Loaded catalog: English source string -> translation.
declare -gA I18N_MESSAGES=()
I18N_LANGUAGE="en"
# Accepted yes/no answers. i18n_load replaces them with the _YES/_NO sets of systrail/wizard.py
# (single source of truth); these built-in sets are only the fallback without python3.
YES_WORDS=(y yes o oui j ja s si sí sim)
NO_WORDS=(n no non nein nee nao não)

# Maximum number of invalid answers before a question falls back to its default, so that a
# broken input stream can never loop forever (same bound as the setup wizard).
MAX_ATTEMPTS=10

# language_from_locale [LOCALE] - SysTrail language code from a POSIX locale (LANG).
language_from_locale() {
    local loc="${1:-${LC_ALL:-${LC_MESSAGES:-${LANG:-en_US}}}}" lang region
    loc="${loc%%.*}"; loc="${loc%%@*}"
    lang="${loc%%_*}"; region="${loc#*_}"
    case "${lang}" in
        zh) if [[ "${region}" =~ ^(TW|HK|MO)$ ]]; then echo zh-Hant; else echo en; fi ;;
        en|fr|de|nl|es|pt|id|ja|ru|ko) echo "${lang}" ;;
        *) echo en ;;
    esac
}

# is_language_code CODE - true for one of the 11 supported language codes.
is_language_code() {
    [[ -n "${1:-}" && -n "${LANGUAGE_NAMES[$1]+set}" ]]
}

# language_label CODE - "Français (fr)".
language_label() {
    printf '%s (%s)' "${LANGUAGE_NAMES[$1]-$1}" "$1"
}

# parse_language_choice ANSWER - print the language code for a menu number (1-11) or a code
# (case-insensitive); return 1 when the answer matches nothing.
parse_language_choice() {
    local answer="${1,,}" code
    answer="${answer//[[:space:]]/}"
    [[ -n "${answer}" ]] || return 1
    if [[ "${answer}" =~ ^[0-9]+$ ]]; then
        if ((10#${answer} >= 1 && 10#${answer} <= ${#LANGUAGE_CODES[@]})); then
            printf '%s' "${LANGUAGE_CODES[10#${answer} - 1]}"
            return 0
        fi
        return 1
    fi
    for code in "${LANGUAGE_CODES[@]}"; do
        if [[ "${answer}" == "${code,,}" ]]; then
            printf '%s' "${code}"
            return 0
        fi
    done
    return 1
}

# i18n_source_root - directory holding the systrail/ source tree (catalogs and wizard.py).
i18n_source_root() {
    printf '%s' "${SYSTRAIL_SOURCE_ROOT:-${SCRIPT_DIR:-.}}"
}

# i18n_load CODE - load the catalog of CODE and the wizard's yes/no answer sets.
# Never fails: on any problem the messages stay in English and the built-in answers are used.
i18n_load() {
    local code="${1:-en}" root kind key value
    local -a yes=() no=()
    is_language_code "${code}" || code="en"
    I18N_MESSAGES=()
    I18N_LANGUAGE="${code}"
    have python3 || return 0
    root="$(i18n_source_root)"
    # Records are "kind NUL key NUL value NUL": m = message, y / n = yes / no answer.
    while IFS= read -r -d '' kind && IFS= read -r -d '' key && IFS= read -r -d '' value; do
        case "${kind}" in
            m) I18N_MESSAGES["${key}"]="${value}" ;;
            y) yes+=("${key}") ;;
            n) no+=("${key}") ;;
        esac
    done < <(python3 - "${root}/systrail/i18n/locales" "${code}" "${root}/systrail/wizard.py" \
                 2>/dev/null <<'PY' || true
import ast
import json
import sys

locales, code, wizard = sys.argv[1:4]


def emit(kind, key, value=""):
    if "\0" not in key + value:
        sys.stdout.write(kind + "\0" + key + "\0" + value + "\0")


if code != "en":
    try:
        with open(f"{locales}/{code}.json", encoding="utf-8") as handle:
            messages = json.load(handle).get("messages", {})
    except (OSError, ValueError, AttributeError):
        messages = {}
    for key, value in messages.items():
        if isinstance(key, str) and isinstance(value, str) and value:
            emit("m", key, value)
try:
    with open(wizard, encoding="utf-8") as handle:
        tree = ast.parse(handle.read())
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 \
                and isinstance(node.targets[0], ast.Name) and node.targets[0].id in ("_YES", "_NO"):
            kind = "y" if node.targets[0].id == "_YES" else "n"
            for word in sorted(ast.literal_eval(node.value)):
                emit(kind, word)
except (OSError, SyntaxError, ValueError):
    pass
PY
    )
    if ((${#yes[@]} && ${#no[@]})); then
        YES_WORDS=("${yes[@]}")
        NO_WORDS=("${no[@]}")
    fi
}

# configured_language FILE - "language" of a SysTrail config.json ("" when absent or unreadable).
configured_language() {
    if [[ ! -r "$1" ]] || ! have python3; then
        return 0
    fi
    python3 - "$1" 2>/dev/null <<'PY' || true
import json
import sys
try:
    with open(sys.argv[1], encoding="utf-8") as handle:
        value = json.load(handle).get("language", "")
except (OSError, ValueError, AttributeError):
    value = ""
print(value if isinstance(value, str) else "")
PY
}

# t KEY [NAME=VALUE...] - print the translation of KEY (KEY itself when untranslated) with
# every {NAME} placeholder replaced by VALUE. No trailing newline.
t() {
    local text="${I18N_MESSAGES[$1]-$1}" pair
    shift
    for pair in "$@"; do
        text="${text//"{${pair%%=*}}"/"${pair#*=}"}"
    done
    printf '%s' "${text}"
}

# --- prompts -----------------------------------------------------------------------------------

# prompts_enabled - true when questions are really asked: not --yes, and stdin is a terminal
# (or SYSTRAIL_FORCE_PROMPTS=1, which reads the answers from a non-terminal stdin, for
# scripted runs and tests). Otherwise every question takes its default without blocking.
prompts_enabled() {
    [[ "${ASSUME_YES}" != 1 ]] && { [[ -t 0 ]] || [[ "${SYSTRAIL_FORCE_PROMPTS:-0}" == 1 ]]; }
}

# prompt_read PROMPT - print PROMPT, read one line into REPLY_TEXT; return 1 at end of input.
# When stdin is not a terminal the answer is echoed, so that logs read like a terminal session.
prompt_read() {
    REPLY_TEXT=""
    printf '%s' "$1"
    if ! IFS= read -r REPLY_TEXT; then
        [[ -t 0 ]] || printf '\n'
        REPLY_TEXT=""
        return 1
    fi
    [[ -t 0 ]] || printf '%s\n' "${REPLY_TEXT}"
    return 0
}

# answer_is_yes ANSWER / answer_is_no ANSWER - membership in the localized answer sets
# (case-insensitive).
answer_is_yes() {
    local word answer="${1,,}"
    for word in "${YES_WORDS[@]}"; do [[ "${answer}" == "${word,,}" ]] && return 0; done
    return 1
}
answer_is_no() {
    local word answer="${1,,}"
    for word in "${NO_WORDS[@]}"; do [[ "${answer}" == "${word,,}" ]] && return 0; done
    return 1
}

# ask_yes_no QUESTION DEFAULT(y|n) - return 0 for yes, 1 for no.
# The hint ("[Y/n]", "[O/n]" in French...) and the accepted answers are the setup wizard's.
# When prompts are disabled (--yes, no terminal), the default is returned without asking, so
# unattended runs (CI, tests, pipes) never block; end of input also selects the default.
ask_yes_no() {
    local question="$1" default="${2:-y}" hint answer attempt
    if [[ "${default}" == y ]]; then hint="$(t "[Y/n]")"; else hint="$(t "[y/N]")"; fi
    if ! prompts_enabled; then
        if [[ "${default}" == y ]]; then answer="$(t "yes")"; else answer="$(t "no")"; fi
        printf '%s %s %s\n' "${question}" "${hint}" "${answer}"
        [[ "${default}" == y ]]
        return
    fi
    for ((attempt = 0; attempt < MAX_ATTEMPTS; attempt++)); do
        prompt_read "${question} ${hint} " || { [[ "${default}" == y ]]; return; }
        REPLY_TEXT="${REPLY_TEXT//[[:space:]]/}"
        if [[ -z "${REPLY_TEXT}" ]]; then
            [[ "${default}" == y ]]
            return
        fi
        answer_is_yes "${REPLY_TEXT}" && return 0
        answer_is_no "${REPLY_TEXT}" && return 1
        printf '%s\n' "$(t "Please answer yes or no.")"
    done
    warn "$(t "Too many invalid answers")"
    [[ "${default}" == y ]]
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
    [[ -n "${MANIFEST:-}" ]] || die "$(t "internal error: manifest not initialized")"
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
