# bash completion for cy; candidates come from `cy --internal-complete` (setup/cy/cytool/complete.py).
_cy_complete() {
    local IFS=$'\n'
    COMPREPLY=($(command cy --internal-complete bash "$COMP_POINT" "$COMP_LINE" "$COMP_WORDBREAKS" 2>/dev/null))
    if [[ ${#COMPREPLY[@]} -eq 1 && ${COMPREPLY[0]} == *= ]]; then
        compopt -o nospace 2>/dev/null
    fi
}
complete -o default -o bashdefault -F _cy_complete cy
