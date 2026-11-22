"""Compact successful campaign results only after durable metric publication."""
import math
from . import runner

POLICIES=('summary','full')

def compact_metrics(metrics):
    result={k:v for k,v in metrics.items() if k not in ['traces','scalars','flows']}
    result['flows']={k:{field:value for field,value in flow.items() if field!='latency_trace'} for k,flow in metrics['flows'].items()}
    for key,flow in result['flows'].items():
        samples=[p['delay'] for p in metrics['flows'][key].get('latency_trace',[]) if math.isfinite(p['delay']) and p['delay']>=0]
        if samples:
            low=min(samples);high=max(samples);n=32 if high>low else 1
            width=(high-low)/n if high>low else max(low*.02,1e-9)
            left=low if high>low else max(0,low-width/2)
            counts=[0]*n
            for value in samples:counts[min(n-1,max(0,int((value-left)/width)))]+=1
            flow['latency_histogram']=dict(unit='seconds',bins=[dict(lower=left+i*width,upper=left+(i+1)*width,count=c,percentage=100*c/len(samples)) for i,c in enumerate(counts)])
    result['retention']=dict(policy='summary',packet_traces_available=False,raw_results_available=False,latency_histogram_bins=32,description='Summary metrics and fixed latency histograms retained; raw result re-extraction and packet timelines unavailable')
    return result

def finish(bundle,metrics,policy):
    if policy not in POLICIES:raise ValueError('Unknown result retention policy')
    if policy=='full':
        runner.write_json(bundle/'metrics.json',metrics)
        return metrics
    compact=compact_metrics(metrics)
    # Publish complete summary before deleting any observations. Recovery needs
    # no raw results once this atomic write succeeds.
    runner.write_json(bundle/'metrics.json',compact)
    paths=set()
    for pattern in ['*.vec','*.sca','*.vci','*.elog']:
        paths.update(bundle.rglob(pattern))
    for pattern in ['native-results.json','native-results.json.tmp','raw.csv']:
        paths.update(bundle.glob(pattern))
    for pattern in ['link-events-*','occupancy-*','queue-drops.jsonl']:
        paths.update((bundle/'results').glob(pattern))
    audit=dict(policy='summary',status='cleaning',deleted_bytes=0,deleted_files=0,errors=[],metrics='metrics.json')
    runner.write_json(bundle/'retention.json',audit)
    for path in sorted(paths):
        if not path.is_file():continue
        try:
            size=path.stat().st_size;path.unlink();audit['deleted_bytes']+=size;audit['deleted_files']+=1
        except OSError as exc:audit['errors'].append(dict(file=str(path.relative_to(bundle)),error=str(exc)))
    # Keep bounded diagnostic tails instead of accumulating verbose successful logs.
    for path in bundle.glob('*.log'):
        try:
            if path.stat().st_size>262144:
                with path.open('rb') as stream:stream.seek(-262144,2);tail=stream.read()
                path.write_bytes(b'[Earlier log content removed by summary retention]\n'+tail)
        except OSError as exc:audit['errors'].append(dict(file=path.name,error=str(exc)))
    audit['status']='partial' if audit['errors'] else 'completed'
    runner.write_json(bundle/'retention.json',audit)
    return compact
