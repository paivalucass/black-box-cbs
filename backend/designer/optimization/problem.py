"""Versioned common search space and feasibility-first objective."""
import math
import numpy as np
from ..compiler import compile_scenario

POLICY_VERSION = 'deadline-first-v1'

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
        self.complexity=dict(nodes=len(scenario.nodes),switches=sum(n.kind=='switch' for n in scenario.nodes),devices=sum(n.kind=='device' for n in scenario.nodes),links=len(scenario.links),flows=len(scenario.flows),variables=self.dimension,max_hops=max(len(p) for paths in result['paths'].values() for p in paths.values()),offered_load=result['loads'])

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
    flows=list(metrics['flows'].values())
    if not flows or any(not f['deadline_denominator'] for f in flows):raise ValueError('Every flow/receiver needs matured deadline observations; extend the horizon or reduce warm-up')
    violation=float(np.mean([f['deadline_miss_ratio'] for f in flows]))
    feasible=all(f['deadline_misses']==0 for f in flows)
    means=[f['latency_seconds']['mean'] for f in flows]
    latency=float(np.mean(means)) if all(v is not None for v in means) else None
    if feasible and latency is None:raise ValueError('Feasible result has unavailable latency')
    loss=[f.get('confirmed_drops') for f in flows]
    return dict(policy=POLICY_VERSION,feasible=feasible,violation=violation,latency_seconds=latency,
        score=latency/(.001+latency) if feasible else 1+violation,
        jitter_seconds=float(np.mean([f['mean_absolute_ipdv_seconds'] for f in flows])) if all(f.get('mean_absolute_ipdv_seconds') is not None for f in flows) else None,
        unattributed_drops=metrics.get('queue_drop_observations',{}).get('unattributed'),
        confirmed_drops=sum(loss) if all(v is not None for v in loss) else None,
        missing_at_horizon=sum(f['missing_at_horizon'] for f in flows))


def aggregate(results):
    scores=[score(r) for r in results]
    feasible=all(s['feasible'] for s in scores)
    latency=float(np.mean([s['latency_seconds'] for s in scores])) if all(s['latency_seconds'] is not None for s in scores) else None
    violation=float(np.mean([s['violation'] for s in scores]))
    return dict(feasible=feasible,violation=violation,latency_seconds=latency,score=latency/(.001+latency) if feasible else 1+violation,per_seed=scores)
