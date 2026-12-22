"""Whole-burst completion and a common observable cohort for every score term."""
import json
import importlib.util
from pathlib import Path
import pytest
from designer.compiler import compile_scenario
from designer.drops import extract_drops
from designer.measurement import EVALUATION_CONTRACT,observable_deadline
from designer.metrics import extract
from designer.optimization.problem import score,aggregate,IncompleteDropMeasurements
from designer.retention import compact_metrics
from designer.schema import Scenario
from designer.optimization.adapters import Adapter,ALGORITHMS

ROOT=Path(__file__).resolve().parents[1]


def scenario(mode='burst',size=10,deadline=.2):
    s=Scenario.model_validate_json((ROOT/'tests/fixtures/legacy-scenarios/line-1.json').read_text())
    s.flows=s.flows[:1];f=s.flows[0]
    f.sending_mode=mode;f.burst_size=size;f.deadline=deadline
    s.experiment.duration=1;s.experiment.warmup=0;s.experiment.record_confirmed_drops=True
    return s


def measure(tmp_path,s,source,receptions,events=(),breakdowns=False,receiver_members=None):
    compiled=compile_scenario(s);manifest=compiled['manifest'];f=s.flows[0];mods=manifest['flow_modules'][f.id]
    vectors=[dict(module=mods['source'],name='packetLengths:vector',time=source,value=[f.payload]*len(source))]
    def identities(module,times,pairs):
        for name,column in [('burstId',0),('memberIndex',1)]:
            vectors.append(dict(module=module,name=name+':vector',time=times,value=[pair[column] for pair in pairs]))
    if f.sending_mode=='burst':
        identities(mods['source'],source,[divmod(i,f.burst_size) for i in range(len(source))])
    scalars=[]
    for receiver,module in mods['receivers'].items():
        observations=receptions.get(receiver,[])
        scalars.append(dict(module=module['sink'],name='packets:count',value=len(observations)))
        if observations:
            vectors.append(dict(module=module['recorder'],name=f'{f.id}:meanBitElapsedTimePerPacket:vector',time=[t+d for t,d in observations],value=[d for t,d in observations]))
            if f.sending_mode=='burst':
                if receiver_members is None:
                    from collections import defaultdict,deque
                    indices=defaultdict(deque)
                    for i,t in enumerate(source):indices[t].append(i)
                    pairs=[divmod(indices[t].popleft(),f.burst_size) for t,d in observations]
                else:
                    pairs=receiver_members[receiver]
                identities(module['recorder'],[t+d for t,d in observations],pairs)
            if breakdowns:
                vectors.append(dict(module=module['recorder'],name=f'{f.id}:meanTotalBitQueueingTimePerPacket:vector',time=[t+d for t,d in observations],value=[d/2 for t,d in observations]))
    path=tmp_path/'native-results.json';path.write_text(json.dumps({'one':dict(vectors=vectors,scalars=scalars)}))
    (tmp_path/'resolved.json').write_text(compiled['files']['resolved.json'])
    (tmp_path/'results').mkdir(exist_ok=True)
    (tmp_path/'results/queue-drops.jsonl').write_text(''.join(json.dumps(e)+'\n' for e in events))
    result=extract(path,s,manifest);extract_drops(tmp_path,s,manifest,result)
    return result


def dropped(s,generation,packet_id,**extra):
    f=s.flows[0]
    return dict(module=f'{s.ned_name}.{f.source}.eth[0].macLayer.queue.buffer',time=generation+.001,
        packet_id=packet_id,flow=f.id,generation=generation,reason=9,**extra)


