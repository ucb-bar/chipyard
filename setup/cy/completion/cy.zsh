# zsh completion for cy; candidates come from `cy --internal-complete` (setup/cy/cytool/complete.py).
_cy() {
    local -a out vals descs eqvals eqdescs
    local line v d
    out=("${(@f)$(command cy --internal-complete zsh $((CURRENT - 1)) "${words[@]}" 2>/dev/null)}")
    if [[ ${#out} -eq 0 || ( ${#out} -eq 1 && -z ${out[1]} ) ]]; then
        _files
        return
    fi
    for line in "${out[@]}"; do
        v=${line%%$'\t'*}
        d=${line#*$'\t'}
        [[ $d == "$line" ]] && d=""
        if [[ $v == *= ]]; then
            eqvals+=("$v"); eqdescs+=("${(r:28:)v} ${d:+-- $d}")
        else
            vals+=("$v"); descs+=("${(r:28:)v} ${d:+-- $d}")
        fi
    done
    (( ${#vals} )) && compadd -l -d descs -a vals
    (( ${#eqvals} )) && compadd -S '' -l -d eqdescs -a eqvals
    return 0
}
if ! (( $+functions[compdef] )); then
    autoload -Uz compinit && compinit -u
fi
compdef _cy cy
