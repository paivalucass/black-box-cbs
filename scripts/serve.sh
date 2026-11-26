#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
plain=0
check_only=0
for argument in "$@"; do
    case "$argument" in
        --plain) plain=1 ;;
        --check) check_only=1 ;;
        *) echo "Usage: scripts/serve.sh [--plain] [--check]" >&2; exit 2 ;;
    esac
done
backend_python=${TSN_PYTHON:-python3}
# Enter the real simulator environment once. Python import isolation below
# affects the backend interpreter, not the environment inherited by opp_run.
if [[ "$plain" == 0 && ( -z "${OPP_ENV_VERSION:-}" || -z "${OMNETPP_ROOT:-}" ) ]]; then
    if ! command -v opp_env >/dev/null; then
        echo 'opp_env is unavailable. Use scripts/serve.sh --plain for editor-only operation.' >&2
        exit 1
    fi
    printf -v command 'cd %q && TSN_PYTHON=%q' "$PWD" "$backend_python"
    if [[ -n "${TSN_DATA_DIR:-}" ]]; then printf -v command '%s TSN_DATA_DIR=%q' "$command" "$TSN_DATA_DIR"; fi
    command+=' bash scripts/serve.sh --plain'
    if [[ "$check_only" == 1 ]]; then command+=' --check'; fi
    exec opp_env run inet-4.7.0 --no-build -c "$command"
fi
backend_args=()
if [[ "$check_only" == 1 ]]; then backend_args+=(--check); fi
# -E ignores PYTHONPATH/PYTHONHOME injected by Nix's Python 3.13 environment.
exec "$backend_python" -E "$PWD/scripts/serve_backend.py" "${backend_args[@]}"
