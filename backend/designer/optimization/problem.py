"""Versioned common search space and feasibility-first objective."""
import math
import numpy as np
from ..compiler import compile_scenario
from ..measurement import EVALUATION_CONTRACT

POLICY_VERSION = 'explicit-burst-members-v4'

class IncompleteDropMeasurements(ValueError):
    code='incomplete_drop_measurements'

class SearchSpace:
    def __init__(self, scenario, cap=.95, lower=.001, upper=.95):
        result=compile_scenario(scenario)
        self.keys=sorted(v['key'] for v in result['manifest']['variables'])
        if not self.keys: raise ValueError('Select at least one CBS queue for optimization')
        self.groups=[]; self.rates={}; self.dimension=len(self.keys)
        rates={(ep.node,ep.port):l.bitrate for l in scenario.links for ep in [l.a,l.b]}
        for n in scenario.nodes:
            for p in n.ports:
                rate=rates[n.id,p.index]
                indices=[i for i,k in enumerate(self.keys) if k.startswith(f'{n.id}/{p.index}/')]
                fixed=sum(q.idle_slope/rate for q in p.queues if q.shaper=='cbs' and not q.optimize)
                if fixed+len(indices)*lower>cap+1e-12:raise ValueError(f'{n.id}/{p.index}: fixed CBS reservations and lower bounds exceed cap')
                if indices:self.groups.append((indices,cap-fixed))
                for i in indices:self.rates[self.keys[i]]=rate
        self.lower=lower;self.upper=upper
        self.metadata=dict(keys=self.keys,dimension=self.dimension,cap=cap,lower=lower,upper=upper,rates=self.rates,groups=self.groups)
        self.manifest=result['manifest']
        self.diagnostics=result['diagnostics']
        self.complexity=dict(nodes=len(scenario.nodes),switches=sum(n.kind=='switch' for n in scenario.nodes),devices=sum(n.kind=='device' for n in scenario.nodes),links=len(scenario.links),flows=len(scenario.flows),variables=self.dimension,max_hops=max(len(p) for paths in result['paths'].values() for p in paths.values()),offered_load=result['loads'])

    def starting_proposal(self):
        """Encode the saved idleSlopes in the optimizer's normalized coordinates."""
        saved = {v['key']: v['idle_slope'] for v in self.manifest['variables']}
        if self.upper == self.lower:
            return [0.] * self.dimension
        fractions = np.asarray([saved[key] / self.rates[key] for key in self.keys])
        return np.clip((fractions - self.lower) / (self.upper - self.lower), 0., 1.).tolist()

    def apply(self, proposal):
        a=np.asarray(proposal,dtype=float)
        if a.shape!=(self.dimension,) or not np.isfinite(a).all():raise ValueError('Invalid optimizer proposal')
        a=np.clip(a,0,1)*(self.upper-self.lower)+self.lower
        for indices,budget in self.groups:
            if a[indices].sum()>budget:
                lo=0.;hi=float(max(a[indices]))
                for _ in range(70):
                    mid=(lo+hi)/2
                    if np.maximum(self.lower,a[indices]-mid).sum()>budget:lo=mid
                    else:hi=mid
                a[indices]=np.maximum(self.lower,a[indices]-hi)
        return {k:float(v*self.rates[k]) for k,v in zip(self.keys,a)}


def score(metrics):
    if metrics.get('evaluation_contract')!=EVALUATION_CONTRACT:
        raise ValueError('Measurements use an older evaluation contract; run a new campaign for explicit burst member scoring')
    flows=list(metrics['flows'].values())
    if not flows or any(not f['deadline_denominator'] for f in flows):raise ValueError('Every flow/receiver needs matured deadline observations; extend the horizon or reduce warm-up')
    observation=metrics.get('queue_drop_observations',{})
    losses=[f.get('confirmed_drops') for f in flows]
    complete=observation.get('unattributed')==0 and all(f.get('confirmed_drop_attribution_complete') is True for f in flows)
    valid_counts=all(isinstance(count,(int,float)) and math.isfinite(count) and count>=0 and int(count)==count and count<=f['deadline_denominator'] for f,count in zip(flows,losses))
    if not complete or not valid_counts:
        raise IncompleteDropMeasurements('Loss feasibility is unknown: complete attributed confirmed-drop observations are required; missing counts are not zero loss')
    deadlines=[f['deadline_miss_ratio'] for f in flows]
    loss_ratios=[count/f['deadline_denominator'] for f,count in zip(flows,losses)]
    violation=float(np.mean(deadlines))
    loss_violation=float(np.mean(loss_ratios))
    # Max, not addition: an expired dropped packet already violates its deadline.
    # This is a constraint severity measure, not an estimate of distinct failed packets.
    constraint_violation=float(np.mean([max(d,l) for d,l in zip(deadlines,loss_ratios)]))
    feasible=all(f['deadline_misses']==0 and count==0 for f,count in zip(flows,losses))
    means=[f['latency_seconds']['mean'] for f in flows]
    latency=float(np.mean(means)) if all(v is not None for v in means) else None
    if feasible and latency is None:raise ValueError('Feasible result has unavailable latency')
    return dict(policy=POLICY_VERSION,feasible=feasible,loss_feasibility='satisfied' if all(count==0 for count in losses) else 'violated',
        violation=violation,loss_violation=loss_violation,constraint_violation=constraint_violation,latency_seconds=latency,
        score=latency/(.001+latency) if feasible else 1+constraint_violation,
        jitter_seconds=float(np.mean([f['mean_absolute_ipdv_seconds'] for f in flows])) if all(f.get('mean_absolute_ipdv_seconds') is not None for f in flows) else None,
        unattributed_drops=0,confirmed_drops=sum(losses),missing_at_horizon=sum(f['scored_missing_at_horizon'] for f in flows),
        excluded_units=sum(f['deadline_unmatured'] for f in flows),evaluation_contract=EVALUATION_CONTRACT)


def aggregate(results):
    return aggregate_scores([score(r) for r in results])


def aggregate_scores(scores):
    if not scores:raise ValueError('No simulation measurements to aggregate')
    feasible=all(s['feasible'] for s in scores)
    latency=float(np.mean([s['latency_seconds'] for s in scores])) if all(s['latency_seconds'] is not None for s in scores) else None
    violation=float(np.mean([s['violation'] for s in scores]))
    loss_violation=float(np.mean([s['loss_violation'] for s in scores]))
    constraint_violation=float(np.mean([s['constraint_violation'] for s in scores]))
    return dict(policy=POLICY_VERSION,feasible=feasible,loss_feasibility='satisfied' if all(s['loss_feasibility']=='satisfied' for s in scores) else 'violated',
        violation=violation,loss_violation=loss_violation,constraint_violation=constraint_violation,latency_seconds=latency,
        score=latency/(.001+latency) if feasible else 1+constraint_violation,per_seed=scores)
