# Put `cy` on PATH, export its flags and, in interactive shells, set up (each unless turned off
# with `cy --config`):
#   completion   tab completion for cy
#   record-make  a `make` function: at the top of one of this checkout's make
#                folders, plain `make` runs through cy, so the run is recorded
#                for `cy --runs` / `cy --archive` (same output, same exit code,
#                nothing added). Anywhere else it is the real make. Scripts
#                never see the function. Bypass it once with `command make`.
# Sourced by scripts/pixi-env.sh, which Chipyard's env.sh sources; works in
# bash and zsh.
if [ -n "${BASH_VERSION:-}" ]; then
    _cy_here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
elif [ -n "${ZSH_VERSION:-}" ]; then
    _cy_here="${${(%):-%x}:A:h}"
else
    _cy_here=""
fi
if [ -n "$_cy_here" ]; then
    case ":$PATH:" in
        *":$_cy_here/bin:"*) ;;
        *) export PATH="$_cy_here/bin:$PATH" ;;
    esac

    # A child process cannot change the caller's environment. Keep the editor
    # attached to the terminal, then read its saved choices as data, never code.
    _cy_flag_value() {
        # Return NAME=value (including an empty value) or NAME for an unset flag.
        _cy_value=$1
        if [ -n "${BASH_VERSION-}" ]; then
            if [ "${!1+x}" = x ]; then _cy_value="$1=${!1}"; fi
        elif [ "${(P)+1}" = 1 ]; then
            _cy_value="$1=${(P)1}"
        fi
    }
    _cy_apply_flag() {
        case $1 in
            *=*) export "$1" ;;
            *) unset "$1" ;;
        esac
    }
    _cy_restore_flags() {
        local _cy_value
        # Pairs of applied and original values. Leave later manual edits alone.
        while [ "$#" -ge 2 ]; do
            _cy_flag_value "${1%%=*}"
            if [ "$_cy_value" = "$1" ]; then _cy_apply_flag "$2"; fi
            shift 2
        done
    }
    _cy_refresh_flags() {
        local _cy_flags _cy_item _cy_value
        _cy_flags=$(
            _cy_restore_flags "${_CY_FLAG_PAIRS[@]}"
            CY_ROOT="$_CY_FLAG_ROOT" "$_CY_FLAG_ROOT/setup/cy/bin/cy" --flags --env
        ) || return $?
        _cy_restore_flags "${_CY_FLAG_PAIRS[@]}"
        _CY_FLAG_PAIRS=()
        while IFS= read -r _cy_item; do
            [ -n "$_cy_item" ] || continue
            _cy_flag_value "${_cy_item%%=*}"
            _CY_FLAG_PAIRS+=("$_cy_item" "$_cy_value")
            _cy_apply_flag "$_cy_item"
        done <<EOF
$_cy_flags
EOF
    }
    if [ -z "${_CY_FLAG_ROOT-}" ]; then
        _CY_FLAG_PAIRS=()
        _CY_PREVIOUS_FUNCTION=$(typeset -f cy 2>/dev/null) || _CY_PREVIOUS_FUNCTION=
    fi
    _CY_FLAG_ROOT="$(cd "$_cy_here/../.." && pwd -P)"
    _cy_refresh_flags || return $?
    function cy {
        command cy "$@" || return $?
        if [ "${1-}" = --flags ]; then
            case ${2-} in
                ''|enable|disable|reset) _cy_refresh_flags ;;
            esac
        fi
    }
    case $- in
        *i*)
            _cy_shell="$("$_cy_here/bin/cy" --internal-shell 2>/dev/null)"
            case " $_cy_shell " in
                *" completion=off "*) ;;
                *)
                    if [ -n "${BASH_VERSION:-}" ]; then
                        . "$_cy_here/completion/cy.bash"
                    elif [ -n "${ZSH_VERSION:-}" ]; then
                        . "$_cy_here/completion/cy.zsh"
                    fi
                    ;;
            esac
            case " $_cy_shell " in
                *" record_make=off "*) ;;
                *)
                    _CY_MAKE_ROOT="$(cd "$_cy_here/../.." && pwd -P)"
                    _CY_MAKE_BIN="$_cy_here/bin/cy"
                    # Only this checkout's folders reach Python; elsewhere make starts as fast as ever.
                    function make {
                        case "$(pwd -P)/" in
                            "$_CY_MAKE_ROOT"/*) "$_CY_MAKE_BIN" --internal-make "$@" ;;
                            *) command make "$@" ;;
                        esac
                    }
                    ;;
            esac
            unset _cy_shell
            ;;
    esac
fi
unset _cy_here
