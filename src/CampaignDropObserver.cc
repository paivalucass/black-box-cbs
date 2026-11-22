#include <omnetpp.h>
#include <fstream>
#include <iomanip>
#include <set>
#include "inet/common/Simsignals_m.h"
#include "inet/common/FlowTag_m.h"
#include "inet/common/TimeTag_m.h"
#include "inet/common/packet/Packet.h"
#include "inet/queueing/queue/PacketQueue.h"

using namespace omnetpp;

// Observe only concrete queues, never the propagated signals on their parents.
class CampaignDropObserver : public cSimpleModule, public cListener
{
    std::ofstream output;
    void attach(cModule *module) {
        if (dynamic_cast<inet::queueing::PacketQueue *>(module)) {
            module->subscribe("packetDropped", this);
        }
        for (cModule::SubmoduleIterator it(module); !it.end(); ++it)
            attach(*it);
    }
  protected:
    void initialize() override {
        output.open(par("outputFile").stringValue());
        if (!output) throw cRuntimeError("Cannot open campaign drop observations");
        output << std::setprecision(17);
        attach(getSimulation()->getSystemModule());
    }
    void receiveSignal(cComponent *source, simsignal_t, cObject *value, cObject *details) override {
        auto packet = dynamic_cast<inet::Packet *>(value);
        if (!packet) return;
        std::set<std::string> flows;
        std::set<simtime_t> times;
        for (const auto& region : packet->getAllRegionTags<inet::FlowTag>()) {
            auto tag = region.getTag();
            for (size_t i = 0; i < tag->getNamesArraySize(); i++) flows.insert(tag->getNames(i));
            packet->mapAllRegionTags<inet::CreationTimeTag>(region.getOffset(), region.getLength(),
                [&](inet::b, inet::b, const inet::Ptr<const inet::CreationTimeTag>& time) { times.insert(time->getCreationTime()); });
        }
        output << "{\"module\":\"" << source->getFullPath() << "\",\"time\":" << simTime().dbl()
               << ",\"packet_id\":" << packet->getId() << ",\"flow\":";
        if (flows.size() == 1) output << "\"" << *flows.begin() << "\""; else output << "null";
        output << ",\"generation\":";
        if (times.size() == 1) output << times.begin()->dbl(); else output << "null";
        auto drop = dynamic_cast<inet::PacketDropDetails *>(details);
        output << ",\"reason\":" << (drop ? static_cast<int>(drop->getReason()) : -1) << "}\n";
    }
    void finish() override { output.flush(); }
  public:
    ~CampaignDropObserver() override {
        unsubscribeAll();
    }
};
Define_Module(CampaignDropObserver);