def test_excluded_packets_never_change_latency_jitter_loss_or_score(tmp_path):
    s=scenario('periodic',deadline=.1);f=s.flows[0];receiver=f.receivers[0]
    # A fast received packet and a confirmed drop both have unobservable deadlines.
    metrics=measure(tmp_path,s,[.1,.4,.92,.95],{receiver:[(.1,.02),(.4,.03),(.92,.001)]},[dropped(s,.95,4)])
    m=metrics['flows'][f.id];result=score(metrics)
    assert m['measurement_unit']=='packet'
    assert m['deadline_denominator']==2 and m['deadline_unmatured']==2
    assert m['latency_seconds']['count']==2 and m['latency_seconds']['mean']==pytest.approx(.025)
    assert m['mean_absolute_ipdv_seconds']==pytest.approx(.01)
    assert m['confirmed_drops']==0 and m['confirmed_drop_ratio']==0
    assert m['scored_missing_at_horizon']==0 and result['feasible']
    assert m['packet_diagnostics']['received']==3 and m['packet_diagnostics']['confirmed_drops']==1
    assert result['missing_at_horizon']==0 and result['excluded_units']==2
    # Changing excluded latency, or omitting the excluded generation, has no effect.
    again=measure(tmp_path,s,[.1,.4],{receiver:[(.1,.02),(.4,.03)]})
    for key in ['score','latency_seconds','jitter_seconds','violation','loss_violation','constraint_violation']:
        assert score(again)[key]==pytest.approx(result[key])


def test_ten_packets_produce_one_completion_sample_and_one_burst_deadline(tmp_path):
    s=scenario();f=s.flows[0]
    metrics=measure(tmp_path,s,[.1]*10,{f.receivers[0]:[(.1,i*.001) for i in range(1,11)]},breakdowns=True)
    m=metrics['flows'][f.id]
    assert metrics['evaluation_contract']==EVALUATION_CONTRACT and metrics['measurement_version']==6
    assert m['measurement_unit']=='burst' and m['packets_per_unit']==10
    assert m['generated']==m['received']==m['deadline_denominator']==1
    assert m['latency_seconds']['count']==1 and m['latency_seconds']['mean']==pytest.approx(.01)
    assert m['latency_trace'][0]['time']==pytest.approx(.11)
    assert m['packet_diagnostics']['latency_seconds']['mean']==pytest.approx(.0055)
    assert m['delay_breakdown_seconds']['queueing']['mean']==pytest.approx(.005)
    assert score(metrics)['feasible']


def test_partial_burst_has_no_latency_and_multiple_drops_count_once(tmp_path):
    s=scenario();f=s.flows[0]
    source=[.1]*10+[.6]*10+[.95]*10
    arrivals=[(.1,i*.001) for i in range(1,11)]+[(.6,i*.001) for i in range(1,9)]+[(.95,.001)]
    events=[dropped(s,.6,11,burst_id=1,member_index=8,burst_start=.6),dropped(s,.6,12,burst_id=1,member_index=9,burst_start=.6),dropped(s,.95,25,burst_id=2,member_index=4,burst_start=.95)]
    metrics=measure(tmp_path,s,source,{f.receivers[0]:arrivals},events)
    m=metrics['flows'][f.id];objective=score(metrics)
    assert m['generated']==3 and m['received']==1 and m['missing_at_horizon']==2
    assert m['deadline_denominator']==2 and m['deadline_unmatured']==1
    assert m['deadline_misses']==1 and m['scored_missing_at_horizon']==1
    assert m['latency_seconds']['count']==1 and m['latency_seconds']['mean']==pytest.approx(.01)
    assert m['confirmed_drops']==1 and m['confirmed_drop_ratio']==.5
    assert m['packet_diagnostics']['confirmed_drops']==3
    assert objective['violation']==objective['loss_violation']==.5
    assert objective['score']==1.5 and not objective['feasible']


def test_single_missing_member_fails_burst_without_inventing_a_drop(tmp_path):
    s=scenario();f=s.flows[0]
    metrics=measure(tmp_path,s,[.1]*10,{f.receivers[0]:[(.1,i*.001) for i in range(1,10)]})
    m=metrics['flows'][f.id]
    assert m['received']==0 and m['latency_seconds']['mean'] is None
    assert m['deadline_misses']==1 and m['confirmed_drops']==0
    assert not score(metrics)['feasible'] and score(metrics)['score']==2


