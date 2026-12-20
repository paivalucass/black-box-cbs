"""One observable deadline cohort and one completion sample per traffic unit."""
import statistics
import math
from collections import defaultdict

TIMESTAMP_CONTRACT = 'deadline-cohort-burst-v1'
EVALUATION_CONTRACT = 'explicit-burst-members-v1'
COHORT_CONTRACTS = (TIMESTAMP_CONTRACT, EVALUATION_CONTRACT)


def observable_deadline(start,deadline,end):
    # Native times are exported as doubles: include exact boundary deadlines
    # despite binary addition error (e.g. 0.1 + 0.2 versus 0.3).
    tolerance=4*max(math.ulp(start),math.ulp(deadline),math.ulp(end))
    return math.fsum([start,deadline,-end])<=tolerance


def summary(values):
    v=sorted(values)
    if not v:return dict(count=0,mean=None,min=None,max=None,p50=None,p95=None,p99=None,stddev=None)
    def quantile(p):
        i=(len(v)-1)*p;low=int(i);high=min(low+1,len(v)-1)
        return v[low]+(v[high]-v[low])*(i-low)
    return dict(count=len(v),mean=statistics.mean(v),min=v[0],max=v[-1],p50=quantile(.5),p95=quantile(.95),p99=quantile(.99),stddev=statistics.pstdev(v))


def evaluate_units(flow,scenario,generated,received,packet_metrics,tolerance,first_burst_id=None):
    """Compute one completion per delivery unit, independently for each receiver."""
    burst=flow.sending_mode=='burst'
    if first_burst_id is not None:
        # Source identities have been validated as consecutive (burst, member)
        # pairs and receiver indices refer to those distinct source members.
        size=flow.burst_size
        starts=generated[::size]
        units=((generated[i],range(i,min(i+size,len(generated)))) for i in range(0,len(generated),size))
    elif burst:
        # Frozen v5 archives use simultaneous source generations.
        groups=defaultdict(list)
        for index,start in enumerate(generated):groups[start].append(index)
        starts=list(groups)
        units=groups.items()
    else:
        starts=generated
        units=((start,(index,)) for index,start in enumerate(generated))
    matured=[];completed={};critical={}
    for index,(start,members) in enumerate(units):
        eligible=observable_deadline(start,flow.deadline,scenario.experiment.duration)
        if eligible:matured.append(index)
        expected=flow.burst_size if burst else 1
        if len(members)!=expected:
            if eligible:raise ValueError(f'{flow.id}: incomplete source burst; expected {expected} packets, observed {len(members)}')
            continue
        if all(j in received for j in members):
            last=max(members,key=lambda j:received[j][0])
            completed[index]=(received[last][0],received[last][0]-start)
            critical[index]=last
    scored=[index for index in matured if index in completed]
    missed=sum(index not in completed or completed[index][0]>starts[index]+flow.deadline+tolerance for index in matured)
    missing=len(starts)-len(completed)
    trace=[dict(time=completed[index][0],delay=completed[index][1]) for index in scored]
    if first_burst_id is not None:
        for index,sample in zip(scored,trace):
            sample.update(burst_id=first_burst_id+index,completion_member_index=critical[index]%size)
    # Do not bridge a missing or excluded unit when calculating successive jitter.
    scored_set=set(scored)
    jitter=[completed[index][1]-completed[index-1][1] for index in scored if index-1 in scored_set]
    result=dict(packet_metrics)
    result['packet_diagnostics']={key:value for key,value in packet_metrics.items() if key not in ['latency_trace','delay_breakdown_seconds']}
    result.update(measurement_unit='burst' if burst else 'packet',packets_per_unit=flow.burst_size if burst else 1,
        generated=len(starts),received=len(completed),missing_at_horizon=missing,
        missing_at_horizon_ratio=missing/len(starts) if starts else None,
        scored_received=len(scored),scored_missing_at_horizon=len(matured)-len(scored),
        deadline_denominator=len(matured),deadline_unmatured=len(starts)-len(matured),
        deadline_misses=missed,deadline_miss_ratio=missed/len(matured) if matured else None,
        drop_denominator=len(matured),confirmed_drops=None,
        latency_seconds=summary([sample['delay'] for sample in trace]),latency_trace=trace,
        ipdv_seconds=summary(jitter),mean_absolute_ipdv_seconds=statistics.mean(map(abs,jitter)) if jitter else None,
        ipdv_skipped_pairs=max(0,len(matured)-1-len(jitter)),
        cohort_definition='Units generated after warm-up whose start + deadline <= simulation end; latency requires complete delivery')
    if first_burst_id is not None:result['first_burst_id']=first_burst_id
    if burst:result.update(duplicates=None,out_of_order=None)
    return result,[critical[index] for index in scored]
