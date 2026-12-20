# Copy this file and replace the example paths with your cluster installation.
# Site module loads and any active opp_env or container setup belong here.
export OMNETPP_ROOT=/project/cbs/runtime/omnetpp-6.4.0
export INET_ROOT=/project/cbs/runtime/inet-4.7.0
export TSN_PYTHON=/project/cbs/venv/bin/python
export TSN_OBSERVER_LIBRARY=/project/cbs/black-box-cbs/src/libblack_box_cbs.so
export LD_LIBRARY_PATH="$INET_ROOT/src:$OMNETPP_ROOT/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
