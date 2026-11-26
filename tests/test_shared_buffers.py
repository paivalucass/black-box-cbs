"""Native shared egress storage, legacy compatibility and drop attribution."""
import json
import os
from pathlib import Path
import time
import pytest
from designer.schema import Scenario,Buffer
from designer.compiler import compile_scenario
from designer.buffers import extract_buffers

ROOT=Path(__file__).resolve().parents[1]

def network():
    s=Scenario.model_validate(dict(name='Shared buffer overflow',nodes=[dict(id='sender',kind='device'),dict(id='sw',kind='switch'),dict(id='receiver',kind='device')],
        links=[dict(id='a',a=dict(node='sender'),b=dict(node='sw'),bitrate=100e6),dict(id='b',a=dict(node='sw'),b=dict(node='receiver'),bitrate=10e6)],
        flows=[dict(id='class'+str(i),source='sender',receivers=['receiver'],pcp=pcp,payload=500,sending_mode='burst',burst_size=12,burst_period=.005,deadline=.01) for i,pcp in enumerate([3,2,0])],
        experiment=dict(duration=.04,warmup=0,record_link_occupancy=False,record_confirmed_drops=True)))
    for n in s.nodes:
        for p in n.ports:
            p.pcp_map=[0,0,1,2,2,2,2,2];p.class_to_queue=[0,1,2]
            from designer.schema import Queue
            p.queues=[Queue(capacity=2),Queue(capacity=2),Queue(capacity=2)]
            p.buffer=Buffer(capacity=6)
    p=s.nodes[0].ports[0]
    p.queues[1].shaper='cbs';p.queues[1].idle_slope=30e6
    p.queues[2].shaper='cbs';p.queues[2].idle_slope=60e6
    return s


def test_shared_ini_and_independent_ports():
    s=network();s.nodes[1].ports[0].buffer.capacity=7;s.nodes[1].ports[1].buffer.capacity=11
    r=compile_scenario(s,recording_profile='optimization');ini=r['files']['omnetpp.ini']
    assert '*.sender.eth[0].macLayer.queue.buffer.typename = "PacketBuffer"' in ini
    assert '*.sw.eth[0].macLayer.queue.buffer.packetCapacity = 7' in ini
    assert '*.sw.eth[1].macLayer.queue.buffer.packetCapacity = 11' in ini
    for n in s.nodes:
        for p in n.ports:
            base=f'*.{n.id}.eth[{p.index}].macLayer.queue'
            assert f'{base}.buffer.dropperClass = "inet::queueing::PacketAtCollectionEndDropper"' in ini
            for i in range(3):
                assert f'{base}.queue[{i}].bufferModule = "^.buffer"' in ini
                assert f'{base}.queue[{i}].packetCapacity = -1' in ini
                assert f'{base}.queue[{i}].dataCapacity = -1b' in ini
    assert len(r['manifest']['buffers'])==4
    assert ini.index('*.sw.eth[0].macLayer.queue.buffer.*.scalar-recording = true')<ini.index('**.eth[*].**.scalar-recording = false')
    assert r['manifest']['semantic_hash']!=compile_scenario(s)['manifest']['semantic_hash'] # recording profile participates in identity


def test_byte_capacity_and_invalid_sizes():
    s=network();s.nodes[0].ports[0].buffer=Buffer(unit='bytes',capacity=2048)
    ini=compile_scenario(s)['files']['omnetpp.ini']
    assert '*.sender.eth[0].macLayer.queue.buffer.dataCapacity = 2048B' in ini
    assert '*.sender.eth[0].macLayer.queue.buffer.packetCapacity = -1' in ini
    for capacity in [0,-1,1.5,float('inf')]:
        with pytest.raises(ValueError):Buffer(capacity=capacity)


def test_legacy_storage_preserved_until_explicit_conversion():
    data=json.loads((ROOT/'tests/fixtures/legacy-scenarios/line-1.json').read_text())
    s=Scenario.model_validate(data)
    assert s.schema_version==5
    assert all(p.buffer.mode=='per_queue' for n in s.nodes for p in n.ports)
    ini=compile_scenario(s)['files']['omnetpp.ini']
    assert '.buffer.typename' not in ini
    p=s.nodes[0].ports[0];original=[q.capacity for q in p.queues]
    p.buffer=Buffer(capacity=sum(original))
    reopened=Scenario.model_validate_json(s.model_dump_json())
    assert reopened.nodes[0].ports[0].buffer.capacity==sum(original)
    assert [q.capacity for q in reopened.nodes[0].ports[0].queues]==original
    assert reopened.nodes[1].ports[0].buffer.mode=='per_queue'


def test_buffer_drop_branch_attribution(tmp_path):
    from designer.drops import extract_drops
    s=network();s.flows=s.flows[:1];f=s.flows[0];f.receivers=['receiver','other']
    (tmp_path/'results').mkdir()
    (tmp_path/'resolved.json').write_text(json.dumps(dict(paths={f.id:{'receiver':[dict(node='sw',port=1,queue=2)],'other':[dict(node='sw',port=0,queue=2)]}})))
    event=dict(module='Scenario.sw.eth[1].macLayer.queue.buffer',packet_id=1,time=.01,generation=0,flow=f.id,reason=9)
    (tmp_path/'results/queue-drops.jsonl').write_text(json.dumps(event)+'\n'+json.dumps(event)+'\n')
    metrics=dict(flows={f.id+'@receiver':dict(generated=10),f.id+'@other':dict(generated=10)})
    extract_drops(tmp_path,s,dict(confirmed_queue_drops=True),metrics)
    assert metrics['flows'][f.id+'@receiver']['confirmed_drops']==1
    assert metrics['flows'][f.id+'@other']['confirmed_drops']==0
    assert metrics['queue_drop_observations']['unattributed']==0


