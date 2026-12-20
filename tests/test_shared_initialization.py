"""Equal measured starting point, native feedback and reproducible replay."""
import importlib.util
import json
from pathlib import Path
import pytest
import numpy as np
from designer.optimization.adapters import Adapter,ALGORITHMS,INITIALIZATION_VERSION
from designer.optimization import campaigns
from designer.optimization.problem import SearchSpace
from designer.schema import Scenario
from designer import runner,storage
from designer.measurement import EVALUATION_CONTRACT

ROOT=Path(__file__).resolve().parents[1]

def require(name):
    package='skopt' if name=='bo' else 'pymoo' if name!='random' else 'numpy'
    if not importlib.util.find_spec(package):pytest.skip('Install requirements-optimization.txt')

@pytest.mark.parametrize('name',ALGORITHMS)
def test_all_algorithms_evaluate_common_center_and_use_its_feedback(name):
    require(name)
    a=Adapter(name,4,1000,60)
    first=a.ask();assert first==[[.5]*4]
    a.tell(first,[0.])
    assert a.settings['initialization']==INITIALIZATION_VERSION
    if name=='bo':assert a.engine.Xi==first and a.engine.yi==[0.]
    elif name!='random':assert a.engine.evaluator.n_eval==1
    proposals=a.ask();assert proposals and proposals!=first
    if name in ['ga','de','pso']:
        assert len(proposals)==19
        assert np.array_equal(a.pending[0].X,[.5]*4)
    a.tell(proposals,[1.]*len(proposals))
    if name not in ['bo','random']:
        assert a.engine.evaluator.n_eval==1+len(proposals)
        assert a.engine.opt.get('F').min()==0.

@pytest.mark.parametrize('name',ALGORITHMS)
def test_shared_initialization_replays_deterministically(name):
    require(name)
    a=Adapter(name,4,6,80);history=[]
    for _ in range(3):
        x=a.ask();scores=[float(np.sum((np.asarray(v)-.3)**2)) for v in x]
        history.append((x,scores));a.tell(x,scores)
    b=Adapter(name,4,6,80)
    for proposals,scores in history:
        assert b.ask()==proposals;b.tell(proposals,scores)
    assert b.ask()==a.ask()


def test_shared_center_uses_identical_applied_bandwidth_at_every_sender():
    s=Scenario.model_validate_json((ROOT/'scenarios/15-stress-ladder.json').read_text())
    space=SearchSpace(s);candidate=space.apply([.5]*space.dimension)
    assert len(candidate)==24
    assert all(value==pytest.approx(4.75e6) for value in candidate.values())


def test_worker_counts_common_start_within_budget_for_all_algorithms(tmp_path,monkeypatch):
    for name in ALGORITHMS:require(name)
    monkeypatch.setattr(runner,'DATA',tmp_path);monkeypatch.setattr(runner,'DB',tmp_path/'initial.sqlite')
    runner.init();campaigns.init()
    s=Scenario.model_validate_json((ROOT/'tests/fixtures/legacy-scenarios/line-1.json').read_text())
    sid=storage.save_model(s)['id'];calls=[]
    def simulate(s,candidate=None,retention='full'):
        jid=str(len(calls));calls.append((s.experiment.seed,candidate))
        p=tmp_path/'runs'/jid;p.mkdir(parents=True)
        metric=dict(evaluation_contract=EVALUATION_CONTRACT,queue_drop_observations=dict(unattributed=0),flows={'f':dict(generated=10,received=10,confirmed_drops=0,confirmed_drop_attribution_complete=True,deadline_misses=0,deadline_denominator=10,deadline_unmatured=0,deadline_miss_ratio=0,missing_at_horizon=0,scored_missing_at_horizon=0,latency_seconds=dict(count=10,mean=.001,min=.001,max=.001,p95=.001),mean_absolute_ipdv_seconds=0)})
        (p/'metrics.json').write_text(json.dumps(metric));return jid
    monkeypatch.setattr(runner,'submit',simulate);monkeypatch.setattr(runner,'job',lambda jid:dict(status='completed',error=None))
    cid=campaigns.create(campaigns.CampaignSpec(name='Common start',scenario_ids=[sid],budget=3,repetitions=2,search_seeds=[1,2],validation_seeds=[101]))
    frozen=campaigns.get(cid)['body'];expected=frozen['scenarios'][0]['starting_configuration']
    campaigns.status(cid,'running');campaigns.work(cid)
    row=campaigns.get(cid);assert row['status']=='completed',row['error']
    evaluations=campaigns.evaluations_all(cid)
    search=[e for e in evaluations if e['phase']=='search']
    assert len(search)==6*2*3*2
    for name in ALGORITHMS:
        for repeat in range(2):
            rows=[e for e in search if e['trial']==f's0/{name}/r{repeat}']
            assert len(rows)==6
            for e in rows:
                if e['step']==0:
                    assert e['body']['proposal']==expected['proposal']
                    assert e['body']['candidate']==expected['candidate']
                    assert e['body']['status']=='completed'
            assert row['trials'][f's0/{name}/r{repeat}']['actual_evaluations']==3
    assert len(calls)==87 # 72 search + 12 validation + 3 baseline; no extra start evaluations.


def test_old_initialization_is_not_mixed_with_new_feedback(tmp_path,monkeypatch):
    monkeypatch.setattr(runner,'DATA',tmp_path);monkeypatch.setattr(runner,'DB',tmp_path/'legacy.sqlite')
    runner.init();campaigns.init()
    s=Scenario.model_validate_json((ROOT/'tests/fixtures/legacy-scenarios/line-1.json').read_text());sid=storage.save_model(s)['id']
    cid=campaigns.create(campaigns.CampaignSpec(name='Old protocol',scenario_ids=[sid],algorithms=['random']))
    with runner.connect() as db:
        body=json.loads(db.execute('SELECT body FROM campaigns WHERE id=?',(cid,)).fetchone()['body']);body.pop('initialization')
        db.execute('UPDATE campaigns SET body=? WHERE id=?',(json.dumps(body),cid))
    with pytest.raises(ValueError,match='older initialization'):campaigns.start(cid)
    assert campaigns.get(cid)['status']=='draft'


def test_algorithm_options_cannot_override_shared_start():
    for key in ['x0','sampling','initial','eval_initial_x']:
        with pytest.raises(ValueError,match='starting configuration'):
            campaigns.CampaignSpec(name='Override',scenario_ids=['model'],algorithms=['cmaes'],algorithm_options={'cmaes':{key:[.1]}})
