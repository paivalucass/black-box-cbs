"""Research batch planning, scheduling, recovery and paper exports."""
import csv
import json
from pathlib import Path
import subprocess

import pytest

from designer import runner, storage
from designer.measurement import EVALUATION_CONTRACT
from designer.optimization import batch_worker, campaigns, cluster
from designer.optimization.batch_export import collect
from designer.optimization.batch_spec import BatchSpec, load_batch, plan_batch, validation_cases, write_json

ROOT = Path(__file__).resolve().parents[1]


def model_metrics(candidate):
    deviation = sum(abs(value - 2e7) for value in (candidate or {}).values())
    latency = .001 + deviation / 1e11
    return dict(
        evaluation_contract=EVALUATION_CONTRACT, queue_drop_observations={'unattributed': 0},
        cost=dict(simulation_seconds=.1, export_seconds=.02, extraction_seconds=.01),
        flows={'control': dict(flow_id='control', receiver='listener', generated=10, received=10,
                               confirmed_drops=0, confirmed_drop_attribution_complete=True, deadline_misses=0,
                               deadline_denominator=10, deadline_unmatured=0, deadline_miss_ratio=0,
                               scored_missing_at_horizon=0, latency_seconds=dict(mean=latency, p95=latency, p99=latency),
                               mean_absolute_ipdv_seconds=0)},
    )


def configured_batch(tmp_path, algorithms=('random',), budget=2, validation='nominal_plus_phase_variants'):
    config = tmp_path / 'campaign.json'
    config.write_text(json.dumps(dict(name='Batch test', networks=[str(ROOT / 'tests/fixtures/legacy-scenarios/line-1.json')],
                                      algorithms=algorithms, budget=budget, repetitions=1, validation=validation)))
    profile = tmp_path / 'cluster.json'
    setup = tmp_path / 'setup.sh'
    setup.write_text('# test setup\n')
    profile.write_text(json.dumps(dict(setup_script='setup.sh', memory='2G', wall_time='00:15:00',
                                       max_parallel=2, max_array_tasks=2)))
    return config, profile


def mock_scheduler(monkeypatch):
    submitted = []
    pending = []
    original_run = subprocess.run

    def execute(command, **kwargs):
        if command[0] == 'squeue':
            return subprocess.CompletedProcess(command, 0, stdout='\n'.join(pending))
        if command[0] != 'sbatch':
            return original_run(command, **kwargs)
        submitted.append(command)
        return subprocess.CompletedProcess(command, 0, stdout=f'{100 + len(submitted)}\n')
    monkeypatch.setattr(cluster.subprocess, 'run', execute)
    monkeypatch.setattr(cluster.shutil, 'which', lambda name: name)
    monkeypatch.setattr(cluster, 'fingerprint_from_setup', lambda setup, algorithms: {'binaries': {}})
    return submitted, pending


def fake_worker_runner(monkeypatch):
    calls = []

    def prepare(scenario, candidate, retention, observer_library):
        job = str(len(calls))
        calls.append((scenario.experiment.seed, candidate, tuple(f.start for f in scenario.flows)))
        directory = runner.DATA / job
        directory.mkdir()
        (directory / 'metrics.json').write_text(json.dumps(model_metrics(candidate)))
        return job, directory, dict(manifest=dict(file_hashes={'omnetpp.ini': 'example'})), []
    monkeypatch.setattr(batch_worker, 'verify_runtime', lambda batch: None)
    monkeypatch.setattr(runner, 'prepare_job', prepare)
    monkeypatch.setattr(runner, 'work', lambda *args: None)
    monkeypatch.setattr(runner, 'job', lambda job: dict(status='completed'))
    return calls


def test_paper_plan_freezes_twelve_models_and_fair_phase_cases():
    batch = plan_batch(ROOT / 'campaign.slurm.example.json')
    assert batch['estimates'] == dict(trials=360, search_calls=36000, validation_calls=1080, baseline_calls=48)
    assert batch == plan_batch(ROOT / 'campaign.slurm.example.json')
    for network in batch['networks']:
        nominal = network['scenario']
        assert nominal['experiment']['duration'] == 1
        saved = {v['key']: v['idle_slope'] for v in network['manifest']['variables']}
        assert network['starting_configuration']['candidate'] == pytest.approx(saved, rel=1e-12)
        cases = list(validation_cases(network, BatchSpec.model_validate(batch['spec'])))
        assert [case for case, _, _ in cases] == ['nominal', 'phase-8101', 'phase-8102']
        for case, variant, _ in cases[1:]:
            offsets = {}
            assert nominal['nodes'] == variant['nodes'] and nominal['links'] == variant['links']
            for original, shifted in zip(nominal['flows'], variant['flows'], strict=True):
                delta = shifted['start'] - original['start']
                assert 0 <= delta <= .0005
                assert delta == pytest.approx(offsets.setdefault(original['source'], delta), abs=1e-14)
                assert {**original, 'start': shifted['start']} == shifted


