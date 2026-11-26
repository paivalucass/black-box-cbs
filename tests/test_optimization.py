"""Campaign policy, durable accounting and real adapter contracts."""
import json
import time
from pathlib import Path
import importlib.util
import numpy as np
import pytest
from designer import runner,storage
from designer.schema import Scenario
from designer.optimization.problem import SearchSpace,score,aggregate
from designer.optimization import campaigns
from designer.optimization.adapters import Adapter

ROOT=Path(__file__).resolve().parents[1]

def metrics(misses=0,latency=.001):
    return dict(queue_drop_observations=dict(unattributed=0),flows={'control':dict(generated=10,received=10-misses,deadline_denominator=10,deadline_misses=misses,deadline_miss_ratio=misses/10,missing_at_horizon=misses,confirmed_drops=misses,confirmed_drop_attribution_complete=True,latency_seconds=dict(count=10-misses,mean=latency,min=latency,max=latency,p95=latency),mean_absolute_ipdv_seconds=.00001)},cost=dict(simulation_seconds=.01,export_seconds=.001,extraction_seconds=.001))

@pytest.fixture
def model(tmp_path,monkeypatch):
    monkeypatch.setattr(runner,'DATA',tmp_path);monkeypatch.setattr(runner,'DB',tmp_path/'test.sqlite')
    runner.init();campaigns.init()
    s=Scenario.model_validate_json((ROOT/'tests/fixtures/legacy-scenarios/line-1.json').read_text())
    return s,storage.save_model(s)['id']

def test_feasibility_dominates_any_latency_and_missing_observations_fail():
    assert score(metrics(0,100))['score']<score(metrics(1,.000001))['score']
    assert score(metrics(1))['score']<score(metrics(2))['score']
    assert score(metrics(0,.001))['score']<score(metrics(0,.002))['score']
    m=metrics();m['flows']['control']['deadline_denominator']=0
    with pytest.raises(ValueError,match='matured'):score(m)
    assert not aggregate([metrics(),metrics(1)])['feasible']

def test_equal_receiver_weighting():
    m=metrics();m['flows']['background']={**m['flows']['control'],'deadline_denominator':1000,'deadline_misses':1000,'deadline_miss_ratio':1}
    assert score(m)['violation']==.5

def test_projection_and_fixed_reservations(model):
    s,_=model;space=SearchSpace(s)
    candidate=space.apply(np.ones(space.dimension))
    for indices,budget in space.groups:
        fractions=[candidate[space.keys[i]]/space.rates[space.keys[i]] for i in indices]
        assert sum(fractions)<=budget+1e-10
        assert min(fractions)>=.001
    assert candidate==space.apply(np.ones(space.dimension))
    with pytest.raises(ValueError):space.apply([float('nan')]*space.dimension)
    for n in s.nodes:
        for p in n.ports:
            for q in p.queues:
                if q.shaper=='cbs':q.optimize=False;q.idle_slope=1e12
    with pytest.raises(ValueError):SearchSpace(s)

def test_campaign_snapshot_preview_and_api(model):
    s,id=model;spec=campaigns.CampaignSpec(name='pilot',scenario_ids=[id])
    preview=campaigns.preview(spec)
    assert preview['estimates']==dict(search_calls=3000,validation_calls=90,baseline_calls=4)
    cid=campaigns.create(spec)
    s.name='edited';storage.save_model(s,id)
    assert campaigns.get(cid)['body']['scenarios'][0]['scenario']['name']!='edited'
    from designer.api import app
    client=app.test_client()
    assert client.get('/api/campaigns/'+cid).status_code==200
    assert client.get('/api/campaigns/'+cid+'/evaluations').json==[]
    assert client.get('/api/campaigns/'+cid+'/export').status_code==200
    with pytest.raises(ValueError):campaigns.CampaignSpec(name='bad',scenario_ids=[id],search_seeds=[1],validation_seeds=[1])

