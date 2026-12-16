#!/usr/bin/env bash
set -euo pipefail

repo=$(git -C "$(dirname "$0")" rev-parse --show-toplevel)
for module in generators/{boom,icenet,shuttle,testchipip,radiance,radiance/src/main/resources/vsrc/vortex}; do
    # Some generators are optional. Apply their fixes when they are initialized.
    if [[ -e "$repo/$module/.git" ]]; then
        patch="$repo/patches/firesim-circt/${module##*/}.patch"
        if ! git -C "$repo/$module" apply --reverse --check "$patch" 2>/dev/null; then
            git -C "$repo/$module" apply "$patch"
        fi
    fi
done
