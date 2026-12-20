#!/usr/bin/env bash
# Enter the preinstalled OMNeT++/INET runtime used by the local application.
set -euo pipefail

command=$1
workspace_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)
omnet="$workspace_root/omnetpp-6.4.0"
inet="$workspace_root/inet-4.7.0"

# An invalid .git marker makes Nix treat this workspace as a broken Git
# checkout. Use opp_env's nixless mode with the existing binaries in that case.
if [[ ( -e "$workspace_root/.git" || -L "$workspace_root/.git" ) &&
    -d "$workspace_root/.opp_env_workspace" &&
    -x "$omnet/bin/opp_run" && -r "$inet/src/libINET.so" ]] &&
    ! git rev-parse --resolve-git-dir "$workspace_root/.git" >/dev/null 2>&1; then
    temporary_workspace=$(mktemp -d "${TMPDIR:-/tmp}/cbs-opp-env.XXXXXX")
    trap 'rm -rf -- "$temporary_workspace"' EXIT
    echo "Using the preinstalled simulator through a temporary opp_env workspace. Nix cannot read $workspace_root/.git." >&2
    opp_env init -w "$temporary_workspace" --nixless-workspace
    shopt -s dotglob
    for project in "$omnet" "$inet"; do
        local_project="$temporary_workspace/${project##*/}"
        mkdir -p -- "$local_project/.opp_env"
        # opp_env updates dependency state even with --no-build. Give each
        # invocation its own copy so simultaneous launches cannot corrupt it.
        cp -- "$project/.opp_env/state" "$local_project/.opp_env/state"
        for entry in "$project"/*; do
            if [[ ${entry##*/} != .opp_env ]]; then
                ln -s -- "$entry" "$local_project/"
            fi
        done
    done
    printf -v runtime 'export OMNETPP_ROOT=%q INET_ROOT=%q; ' "$omnet" "$inet"
    opp_env run -w "$temporary_workspace" inet-4.7.0 --no-build -c "$runtime$command"
else
    exec opp_env run inet-4.7.0 --no-build -c "$command"
fi
