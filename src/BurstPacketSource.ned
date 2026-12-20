package black_box_cbs;

import inet.queueing.source.ActivePacketSource;

simple BurstPacketSource extends ActivePacketSource
{
    parameters:
        string flowId;
        int burstSize;
        @class(BurstPacketSource);
        @signal[burstId](type=long);
        @signal[memberIndex](type=long);
        @statistic[burstId](record=vector; interpolationmode=none);
        @statistic[memberIndex](record=vector; interpolationmode=none);
}
