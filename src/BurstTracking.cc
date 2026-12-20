#include "BurstIdentity.h"
#include "inet/queueing/source/ActivePacketSource.h"
#include "inet/queueing/flow/FlowMeasurementRecorder.h"

using namespace omnetpp;
using black_box_cbs::BurstMemberTag;

static const simsignal_t burstIdSignal = cComponent::registerSignal("burstId");
static const simsignal_t memberIndexSignal = cComponent::registerSignal("memberIndex");

class BurstPacketSource : public inet::queueing::ActivePacketSource
{
    int burstId = 0;
    int memberIndex = 0;
    simtime_t burstStart;

  protected:
    inet::Packet *createPacket() override {
        auto packet = ActivePacketSource::createPacket();
        if (memberIndex == 0)
            burstStart = simTime();
        auto tag = packet->addRegionTag<BurstMemberTag>();
        tag->setFlowId(par("flowId").stringValue());
        tag->setBurstId(burstId);
        tag->setMemberIndex(memberIndex);
        tag->setBurstStart(burstStart);
        emit(burstIdSignal, (long)burstId);
        emit(memberIndexSignal, (long)memberIndex);
        if (++memberIndex == par("burstSize").intValue()) {
            memberIndex = 0;
            ++burstId;
        }
        return packet;
    }
};

class BurstMeasurementRecorder : public inet::queueing::FlowMeasurementRecorder
{
  protected:
    void makeMeasurements(inet::Packet *packet) override {
        auto member = black_box_cbs::readBurstMember(packet);
        if (!member || strcmp(member->getFlowId(), flowName))
            throw cRuntimeError("Missing or incorrect burst member tag for flow %s", flowName);
        emit(burstIdSignal, (long)member->getBurstId());
        emit(memberIndexSignal, (long)member->getMemberIndex());
        FlowMeasurementRecorder::makeMeasurements(packet);
    }
};

Define_Module(BurstPacketSource);
Define_Module(BurstMeasurementRecorder);
