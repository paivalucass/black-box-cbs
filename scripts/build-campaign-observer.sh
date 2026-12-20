#!/bin/sh
# Run inside a genuine opp_env shell inet-4.7.0.
set -eu
cd "$(dirname "$0")/../src"
inet_root=${INET_ROOT:-../../inet-4.7.0}
opp_makemake -f --deep --make-so -o black_box_cbs -I"$inet_root/src" -L"$inet_root/src" -lINET
make MODE=release -j2
test -f libblack_box_cbs.so
printf 'Burst tracking and queue-drop library ready: %s/libblack_box_cbs.so\n' "$PWD"
