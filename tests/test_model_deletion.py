"""Deletion must not restore legacy imports or remove immutable experiments."""
import json
from pathlib import Path
import pytest
from designer import runner,storage
from designer.schema import Scenario

@pytest.fixture
def client(tmp_path,monkeypatch):
    monkeypatch.setattr(runner,'DATA',tmp_path);monkeypatch.setattr(runner,'DB',tmp_path/'models.sqlite')
    from designer.api import app
    runner.init()
    return app.test_client()

def model():
    path=Path(__file__).resolve().parents[1]/'tests/fixtures/legacy-scenarios/line-1.json'
    return Scenario.model_validate_json(path.read_text()).model_dump()

def test_delete_model_preserves_campaign_and_job_snapshots(client):
    s=model();id=client.post('/api/scenarios',json=s).json['id']
    from designer.optimization import campaigns
    cid=campaigns.create(campaigns.CampaignSpec(name='Frozen campaign',scenario_ids=[id],algorithms=['random']))
    with runner.connect() as db:db.execute('INSERT INTO jobs VALUES (?,?,?,?,?)',('archived',1,'completed',None,json.dumps(dict(scenario=s))))
    assert client.delete('/api/scenarios/'+id).json['status']=='deleted'
    assert client.get('/api/scenarios/'+id).status_code==404
    assert client.put('/api/scenarios/'+id,json=s).status_code==404
    assert client.get('/api/scenarios').json==[]
    assert campaigns.get(cid)['body']['scenarios'][0]['model_id']==id
    assert json.loads(runner.job('archived')['body'])['scenario']==s
    assert client.delete('/api/scenarios/'+id).status_code==404
    assert client.post('/api/scenarios',json=s).status_code==201 # Name can be reused.

def test_deleted_legacy_model_stays_deleted_after_initialization(client):
    s=model()
    with runner.connect() as db:db.execute('INSERT INTO scenarios VALUES (?,?,?)',('legacy',1,json.dumps(s)))
    runner.init();assert storage.get_model('legacy')
    assert client.delete('/api/scenarios/legacy').status_code==200
    runner.init();runner.init(recover=True)
    assert client.get('/api/scenarios').json==[]
    with runner.connect() as db:assert db.execute('SELECT COUNT(*) FROM scenarios').fetchone()[0]==1
