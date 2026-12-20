#ifndef BLACK_BOX_CBS_BURSTIDENTITY_H
#define BLACK_BOX_CBS_BURSTIDENTITY_H

#include "BurstMemberTag_m.h"
#include "inet/common/packet/Packet.h"

namespace black_box_cbs {

// Encapsulation may split a region. All tagged regions must describe the same member.
inline inet::Ptr<const BurstMemberTag> readBurstMember(const inet::Packet *packet)
{
    inet::Ptr<const BurstMemberTag> member;
    for (const auto& region : packet->getAllRegionTags<BurstMemberTag>()) {
        auto tag = region.getTag();
        if (member && (strcmp(member->getFlowId(), tag->getFlowId()) ||
                       member->getBurstId() != tag->getBurstId() ||
                       member->getMemberIndex() != tag->getMemberIndex() ||
                       member->getBurstStart() != tag->getBurstStart()))
            throw omnetpp::cRuntimeError("Conflicting burst member tags on %s", packet->getName());
        member = tag;
    }
    return member;
}

}
#endif
