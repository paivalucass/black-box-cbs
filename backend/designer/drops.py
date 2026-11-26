"""Confirmed queue-drop attribution; missing packets remain a separate metric."""
import json
import re
import shlex
import subprocess
import threading
from . import runner

_build_lock=threading.Lock()

def ensure_observer():
    path=runner.ROOT/'src/libblack_box_cbs.so'
    sources=[runner.ROOT/'src/CampaignDropObserver.cc']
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
            raise ValueError(f'Could not build the campaign drop observer. Build log: {log}\n{detail}\nManual build: opp_env run inet-4.7.0 --no-build -c '+shlex.quote('sh '+shlex.quote(str(runner.ROOT/'scripts/build-campaign-observer.sh')))) from exc
        if not path.is_file():raise ValueError(f'Observer build finished without producing {path}. See {log}')
    return path

def extract_drops(bundle,scenario,manifest,metrics):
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