def test_campaign_budget_resume_and_finalist_separation(model,monkeypatch):
    s,id=model;calls=[]
    def submit(s,candidate=None,retention="full"):
        jid=str(len(calls));calls.append((s.experiment.seed,candidate))
        bundle=runner.DATA/'runs'/jid;bundle.mkdir(parents=True)
        (bundle/'metrics.json').write_text(json.dumps(metrics()))
        return jid
    def job(jid):
        if jid=='4':return dict(status='failed',error='test interruption')
        return dict(status='completed',error=None)
    monkeypatch.setattr(runner,'submit',submit);monkeypatch.setattr(runner,'job',job)
    spec=campaigns.CampaignSpec(name='smoke',scenario_ids=[id],algorithms=['random'],budget=3,repetitions=1,validation_seeds=[101])
    cid=campaigns.create(spec);campaigns.status(cid,'running');campaigns.work(cid)
    assert campaigns.get(cid)['status']=='paused'
    campaigns.status(cid,'running');campaigns.work(cid)
    result=campaigns.get(cid)
    assert result['status']=='completed'
    rows=campaigns.evaluations_all(cid)
    assert len([r for r in rows if r['phase']=='search'])==3
    assert len([r for r in rows if r['phase']=='validation'])==1
    assert len([r for r in rows if r['phase']=='baseline'])==2
    assert len(calls)==7 # six distinct seed evaluations plus one failed attempt
    assert sum(len(r['body']['attempts']) for r in rows)==1
    assert result['trials']['s0/random/r0']['best']['evaluation']==1
    assert result['trials']['s0/random/r0']['actual_evaluations']==3
    assert 'flows.csv' in campaigns.export(cid)
    assert all(r['body']['status']=='completed' for r in rows)

def test_random_adapter_seed():
    a=Adapter('random',4,10,10);b=Adapter('random',4,10,10)
    assert a.ask()==b.ask()
    assert a.ask()==b.ask()
    assert a.ask()!=Adapter('random',4,11,10).ask()

@pytest.mark.parametrize('algorithm',['bo','ga','cmaes','pso','de'])
def test_library_adapter_ask_tell(algorithm):
    if not importlib.util.find_spec('skopt' if algorithm=='bo' else 'pymoo'):pytest.skip('Install requirements-optimization.txt')
    a=Adapter(algorithm,3,7,100)
    for _ in range(3):
        proposals=a.ask();assert proposals
        assert np.isfinite(proposals).all()
        a.tell(proposals,[float(sum((np.asarray(x)-.25)**2)) for x in proposals])

def test_drop_attribution_and_censoring(model,tmp_path):
    from designer.drops import extract_drops
    s,_=model;f=s.flows[0];f.receivers=['a','b'];s.flows=[f]
    paths={f.id:{'a':[dict(node='sw0',port=1,queue=1)],'b':[dict(node='sw0',port=2,queue=1)]}}
    (tmp_path/'resolved.json').write_text(json.dumps(dict(paths=paths)));(tmp_path/'results').mkdir()
    event=dict(module='Scenario.sw0.eth[1].macLayer.queue.queue[1]',packet_id=1,time=.5,flow=f.id,generation=.1,reason=9)
    events=[event,event,{**event,'packet_id':2,'flow':None}]
    (tmp_path/'results/queue-drops.jsonl').write_text('\n'.join(json.dumps(e) for e in events))
    m=dict(flows={f.id+'@a':dict(generated=10),f.id+'@b':dict(generated=10)})
    extract_drops(tmp_path,s,dict(confirmed_queue_drops=True),m)
    assert m['flows'][f.id+'@a']['confirmed_drops']==1
    assert m['flows'][f.id+'@b']['confirmed_drops']==0
    assert m['queue_drop_observations']['unattributed']==1

class BatchAdapter:
    def __init__(self,*args,**kwargs):self.settings={};self.dimension=args[1]
    def ask(self):return [[.1]*self.dimension,[.2]*self.dimension,[.3]*self.dimension,[.4]*self.dimension]
    def tell(self,*args):raise AssertionError('An incomplete generation must never receive invented feedback')

