#!/usr/bin/env bash

# This script updates Hammer and plugins.
# ./scripts/upgrade-vlsi.sh <pattern(s)> will upgrade plugins matching the pattern list.
# ./scripts/upgrade-vlsi.sh will upgrade Hammer (vlsi/hammer) and all plugins to their latest commits.

# exit script if any command fails
set -e
set -o pipefail
# except for grep in the pipe
clgrep() { grep $@ || test $? = 1; }

# Require an activated Chipyard environment (Pixi or legacy Conda).
if [[ "${PIXI_WORKSPACE_NAME:-}" != chipyard && "${CONDA_PREFIX##*/}" != .conda-env ]]; then
    echo 'ERROR: Chipyard environment not activated. Please source env.sh and run this script again.'
    exit 1
fi

# Get hammer submodules
if [ $# -gt 0 ]; then
    patterns=()
    for arg in $@; do
        patterns+=("-e" $arg)
    done
    package_list=($(git ls-files --stage | grep 160000 | clgrep ${patterns[@]} | awk '$4 ~/vlsi\/hammer.*/ {print $4}'))
else
    package_list=($(git ls-files --stage | grep 160000 | awk '$4 ~/vlsi\/hammer.*/ {print $4}'))
fi

# exit if requested package not found (case of an unmatched pattern in a list is not handled)
if [ -z ${package_list} ]; then
    echo "No Hammer plugins matching these patterns found: $@"
    exit
fi

# upgrade to latest commit in default branch
for p in ${package_list[@]}; do
    echo "Updating ${p}"
    cd ${p}
    git checkout `basename "$(git rev-parse --abbrev-ref origin/HEAD)"`
    git pull
    cd - > /dev/null
    git add ${p}
    if [ "${p}" = vlsi/hammer ]; then
        # Installed editable by Pixi (pixi-reqs/pixi.toml): new sources are live
        # already; this picks up changed dependencies and updates the lock file.
        pixi install --manifest-path pixi-reqs/pixi.toml
    else
        pip install -e ${p} --upgrade
    fi
done