def test_late_last_member_fails_whole_burst_deadline(tmp_path):
    s=scenario(deadline=.005);f=s.flows[0]
    metrics=measure(tmp_path,s,[.1]*10,{f.receivers[0]:[(.1,i*.001) for i in range(1,11)]})
    m=metrics['flows'][f.id]
    assert m['received']==1 and m['deadline_misses']==1
    assert m['latency_seconds']['mean']==pytest.approx(.01)
    assert m['packet_diagnostics']['deadline_misses']==5
    assert not score(metrics)['feasible']


def test_actual_drifted_times_and_warmup_define_bursts_not_nominal_schedule(tmp_path):
    s=scenario(size=3,deadline=.05);f=s.flows[0];f.burst_period=.3;s.experiment.warmup=.2
    metrics=measure(tmp_path,s,[.1]*3+[.23456]*3+[.50123]*3,
        {f.receivers[0]:[(.1,.3)]+[(.23456,d) for d in [.001,.005,.01]]+[(.50123,d) for d in [.002,.01,.03]]})
    m=metrics['flows'][f.id]
    assert m['generated']==m['received']==2
    assert m['latency_seconds']['mean']==pytest.approx(.02)
    assert m['mean_absolute_ipdv_seconds']==pytest.approx(.02)
    assert m['packet_diagnostics']['generated']==6


def test_multicast_burst_is_completed_independently_for_each_receiver(tmp_path):
    s=scenario(size=3);f=s.flows[0];f.receivers=['listener','background']
    metrics=measure(tmp_path,s,[.1]*3,{'listener':[(.1,.001),(.1,.002),(.1,.003)],'background':[(.1,.001),(.1,.002)]})
    assert metrics['flows'][f.id+'@listener']['latency_seconds']['mean']==pytest.approx(.003)
    assert metrics['flows'][f.id+'@background']['latency_seconds']['count']==0
    assert metrics['flows'][f.id+'@background']['deadline_misses']==1
    assert score(metrics)['violation']==.5 and not score(metrics)['feasible']


def test_incomplete_eligible_source_burst_is_an_instrumentation_error(tmp_path):
    s=scenario();f=s.flows[0]
    with pytest.raises(ValueError,match='incomplete source burst'):
        measure(tmp_path,s,[.1]*9,{f.receivers[0]:[]})


def test_exact_deadline_boundary_is_included_in_latency_and_drop_cohort(tmp_path):
    assert observable_deadline(.1,.2,.3)
    assert not observable_deadline(.1000001,.2,.3)
    s=scenario('periodic',deadline=.2);s.experiment.duration=.3;f=s.flows[0]
    metrics=measure(tmp_path,s,[.1],{f.receivers[0]:[]},[dropped(s,.1,1)])
    m=metrics['flows'][f.id]
    assert m['deadline_denominator']==1 and m['confirmed_drops']==1
    assert not score(metrics)['feasible']


def test_no_observable_deadlines_cannot_produce_a_fake_feasible_score(tmp_path):
    s=scenario();f=s.flows[0]
    metrics=measure(tmp_path,s,[.95]*10,{f.receivers[0]:[(.95,.001)]},[dropped(s,.95,5,burst_id=0,member_index=4,burst_start=.95)])
    m=metrics['flows'][f.id]
    assert m['deadline_denominator']==0 and m['latency_seconds']['count']==0 and m['confirmed_drops']==0
    with pytest.raises(ValueError,match='matured'):score(metrics)


def test_unknown_eligible_drop_pauses_but_identified_excluded_drop_does_not(tmp_path):
    s=scenario('periodic',deadline=.1);f=s.flows[0]
    bad=dropped(s,.95,7);bad['module']='unexpected.module'
    metrics=measure(tmp_path,s,[.1,.95],{f.receivers[0]:[(.1,.01)]},[bad])
    assert metrics['queue_drop_observations']['unattributed']==0 and score(metrics)['feasible']
    bad['generation']=.1
    metrics=measure(tmp_path,s,[.1,.95],{f.receivers[0]:[(.1,.01)]},[bad])
    with pytest.raises(IncompleteDropMeasurements):score(metrics)


