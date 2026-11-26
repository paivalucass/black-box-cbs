"""Compact native shared-buffer statistics (whole simulation interval)."""
from .results import read_results

def extract_buffers(exported, manifest, horizon, scalars=None):
    configs=manifest.get('buffers',[])
    if not configs:return []
    if scalars is None:_,scalars=read_results(exported)
    values={(s['module'],s['name']):s['value'] for s in scalars}
    result=[]
    for config in configs:
        module=config['module']
        fields={'occupancy_packets_final':'bufferLength:last','occupancy_bits_final':'bufferBitLength:last','occupancy_packets_max':'bufferLength:max','occupancy_packets_mean':'bufferLength:timeavg',
                'occupancy_bits_max':'bufferBitLength:max','occupancy_bits_mean':'bufferBitLength:timeavg',
                'overflow_drops':'droppedPacketsQueueOverflow:count'}
        summary={name:values.get((module,stat)) for name,stat in fields.items()}
        added=values.get((module,'addedPackets:count'))
        if added==0:summary={name:(0 if value is None else value) for name,value in summary.items()}
        missing=[stat for name,stat in fields.items() if summary[name] is None]
        if missing:raise ValueError(f'Missing shared-buffer statistics: {module}: {", ".join(missing)}. Enable {module}.*.scalar-recording before the general Ethernet scalar-recording rule and rerun the simulation; absent native scalars cannot be recovered by re-exporting.')
        result.append(dict(**config,**summary,observation_start=0,observation_end=horizon,scope='Whole simulation, including warm-up; drops are physical packet copies, not multicast receiver losses; native maxima can include an inserted packet immediately before overflow eviction'))
    return result
