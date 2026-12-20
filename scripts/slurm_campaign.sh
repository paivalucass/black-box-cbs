#!/usr/bin/env bash
set -eo pipefail

setup=$1
shift
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
source "$setup"

# A fixed thread count applies to every trial, regardless of site defaults.
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
export BLIS_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1
exec "${TSN_PYTHON:-$root/.venv/bin/python}" -E "$root/scripts/cluster_campaign.py" "$@"
