import inet.common.TagBase;

namespace black_box_cbs;

// Simulation-only payload region metadata. Packet copies retain the same identity.
class BurstMemberTag extends inet::TagBase
{
    string flowId;
    int burstId;
    int memberIndex;
    simtime_t burstStart;
}