def test_summary_retains_burst_samples_and_same_objective_without_packet_arrays(tmp_path):
    s=scenario(size=3);f=s.flows[0]
    metrics=measure(tmp_path,s,[.1]*3+[.4]*3,{f.receivers[0]:[(.1,.001),(.1,.002),(.1,.003),(.4,.002),(.4,.003),(.4,.006)]})
    compact=compact_metrics(metrics);m=compact['flows'][f.id]
    assert score(compact)==score(metrics)
    assert sum(bin['count'] for bin in m['latency_histogram']['bins'])==2
    assert 'latency_trace' not in m and 'latency_trace' not in m['packet_diagnostics']
    assert m['packet_diagnostics']['generated']==6
    assert aggregate([metrics,compact])['feasible']


def test_legacy_measurements_cannot_be_silently_scored_under_new_policy(tmp_path):
    s=scenario('periodic');f=s.flows[0]
    metrics=measure(tmp_path,s,[.1],{f.receivers[0]:[(.1,.001)]})
    metrics.pop('evaluation_contract')
    with pytest.raises(ValueError,match='older evaluation contract'):score(metrics)


@pytest.mark.parametrize('algorithm',ALGORITHMS)
def test_whole_burst_objective_is_feedback_for_every_adapter(tmp_path,algorithm):
    dependency='skopt' if algorithm=='bo' else 'pymoo' if algorithm!='random' else 'numpy'
    if not importlib.util.find_spec(dependency):pytest.skip('Install requirements-optimization.txt')
    s=scenario();f=s.flows[0]
    good=measure(tmp_path,s,[.1]*10,{f.receivers[0]:[(.1,i*.001) for i in range(1,11)]})
    bad=measure(tmp_path,s,[.1]*10,{f.receivers[0]:[(.1,.001)]})
    good_score=score(good)['score'];bad_score=score(bad)['score']
    adapter=Adapter(algorithm,4,123,60,starting_proposal=[.84,.16,.7,.3])
    first=adapter.ask();adapter.tell(first,[good_score])
    proposals=adapter.ask();assert proposals and proposals!=first
    adapter.tell(proposals,[bad_score]*len(proposals))
    if algorithm=='bo':assert adapter.engine.yi[0]==good_score
    elif algorithm!='random':assert adapter.engine.opt.get('F').min()==pytest.approx(good_score)
    else:assert adapter.start_score==good_score


def test_new_export_preserves_double_precision_for_matching_deadline_cohort():
    from designer.results import export_command
    manifest=compile_scenario(scenario())['manifest']
    assert 'precision=17' in export_command('opp_scavetool',['a.vec'],'out.json',manifest)
    manifest.pop('evaluation_contract')
    assert 'precision=15' in export_command('opp_scavetool',['a.vec'],'out.json',manifest)


def test_archived_v4_bursts_keep_their_historical_packet_interpretation(tmp_path):
    s=scenario(size=3);f=s.flows[0]
    current=measure(tmp_path,s,[.1]*3,{f.receivers[0]:[(.1,.001),(.1,.002),(.1,.003)]})
    old_manifest=compile_scenario(s)['manifest'];old_manifest.pop('evaluation_contract');old_manifest['measurement_version']=4
    historical=extract(tmp_path/'native-results.json',s,old_manifest)
    assert historical['flows'][f.id]['generated']==3
    assert historical['flows'][f.id]['latency_seconds']['mean']==pytest.approx(.002)
    assert 'evaluation_contract' not in historical
    assert current['flows'][f.id]['generated']==1
    assert current['flows'][f.id]['latency_seconds']['mean']==pytest.approx(.003)


def test_duplicate_is_never_a_substitute_for_a_missing_member(tmp_path):
    s=scenario(size=3);f=s.flows[0];r=f.receivers[0]
    metrics=measure(tmp_path,s,[.1]*3,{r:[(.1,.001),(.1,.002),(.1,.003)]},
                    receiver_members={r:[(0,0),(0,1),(0,1)]})
    m=metrics['flows'][f.id]
    assert m['packet_diagnostics']['duplicates']==1 and m['packet_diagnostics']['received']==2
    assert m['deadline_misses']==1 and m['latency_trace']==[]
    assert not score(metrics)['feasible']


