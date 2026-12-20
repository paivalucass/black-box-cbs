"""Constrained variants must exercise source CBS without unavoidable average overload."""
import json
from pathlib import Path
import pytest
from designer.compiler import compile_scenario
from designer.schema import Scenario
from scripts.generate_research_templates import generate, SCALED_LADDER_PROFILES, STRESS_PROFILES

ROOT=Path(__file__).resolve().parents[1]

@pytest.mark.parametrize('profile',STRESS_PROFILES,ids=lambda p:p.network)
def test_stress_profile_is_reproducible_and_has_reservation_headroom(profile):
    _,s,result,info=next(item for item in generate(only_stress=True) if item[0]==profile)
    assert (ROOT/'scenarios'/profile.filename).read_text()==s.model_dump_json(indent=2)+'\n'
    assert info['active_links']==info['links']
    assert .5<info['max_port_offered_ratio']<.85
    assert info['optimizer_variables']==2*info['devices']
    assert 4000<info['expected_source_packets']<10000
    assert all(f.deadline<.02 for f in s.flows)
    bursts=[f for f in s.flows if f.sending_mode=='burst']
    assert len(bursts)==2*info['devices'] and min(f.burst_size for f in bursts)>=6
    assert s.experiment.duration==.3 and s.experiment.warmup==.06
    rates={(ep.node,ep.port):l.bitrate for l in s.links for ep in [l.a,l.b]}
    nodes={n.id:n for n in s.nodes}
    assert all(rates[n.id,0]==10e6 for n in s.nodes if n.kind=='device')
    assert all(len(n.ports)==1 and len(n.ports[0].queues)==3 for n in s.nodes if n.kind=='device')
    assert all(q.shaper=='sp' for n in s.nodes if n.kind=='switch' for p in n.ports for q in p.queues)
    # This is only an average-load witness, not a simulated deadline guarantee.
    witness={}
    for variable in result['manifest']['variables']:
        node,port,queue=variable['key'].split('/')
        witness[variable['key']]=rates[node,int(port)]*(.4 if queue=='1' else .5)
    assert not compile_scenario(s,witness)['diagnostics']
    for warning in result['diagnostics']:
        assert nodes[warning['object']].kind=='device'


def test_original_models_remain_present_and_stress_uses_the_same_connections():
    for profile in STRESS_PROFILES:
        base_name=profile.filename.replace('stress-','small-')
        base_index=int(profile.filename[:2])-5
        small=ROOT/'scenarios'/(f'{base_index:02d}'+base_name[2:])
        original=Scenario.model_validate_json(small.read_text())
        stress=Scenario.model_validate_json((ROOT/'scenarios'/profile.filename).read_text())
        edges=lambda s:{tuple(sorted([l.a.node,l.b.node])) for l in s.links}
        assert edges(original)==edges(stress)
        assert {n.id for n in original.nodes}=={n.id for n in stress.nodes}


def test_scaled_ladders_preserve_stress_workload_and_exercise_every_link():
    ladder_profiles = [item for item in generate(only_stress=True) if item[0].topology == 'stress_ladder']
    _, base, _, base_info = ladder_profiles[0]
    workload = {(f.pcp, f.payload, f.sending_mode, f.interval, f.burst_size, f.burst_period, f.start, f.deadline)
                for f in base.flows}
    for profile, scenario, result, info in ladder_profiles[1:]:
        assert profile in SCALED_LADDER_PROFILES
        assert info['active_links'] == info['links']
        assert info['max_hops'] == base_info['max_hops']
        assert info['max_port_offered_ratio'] == pytest.approx(base_info['max_port_offered_ratio'], abs=.001)
        hosts = {node.id for node in scenario.nodes if node.kind == 'device'}
        for pcp in {0, 2, 3}:
            flows = [f for f in scenario.flows if f.pcp == pcp]
            assert {f.source for f in flows} == {f.receivers[0] for f in flows} == hosts
            assert len(flows) == len(hosts)
        assert workload == {(f.pcp, f.payload, f.sending_mode, f.interval, f.burst_size, f.burst_period, f.start, f.deadline)
                            for f in scenario.flows}
        assert all(port.buffer.capacity == 72 for node in scenario.nodes for port in node.ports)
        assert len(result['manifest']['variables']) == 2 * len(hosts)
