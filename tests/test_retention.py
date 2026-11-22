"""Keep compact, usable results before deleting successful-run raw observations."""
import json
from pathlib import Path
import pytest
from designer.retention import finish,compact_metrics
from designer.compiler import compile_scenario
from designer.schema import Scenario

ROOT=Path(__file__).resolve().parents[1]

def observations():
    return dict(flows={'f':dict(generated=5,received=5,deadline_misses=0,deadline_denominator=5,latency_seconds=dict(min=.001,max=.003,mean=.002,p95=.003),latency_trace=[dict(time=i,delay=d) for i,d in enumerate([.001,.001,.002,.003,.003])],mean_absolute_ipdv_seconds=.0005,confirmed_drops=0)},traces=[{'large':'vector'}],scalars=[{'large':'scalar'}],cost={'simulation_seconds':.5})

def test_compact_histogram_preserves_samples_and_metrics():
    original=observations();result=compact_metrics(original)
    assert sum(b['count'] for b in result['flows']['f']['latency_histogram']['bins'])==5
    assert sum(b['percentage'] for b in result['flows']['f']['latency_histogram']['bins'])==pytest.approx(100)
    assert result['flows']['f']['latency_seconds']==original['flows']['f']['latency_seconds']
    assert 'latency_trace' not in result['flows']['f'] and 'traces' not in result and 'scalars' not in result
    assert len(original['flows']['f']['latency_trace'])==5 # Caller remains usable for objective extraction.

def test_summary_cleanup_preserves_reproducibility_and_histogram(tmp_path):
    (tmp_path/'results').mkdir()
    raw=['results/a.vec','results/a.sca','results/a.vci','results/link-events-x.json','results/occupancy-x.jsonl','results/queue-drops.jsonl','native-results.json']
    keep=['scenario.json','manifest.json','omnetpp.ini','command.txt','pipeline.json','resolved.json','results/user-note.txt']
    for name in raw+keep:(tmp_path/name).write_text('data')
    (tmp_path/'run.log').write_text('x'*300000)
    finish(tmp_path,observations(),'summary')
    assert all(not (tmp_path/name).exists() for name in raw)
    assert all((tmp_path/name).exists() for name in keep)
    assert (tmp_path/'run.log').stat().st_size<263000
    result=json.loads((tmp_path/'metrics.json').read_text());assert result['flows']['f']['received']==5
    audit=json.loads((tmp_path/'retention.json').read_text());assert audit['status']=='completed' and audit['deleted_files']==7
    finish(tmp_path,result,'summary') # Retry is safe and retains the existing histogram.
    assert json.loads((tmp_path/'metrics.json').read_text())['flows']['f']['latency_histogram']

def test_failed_metric_publication_never_removes_raw_files(tmp_path,monkeypatch):
    from designer import runner
    (tmp_path/'results').mkdir();raw=tmp_path/'results/a.vec';raw.write_text('evidence')
    def fail(*args,**kwargs):raise OSError('disk full')
    monkeypatch.setattr(runner,'write_json',fail)
    with pytest.raises(OSError):finish(tmp_path,observations(),'summary')
    assert raw.read_text()=='evidence'

def test_full_retention_keeps_original_observations(tmp_path):
    raw=tmp_path/'sample.vec';raw.write_text('raw')
    finish(tmp_path,observations(),'full')
    assert raw.exists() and json.loads((tmp_path/'metrics.json').read_text())['traces']

def test_optimization_recording_preserves_apps_disables_port_vectors():
    s=Scenario.model_validate_json((ROOT/'tests/fixtures/legacy-scenarios/line-1.json').read_text());s.experiment.record_link_occupancy=False
    result=compile_scenario(s,recording_profile='optimization');ini=result['files']['omnetpp.ini']
    assert ini.index('**.eth[*].**.vector-recording = false')<ini.index('**.vector-recording = true')
    assert result['manifest']['recording_profile']=='optimization'
    assert not result['manifest']['link_occupancy']['enabled']
