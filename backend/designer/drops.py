"""Confirmed queue-drop attribution; missing packets remain a separate metric."""
import json
import math
import re
import shlex
import subprocess
import threading
from . import runner
from .measurement import COHORT_CONTRACTS,EVALUATION_CONTRACT,observable_deadline

_build_lock=threading.Lock()

def ensure_observer():
    path=runner.ROOT/'src/libblack_box_cbs.so'
    sources=[runner.ROOT/'src'/name for name in ('CampaignDropObserver.cc','BurstIdentity.h','BurstTracking.cc','BurstMemberTag.msg')]
    def current():return path.is_file() and all(not source.exists() or source.stat().st_mtime_ns<=path.stat().st_mtime_ns for source in sources)
    if current():return path
    with _build_lock:
        if current():return path
        runner.DATA.mkdir(parents=True,exist_ok=True)
        log=runner.DATA/'campaign-observer-build.log'
        command=runner.environment_command('sh '+shlex.quote(str(runner.ROOT/'scripts/build-campaign-observer.sh')))
        try:
            with log.open('w') as output:
                output.write('$ '+shlex.join(command)+'\n');output.flush()
                subprocess.run(command,cwd=runner.WORKSPACE,stdout=output,stderr=subprocess.STDOUT,check=True,timeout=180)
        except (OSError,subprocess.SubprocessError) as exc:
            detail=log.read_text(errors='replace')[-4000:] if log.exists() else str(exc)
            raise ValueError(f'Could not build the burst tracking and queue-drop library. Build log: {log}\n{detail}\nManual build: bash scripts/run-opp-env.sh '+shlex.quote('sh '+shlex.quote(str(runner.ROOT/'scripts/build-campaign-observer.sh')))) from exc
        if not path.is_file():raise ValueError(f'Observer build finished without producing {path}. See {log}')
    return path

def extract_drops(bundle,scenario,manifest,metrics):
    if manifest.get('evaluation_contract') not in COHORT_CONTRACTS:
        return _extract_legacy_drops(bundle,scenario,manifest,metrics)
    if not manifest.get('confirmed_queue_drops'):return
    path=bundle/'results/queue-drops.jsonl'
    if not path.exists():raise ValueError('Missing required confirmed-drop instrumentation')
    resolved=json.loads((bundle/'resolved.json').read_text())['paths']
    flows={f.id:f for f in scenario.flows}
    units={key:set() for key in metrics['flows']};packets={key:set() for key in units}
    unknown=0;unknown_diagnostic=0;excluded=0;reasons={};seen=set()
    with path.open() as stream:
        for line in stream:
            event=json.loads(line);identity=(event['module'],event['packet_id'],event['time'])
            if identity in seen:continue
            seen.add(identity)
            flow=flows.get(event.get('flow'));generation=event.get('generation')
            if not flow or not isinstance(generation,(float,int)) or not math.isfinite(generation):
                # Without identity/time we cannot assert that a drop was excluded.
                unknown+=1;unknown_diagnostic+=1;continue
            unit_id=generation if flow.sending_mode=='burst' else event['packet_id']
            tagged=flow.sending_mode=='burst' and manifest.get('evaluation_contract')==EVALUATION_CONTRACT
            if tagged:
                burst=event.get('burst_id');member=event.get('member_index');start=event.get('burst_start')
                if (type(burst) is not int or burst<0 or type(member) is not int or not 0<=member<flow.burst_size
                        or not isinstance(start,(int,float)) or not math.isfinite(start) or start>generation):
                    raise ValueError(f'{flow.id}: invalid burst identity in drop observations')
                unit_id=burst
                generation=start
            if not scenario.experiment.warmup<=generation<scenario.experiment.duration:continue
            eligible=observable_deadline(generation,flow.deadline,scenario.experiment.duration)
            if not eligible:excluded+=1
            match=re.search(r'\.([A-Za-z][A-Za-z0-9_]*)\.eth\[(\d+)\]\.macLayer\.queue\.(?:queue\[(\d+)\]|buffer)$',event['module'])
            if not match:
                unknown+=int(eligible);unknown_diagnostic+=1;continue
            node,port=match.group(1),int(match.group(2))
            queue=int(match.group(3)) if match.group(3) is not None else None
            targets=[receiver for receiver,hops in resolved[flow.id].items() if any(h['node']==node and h['port']==port and (queue is None or h['queue']==queue) for h in hops)]
            if not targets:
                unknown+=int(eligible);unknown_diagnostic+=1;continue
            for receiver in targets:
                key=flow.id if len(flow.receivers)==1 else f'{flow.id}@{receiver}'
                if tagged:
                    measured=metrics['flows'][key]
                    position=(burst-measured['first_burst_id'])*flow.burst_size+member
                    if not 0<=position<measured['packet_diagnostics']['generated']:
                        raise ValueError(f'{flow.id}: drop for unknown source member ({burst}, {member})')
                packets[key].add(event['packet_id'])
                if eligible:
                    # Several dropped packets from one burst constitute one
                    # failed delivery unit per receiver, not several failures.
                    units[key].add(unit_id)
            reason=str(event['reason']);reasons[reason]=reasons.get(reason,0)+1
    for key,flow_metrics in metrics['flows'].items():
        count=len(units[key]);denominator=flow_metrics['deadline_denominator']
        flow_metrics.update(confirmed_drops=count,confirmed_drop_attribution_complete=unknown==0,
            confirmed_drop_ratio=count/denominator if denominator else None)
        diagnostic=flow_metrics['packet_diagnostics']
        diagnostic.update(confirmed_drops=len(packets[key]),confirmed_drop_attribution_complete=unknown_diagnostic==0,
            confirmed_drop_ratio=len(packets[key])/diagnostic['generated'] if diagnostic['generated'] else None)
    metrics['measurement_version']=manifest.get('measurement_version',5)
    metrics['queue_drop_observations']=dict(unattributed=unknown,unattributed_packet_diagnostics=unknown_diagnostic,
        excluded_packet_drop_events=excluded,reasons=reasons,
        definition='Scored drops count eligible delivery units (one per burst/receiver); all physical packet drops remain in packet_diagnostics')