def test_scheduler_splits_arrays_and_retry_skips_completed_task(tmp_path, monkeypatch):
    submitted, pending = mock_scheduler(monkeypatch)
    config, profile = configured_batch(tmp_path, ('random', 'ga', 'de'))
    directory = tmp_path / 'batch'
    result = cluster.submit(config, profile, directory)
    assert result['arrays'] == ['101', '102', '103']
    assert '--array=0-1%2' in submitted[1]
    assert submitted[2][-1] == '2'
    assert '--dependency=afterany:103' in submitted[-1]
    batch = load_batch(directory)
    pending.append('102|run')
    with pytest.raises(ValueError, match='already has jobs'):
        cluster.retry(directory, batch)
    pending.clear()
    completed = batch['tasks']['trial'][1]
    target = directory / 'tasks' / completed['id']
    target.mkdir()
    write_json(target / 'status.json', dict(batch=batch['sha256'], task=completed, status='completed'))
    cluster.retry(directory, batch)
    assert submitted[-2][-1] == '0,2'
    assert '--array=0-1%2' in submitted[-2]


def test_retry_reuses_committed_candidate_and_export_checks_every_task(tmp_path, monkeypatch):
    mock_scheduler(monkeypatch)
    config, profile = configured_batch(tmp_path)
    directory = tmp_path / 'batch'
    cluster.submit(config, profile, directory)
    batch = load_batch(directory)
    calls = fake_worker_runner(monkeypatch)
    original_write = batch_worker.write_json

    def interrupt_after_evaluation(path, value):
        if path.name == 'search.json' and len(value['history']) == 1:
            raise batch_worker.BatchInterrupted('interrupted after publishing the measurement')
        return original_write(path, value)

    monkeypatch.setattr(batch_worker, 'write_json', interrupt_after_evaluation)
    with pytest.raises(batch_worker.BatchInterrupted):
        batch_worker.worker(directory, batch, 'trial', 0)
    assert len(calls) == 1
    assert not collect(directory, batch)['complete']

    monkeypatch.setattr(batch_worker, 'write_json', original_write)
    batch_worker.worker(directory, batch, 'trial', 0)
    assert len(calls) == 5  # two search calls and three validation cases
    batch_worker.worker(directory, batch, 'baseline', 0)
    summary = collect(directory, batch)
    assert summary['complete'] and summary['completed_calls'] == len(calls) == 9
    with (directory / 'reports/history.csv').open() as stream:
        assert len(list(csv.DictReader(stream))) == 2
    with (directory / 'reports/flows.csv').open() as stream:
        flows = list(csv.DictReader(stream))
    assert len(flows) == 7 and all(float(row['latency_p99']) > 0 for row in flows)
    first = directory / 'tasks/trial-000000/evaluations/search-000000-nominal-1/result.json'
    first.unlink()
    assert not collect(directory, batch)['complete']


@pytest.mark.parametrize('algorithm', ['bo', 'ga', 'cmaes', 'pso', 'de', 'random'])
def test_gui_and_cluster_search_match_past_initialization(tmp_path, monkeypatch, algorithm):
    pytest.importorskip('skopt' if algorithm == 'bo' else 'pymoo' if algorithm != 'random' else 'numpy')
    mock_scheduler(monkeypatch)
    config, profile = configured_batch(tmp_path, (algorithm,), budget=23, validation='nominal_only')
    directory = tmp_path / 'batch'
    cluster.submit(config, profile, directory)
    batch = load_batch(directory)
    fake_worker_runner(monkeypatch)
    batch_worker.worker(directory, batch, 'trial', 0)
    task = directory / 'tasks/trial-000000'
    cluster_rows = [json.loads(path.read_text()) for path in sorted(task.glob('evaluations/search-*/result.json'))]

    gui_data = tmp_path / 'gui'
    gui_data.mkdir()
    monkeypatch.setattr(runner, 'DATA', gui_data)
    monkeypatch.setattr(runner, 'DB', gui_data / 'test.sqlite')
    runner.init()
    scenario = batch_worker.Scenario.model_validate(batch['networks'][0]['scenario'])

    def submit(scenario, candidate=None, retention='full'):
        job = str(len(list((gui_data / 'runs').glob('*'))))
        bundle = gui_data / 'runs' / job
        bundle.mkdir(parents=True)
        (bundle / 'metrics.json').write_text(json.dumps(model_metrics(candidate)))
        return job

    monkeypatch.setattr(runner, 'submit', submit)
    spec = campaigns.CampaignSpec(name='GUI comparison', scenario_ids=[storage.save_model(scenario)['id']],
                                  algorithms=[algorithm], budget=23, repetitions=1, validation_seeds=[101])
    campaign = campaigns.create(spec)
    campaigns.status(campaign, 'running')
    campaigns.work(campaign)
    assert campaigns.get(campaign)['status']=='completed'
    gui_rows = [row for row in campaigns.evaluations_all(campaign) if row['phase']=='search']
    assert len(cluster_rows) == len(gui_rows) == 23
    for headless, gui in zip(cluster_rows, gui_rows, strict=True):
        assert headless['identity']['candidate'] == gui['body']['candidate']
        assert headless['identity']['proposal'] == gui['body']['proposal']
        assert headless['objective']['score'] == gui['body']['objective']['score']