def test_partial_generation_obeys_exact_budget(model,monkeypatch):
    s,id=model;calls=[]
    def submit(s,candidate=None,retention="full"):
        jid=str(len(calls));calls.append(jid);p=runner.DATA/'runs'/jid;p.mkdir(parents=True)
        (p/'metrics.json').write_text(json.dumps(metrics()));return jid
    monkeypatch.setattr(campaigns,'Adapter',BatchAdapter)
    monkeypatch.setattr(runner,'submit',submit);monkeypatch.setattr(runner,'job',lambda jid:dict(status='completed'))
    cid=campaigns.create(campaigns.CampaignSpec(name='partial',scenario_ids=[id],algorithms=['ga'],budget=3,repetitions=1,validation_seeds=[101]))
    campaigns.status(cid,'running');campaigns.work(cid)
    assert campaigns.get(cid)['status']=='completed'
    assert len([r for r in campaigns.evaluations_all(cid) if r['phase']=='search'])==3
    assert len(calls)==6

def test_native_campaign_execution(model):
    import os
    if os.environ.get('TSN_NATIVE_TESTS')!='1':pytest.skip('Requires host opp_env, optimizer dependencies and built observer')
    s,id=model
    cid=campaigns.create(campaigns.CampaignSpec(name='native-six-algorithm',scenario_ids=[id],budget=2,repetitions=1,validation_seeds=[101]))
    campaigns.start(cid);until=time.monotonic()+180
    while campaigns.get(cid)['status']=='running' and time.monotonic()<until:time.sleep(.2)
    row=campaigns.get(cid)
    if row['status']=='running':campaigns.cancel(cid)
    assert row['status']=='completed',row.get('error')
    assert len(row['trials'])==6
    assert all(t['actual_evaluations']==2 for t in row['trials'].values())
    assert all(r['body']['metrics']['measurement_version']==4 for r in campaigns.evaluations_all(cid))

def test_confirmed_drop_before_its_deadline_expires_is_infeasible():
    m=metrics();m['flows']['control'].update(confirmed_drops=1,missing_at_horizon=1,deadline_denominator=9)
    result=score(m)
    assert not result['feasible'] and result['loss_feasibility']=='violated'
    assert result['violation']==0 and result['loss_violation']==.1
    assert result['score']==pytest.approx(1.1)


def test_expired_dropped_packet_is_not_penalized_twice():
    result=score(metrics(1))
    assert result['violation']==.1 and result['loss_violation']==.1
    assert result['constraint_violation']==.1 and result['score']==pytest.approx(1.1)


def test_horizon_missing_is_not_a_loss_constraint():
    m=metrics();m['flows']['control']['missing_at_horizon']=3
    assert score(m)['feasible']
    assert score(m)['loss_violation']==0


@pytest.mark.parametrize('change',['missing_count','missing_flag','partial_flag','unattributed','missing_observer','invalid_count'])
def test_unknown_loss_measurement_never_produces_numeric_feedback(change):
    from designer.optimization.problem import IncompleteDropMeasurements
    m=metrics();f=m['flows']['control']
    if change=='missing_count':f['confirmed_drops']=None
    elif change=='missing_flag':f.pop('confirmed_drop_attribution_complete')
    elif change=='partial_flag':f['confirmed_drop_attribution_complete']=False
    elif change=='unattributed':m['queue_drop_observations']['unattributed']=1
    elif change=='missing_observer':m.pop('queue_drop_observations')
    else:f['confirmed_drops']=float('nan')
    with pytest.raises(IncompleteDropMeasurements,match='unknown'):score(m)


def test_all_validation_seeds_must_be_loss_free():
    m=metrics();m['flows']['control']['confirmed_drops']=1
    result=aggregate([metrics(),m])
    assert not result['feasible'] and result['loss_feasibility']=='violated'
    assert result['violation']==0 and result['loss_violation']==pytest.approx(.05)