def _extract_legacy_drops(bundle,scenario,manifest,metrics):
    if not manifest.get('confirmed_queue_drops'):return
    path=bundle/'results/queue-drops.jsonl'
    if not path.exists():raise ValueError('Missing required confirmed-drop instrumentation')
    counts={key:0 for key in metrics['flows']};unknown=0;reasons={};seen=set()
    resolved=json.loads((bundle/'resolved.json').read_text())['paths']
    flows={f.id:f for f in scenario.flows}
    for line in path.read_text().splitlines():
        event=json.loads(line);identity=(event['module'],event['packet_id'],event['time'])
        if identity in seen:continue
        seen.add(identity)
        match=re.search(r'\.([A-Za-z][A-Za-z0-9_]*)\.eth\[(\d+)\]\.macLayer\.queue\.(?:queue\[(\d+)\]|buffer)$',event['module'])
        flow=flows.get(event['flow']);generation=event.get('generation')
        if not match or not flow or generation is None:unknown+=1;continue
        if not scenario.experiment.warmup<=generation<scenario.experiment.duration:continue
        node,port=match.group(1),int(match.group(2))
        queue=int(match.group(3)) if match.group(3) is not None else None
        targets=[receiver for receiver,hops in resolved[flow.id].items() if any(h['node']==node and h['port']==port and (queue is None or h['queue']==queue) for h in hops)]
        if not targets:unknown+=1;continue
        for receiver in targets:
            key=flow.id if len(flow.receivers)==1 else f'{flow.id}@{receiver}'
            counts[key]+=1
        reason=str(event['reason']);reasons[reason]=reasons.get(reason,0)+1
    for key,count in counts.items():
        metrics['flows'][key]['confirmed_drop_attribution_complete']=unknown==0
        metrics['flows'][key]['confirmed_drops']=count
        metrics['flows'][key]['confirmed_drop_ratio']=count/metrics['flows'][key]['generated'] if metrics['flows'][key]['generated'] else None
    metrics['measurement_version']=4
    metrics['queue_drop_observations']=dict(unattributed=unknown,reasons=reasons,definition='Observed concrete-queue drops attributed along source-rooted receiver paths; not all possible loss causes')