def test_overlapping_bursts_and_delayed_duplicate_use_carried_identity(tmp_path):
    s=scenario(size=2);f=s.flows[0];r=f.receivers[0]
    # Two distinct bursts start at exactly the same time. The final duplicate
    # must not extend burst 0's completion latency.
    pairs=[(1,1),(0,1),(1,0),(0,0),(0,1)]
    metrics=measure(tmp_path,s,[.1]*4,{r:[(.1,d) for d in [.001,.002,.003,.004,.005]]},
                    receiver_members={r:pairs},breakdowns=True)
    m=metrics['flows'][f.id]
    assert [sample['burst_id'] for sample in m['latency_trace']]==[0,1]
    assert [sample['delay'] for sample in m['latency_trace']]==pytest.approx([.004,.003])
    assert [sample['completion_member_index'] for sample in m['latency_trace']]==[0,0]
    assert m['packet_diagnostics']['duplicates']==1
    assert m['delay_breakdown_seconds']['queueing']['mean']==pytest.approx(.00175)


def test_same_time_burst_drops_distinguished_by_id(tmp_path):
    s=scenario(size=2);f=s.flows[0]
    events=[dropped(s,.1,i,burst_id=b,member_index=m,burst_start=.1)
            for i,(b,m) in enumerate([(0,0),(0,0),(1,0)])]
    m=measure(tmp_path,s,[.1]*4,{},events)['flows'][f.id]
    assert m['confirmed_drops']==2
    assert m['packet_diagnostics']['confirmed_drops']==3


def test_spaced_members_use_first_generation_for_deadline_and_warmup(tmp_path):
    s=scenario(size=2,deadline=.15);f=s.flows[0];r=f.receivers[0]
    s.experiment.warmup=.2
    events=[dropped(s,.9,1,burst_id=1,member_index=1,burst_start=.8)]
    m=measure(tmp_path,s,[.1,.22,.8,.9],{r:[(.22,.01),(.8,.01)]},events,
              receiver_members={r:[(0,1),(1,0)]})['flows'][f.id]
    assert m['generated']==m['deadline_misses']==m['confirmed_drops']==1


@pytest.mark.parametrize('bad_pair',[(1,0),(0,3),(0,-1)])
def test_invalid_or_unknown_member_identity_rejected(tmp_path,bad_pair):
    s=scenario(size=3);r=s.flows[0].receivers[0]
    with pytest.raises(ValueError,match='unknown source member|invalid burst identity'):
        measure(tmp_path,s,[.1]*3,{r:[(.1,.001)]},receiver_members={r:[bad_pair]})


def test_v5_archive_retains_timestamp_grouping_and_cannot_update_v4_policy(tmp_path):
    from designer.measurement import TIMESTAMP_CONTRACT
    s=scenario(size=2);f=s.flows[0];r=f.receivers[0]
    measure(tmp_path,s,[.1]*2,{r:[(.1,.001),(.1,.002)]},receiver_members={r:[(0,0),(0,0)]})
    manifest=compile_scenario(s)['manifest']
    manifest.update(measurement_version=5,evaluation_contract=TIMESTAMP_CONTRACT)
    historical=extract(tmp_path/'native-results.json',s,manifest)
    assert historical['flows'][f.id]['received']==1
    assert historical['measurement_version']==5
    with pytest.raises(ValueError,match='older evaluation contract'):
        score(historical)


def test_absent_identity_vectors_fail_instead_of_guessing(tmp_path):
    s=scenario(size=2);f=s.flows[0];r=f.receivers[0]
    measure(tmp_path,s,[.1]*2,{r:[(.1,.001)]})
    path=tmp_path/'native-results.json'
    data=json.loads(path.read_text())
    data['one']['vectors']=[v for v in data['one']['vectors'] if v['name']!='memberIndex:vector']
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError,match='missing or misaligned burst identity'):
        extract(path,s,compile_scenario(s)['manifest'])