def test_native_statistics_are_compact_and_retained(tmp_path):
    from designer.retention import compact_metrics
    m='Scenario.sw.eth[0].macLayer.queue.buffer'
    scalars=[dict(module=m,name=name,value=value) for name,value in [('addedPackets:count',10),('bufferLength:last',0),('bufferBitLength:last',0),('bufferLength:max',6),('bufferLength:timeavg',2),('bufferBitLength:max',2000),('bufferBitLength:timeavg',1000),('droppedPacketsQueueOverflow:count',4)]]
    p=tmp_path/'native.json';p.write_text(json.dumps({'run':dict(scalars=scalars,vectors=[])}))
    summaries=extract_buffers(p,dict(buffers=[dict(module=m,capacity=6,unit='packets')]),.04)
    assert summaries[0]['occupancy_packets_max']==6 and summaries[0]['overflow_drops']==4
    assert compact_metrics(dict(buffers=summaries,flows={}))['buffers']==summaries


@pytest.mark.parametrize('unit,capacity',[('packets',6),('bytes',3200)])
def test_shared_buffer_native_execution(tmp_path,monkeypatch,unit,capacity):
    if os.environ.get('TSN_NATIVE_TESTS')!='1':pytest.skip('Requires working opp_env and compiled observer')
    from designer import runner
    monkeypatch.setattr(runner,'DATA',tmp_path);monkeypatch.setattr(runner,'DB',tmp_path/'native.sqlite');runner.init()
    s=network()
    for n in s.nodes:
        for p in n.ports:p.buffer=Buffer(unit=unit,capacity=capacity)
    jid=runner.submit(s,retention='summary');until=time.monotonic()+90
    while runner.job(jid)['status'] in ['queued','validating','running','exporting','extracting'] and time.monotonic()<until:time.sleep(.1)
    row=runner.job(jid)
    if row['status'] not in ['completed','failed','cancelled']:runner.cancel(jid)
    assert row['status']=='completed',row['error']
    m=json.loads((tmp_path/'runs'/jid/'metrics.json').read_text())
    assert sum(b['overflow_drops'] for b in m['buffers'])>0
    assert sum(f['confirmed_drops'] for f in m['flows'].values())>0
    assert m['queue_drop_observations']['unattributed']==0
    for b in m['buffers']:
        assert b['occupancy_packets_final']<=capacity if unit=='packets' else b['occupancy_bits_final']<=capacity*8

def test_unused_buffer_zero_is_inferred_only_with_observed_zero_additions(tmp_path):
    module='Scenario.receiver.eth[0].macLayer.queue.buffer'
    p=tmp_path/'empty.json'
    p.write_text(json.dumps({'run':dict(vectors=[],scalars=[dict(module=module,name='addedPackets:count',value=0)])}))
    result=extract_buffers(p,dict(buffers=[dict(module=module)]),1)
    assert result[0]['occupancy_packets_mean']==0
    p.write_text(json.dumps({'run':dict(vectors=[],scalars=[])}))
    with pytest.raises(ValueError,match='Missing shared-buffer'):extract_buffers(p,dict(buffers=[dict(module=module)]),1)

def test_summary_scalar_rules_match_native_scalar_paths_before_port_suppression():
    import re
    # OMNeT++ uses literal module index brackets; Python fnmatch treats them as character classes.
    def matches(key,pattern):
        expression=re.escape(pattern).replace(r'\*\*','.*').replace(r'\*','[^.]*')
        return re.fullmatch(expression,key) is not None
    result=compile_scenario(network(),recording_profile='optimization')
    rules=[]
    for line in result['files']['omnetpp.ini'].splitlines():
        if '.scalar-recording = ' in line:
            key,value=line.split(' = ',1);rules.append((key,value))
    required=['bufferLength:last','bufferLength:max','bufferLength:timeavg','bufferBitLength:last','bufferBitLength:max','bufferBitLength:timeavg','droppedPacketsQueueOverflow:count','addedPackets:count']
    for buffer in result['manifest']['buffers']:
        for statistic in required:
            full_key=buffer['module']+'.'+statistic+'.scalar-recording'
            assert next(value for pattern,value in rules if matches(full_key,pattern))=='true'
    ordinary='Scenario.sender.eth[0].macLayer.queue.queue[0].queueLength:max.scalar-recording'
    assert next(value for pattern,value in rules if matches(ordinary,pattern))=='false'


def test_missing_native_buffer_data_requires_rerun_not_invented_statistics(tmp_path):
    module='StressLadder.Sw00.eth[0].macLayer.queue.buffer'
    path=tmp_path/'missing.json';path.write_text(json.dumps({'run':dict(vectors=[],scalars=[])}))
    with pytest.raises(ValueError,match='rerun the simulation'):
        extract_buffers(path,dict(buffers=[dict(module=module)]),.3)
