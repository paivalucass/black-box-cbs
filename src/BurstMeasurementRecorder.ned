package black_box_cbs;

import inet.queueing.flow.FlowMeasurementRecorder;

simple BurstMeasurementRecorder extends FlowMeasurementRecorder
{
    parameters:
        @class(BurstMeasurementRecorder);
        @signal[burstId](type=long);
        @signal[memberIndex](type=long);
        @statistic[burstId](record=vector; interpolationmode=none);
        @statistic[memberIndex](record=vector; interpolationmode=none);
}
