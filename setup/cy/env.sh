# Put `cy` on PATH and, in interactive shells, set up (each unless turned off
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