def test_unknown_measurement_pauses_campaign_and_can_be_retried(model,monkeypatch):
    s,id=model;calls=[];incomplete=[True]
    def submit(s,candidate=None,retention='full'):
        jid=str(len(calls));calls.append(jid);p=runner.DATA/'runs'/jid;p.mkdir(parents=True)
        m=metrics()
        if incomplete[0]:m['flows']['control']['confirmed_drop_attribution_complete']=False
        (p/'metrics.json').write_text(json.dumps(m));return jid
    monkeypatch.setattr(runner,'submit',submit);monkeypatch.setattr(runner,'job',lambda jid:dict(status='completed',error=None))
    cid=campaigns.create(campaigns.CampaignSpec(name='unknown loss',scenario_ids=[id],algorithms=['random'],budget=1,repetitions=1,validation_seeds=[101]))
    campaigns.status(cid,'running');campaigns.work(cid)
    assert campaigns.get(cid)['status']=='paused'
    row=campaigns.evaluations_all(cid)[0]
    assert row['body']['status']=='measurement_incomplete'
    assert row['body']['objective']['feasible'] is None
    assert row['body']['objective']['loss_feasibility']=='unknown'
    assert 'score' not in row['body']['objective']
    incomplete[0]=False;campaigns.status(cid,'running');campaigns.work(cid)
    assert campaigns.get(cid)['status']=='completed'
    assert len(calls)==5 # Baseline two seeds, one candidate, one validation, one incomplete attempt.


def test_old_objective_campaign_is_not_silently_rescored(model):
    s,id=model
    cid=campaigns.create(campaigns.CampaignSpec(name='historical',scenario_ids=[id],algorithms=['random']))
    with runner.connect() as db:
        body=json.loads(db.execute('SELECT body FROM campaigns WHERE id=?',(cid,)).fetchone()['body'])
        body['objective']='deadline-first-v1';db.execute('UPDATE campaigns SET body=? WHERE id=?',(json.dumps(body),cid))
    with pytest.raises(ValueError,match='older objective'):campaigns.start(cid)
    assert campaigns.get(cid)['body']['objective']=='deadline-first-v1'

def test_zero_loss_candidate_beats_faster_dropping_candidate():
    dropping=metrics(latency=.000001)
    dropping['flows']['control']['confirmed_drops']=1
    assert score(metrics(latency=10))['score']<score(dropping)['score']


def test_unknown_summary_keeps_raw_evidence_before_cleanup(model,monkeypatch):
    from designer.optimization.problem import IncompleteDropMeasurements
    from designer import drops,buffers
    s,_=model;bundle=runner.DATA/'runs/guard';(bundle/'results').mkdir(parents=True)
    raw=bundle/'results/a.vec';raw.write_text('raw evidence')
    exported=bundle/'native-results.json';exported.write_text('{}')
    with runner.connect() as db:db.execute('INSERT INTO jobs VALUES (?,?,?,?,?)',('guard',0,'extracting',None,'{}'))
    m=metrics();m['flows']['control']['confirmed_drop_attribution_complete']=False
    monkeypatch.setattr(runner,'native_outputs',lambda bundle:[])
    monkeypatch.setattr(runner,'extract',lambda *args:m)
    monkeypatch.setattr(drops,'extract_drops',lambda *args:None)
    monkeypatch.setattr(buffers,'extract_buffers',lambda *args:[])
    monkeypatch.setattr(runner,'process_link_occupancy',lambda *args:{})
    body=dict(scenario=s.model_dump(),manifest={},retention='summary')
    with pytest.raises(IncompleteDropMeasurements):runner.process_results('guard',bundle,body)
    assert raw.exists() and exported.exists()
    status=json.loads((bundle/'objective-status.json').read_text())
    assert status['loss_feasibility']=='unknown' and status['feasible'] is None
    assert not (bundle/'retention.json').exists()

def test_old_recording_compiler_cannot_resume_with_new_generated_settings(model):
    _,sid=model
    cid=campaigns.create(campaigns.CampaignSpec(name='old recording',scenario_ids=[sid],algorithms=['random']))
    with runner.connect() as db:
        body=json.loads(db.execute('SELECT body FROM campaigns WHERE id=?',(cid,)).fetchone()['body'])
        body['scenarios'][0]['manifest']['compiler_version']='3.5'
        db.execute('UPDATE campaigns SET body=? WHERE id=?',(json.dumps(body),cid))
    with pytest.raises(ValueError,match='outdated'):campaigns.start(cid)
    assert campaigns.get(cid)['status']=='draft'
