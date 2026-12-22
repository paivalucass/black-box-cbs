"""One independent baseline or optimizer trial, with durable evaluation records."""
from contextlib import contextmanager
import hashlib
import importlib.metadata
import os
from pathlib import Path
import platform
import shutil
import sys
import tempfile
import time

from .. import runner
from ..schema import Scenario
from .adapters import Adapter, dependencies
from .batch_spec import BatchSpec, PROTOCOL, lock, read_json, validation_cases, write_json
from .problem import IncompleteDropMeasurements, SearchSpace, aggregate_scores, score
from .trial import COMPUTE_STAGES, new_search, run_search


class BatchInterrupted(KeyboardInterrupt):
    pass


class EvaluationFailed(RuntimeError):
    def __init__(self, kind, message):
        super().__init__(message)
        self.kind = kind


def sha256_file(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def observer_library():
    return Path(os.environ.get('TSN_OBSERVER_LIBRARY', runner.ROOT / 'src/libblack_box_cbs.so')).resolve()


def runtime_fingerprint(algorithms):
    try:
        omnet = Path(os.environ['OMNETPP_ROOT'])
        inet = Path(os.environ['INET_ROOT'])
    except KeyError as exc:
        raise ValueError(f'The cluster setup script must set {exc.args[0]}') from exc
    if not (omnet.is_absolute() and inet.is_absolute()):
        raise ValueError('OMNETPP_ROOT and INET_ROOT must be absolute')
    files = {
        'opp_run': omnet / 'bin/opp_run',
        'opp_scavetool': omnet / 'bin/opp_scavetool',
        'oppsim': omnet / 'lib/liboppsim.so',
        'oppenvir': omnet / 'lib/liboppenvir.so',
        'INET': inet / 'src/libINET.so',
        'observer': observer_library(),
    }
    for name, path in files.items():
        if not path.is_file() or not os.access(path, os.X_OK if name.startswith('opp_') else os.R_OK):
            raise ValueError(f'Cluster runtime cannot access {name} at {path}; install the runtime and build the observer before submission')
    packages = dependencies(algorithms)
    names = ['pydantic', 'pydantic-core', 'scipy', 'threadpoolctl']
    if 'bo' in algorithms:
        names += ['scikit-learn', 'joblib']
    packages.update({name: importlib.metadata.version(name) for name in names})
    sources = [path for path in (runner.ROOT / 'backend/designer').rglob('*') if path.suffix in {'.py', '.ned'}]
    sources += list((runner.ROOT / 'src').glob('*.ned'))
    sources += [runner.ROOT / 'scripts' / name for name in ['cluster_campaign.py', 'slurm_campaign.sh']]
    return dict(python=sys.version.split()[0], architecture=platform.machine(),
                protocol=PROTOCOL, packages=packages,
                binaries={name: sha256_file(path) for name, path in files.items()},
                inputs={str(path.relative_to(runner.ROOT)): sha256_file(path) for path in sorted(sources)})


def verify_runtime(batch):
    profile = batch['cluster']
    if batch['protocol'] != PROTOCOL:
        raise ValueError('Batch uses a different compiler, objective or optimizer initialization')
    if sha256_file(Path(profile['setup_script'])) != batch['setup_sha256']:
        raise ValueError('Cluster setup script differs from the frozen batch')
    if runtime_fingerprint(batch['spec']['algorithms']) != batch['runtime']:
        raise ValueError('Cluster runtime differs from the frozen batch')


@contextmanager
def local_runner(scratch_root):
    root = scratch_root or os.environ.get('SLURM_TMPDIR') or os.environ.get('TMPDIR') or '/tmp'
    with tempfile.TemporaryDirectory(prefix='cbs-trial-', dir=root) as work:
        old_data, old_db = runner.DATA, runner.DB
        runner.DATA = Path(work)
        runner.DB = runner.DATA / 'jobs.sqlite3'
        try:
            runner.init()
            yield
        finally:
            runner.DATA, runner.DB = old_data, old_db


def host_metadata():
    cpu = platform.processor() or None
    cpuinfo = Path('/proc/cpuinfo')
    if cpuinfo.exists():
        for line in cpuinfo.read_text(errors='replace').splitlines():
            if line.startswith('model name'):
                cpu = line.split(':', 1)[-1].strip()
                break
    return dict(host=platform.node(), cpu=cpu, cpus=os.environ.get('SLURM_CPUS_PER_TASK', '1'),
                slurm_job=os.environ.get('SLURM_JOB_ID'), slurm_array=os.environ.get('SLURM_ARRAY_JOB_ID'),
                slurm_task=os.environ.get('SLURM_ARRAY_TASK_ID'))


def preserve_diagnostics(bundle, directory):
    directory.mkdir(exist_ok=True)
    for name in ['run.log', 'export.log', 'processing.log', 'pipeline.json', 'objective-status.json']:
        path = bundle / name
        if not path.exists():
            continue
        with path.open('rb') as stream:
            stream.seek(max(0, path.stat().st_size - 65536))
            (directory / name).write_bytes(stream.read())


class EvaluationStore:
    def __init__(self, directory, full_validation, batch_hash):
        self.directory = directory
        self.full_validation = full_validation
        self.batch_hash = batch_hash
        self.metadata = host_metadata()

    def evaluate(self, phase, step, case, seed, scenario, candidate, proposal=None):
        directory = self.directory / 'evaluations' / f'{phase}-{step:06d}-{case}-{seed}'
        directory.mkdir(parents=True, exist_ok=True)
        record_path = directory / 'result.json'
        identity = dict(batch=self.batch_hash, task=self.directory.name, phase=phase, step=step, case=case, seed=seed,
                        proposal=proposal, candidate=candidate)
        previous = read_json(record_path)
        if previous is not None:
            if previous['identity'] != identity:
                raise ValueError(f'Evaluation inputs differ on replay at {directory.name}')
            return previous

        attempts = sorted(directory.glob('attempt-*.json'))
        if attempts:
            last = read_json(attempts[-1])
            if last['status'] == 'running':
                write_json(attempts[-1], dict(last, status='interrupted', error='Worker exited before committing the evaluation'))
        attempt = len(attempts) + 1
        attempt_name = f'attempt-{attempt:06d}'
        attempt_path = directory / f'{attempt_name}.json'
        started = time.monotonic()
        attempt_record = dict(identity=identity, attempt=attempt, status='running', worker=self.metadata, started=time.time())
        write_json(attempt_path, attempt_record)

        bundle = None
        try:
            model = Scenario.model_validate(scenario)
            model.experiment.seed = seed
            full = self.full_validation and phase != 'search'
            job, bundle, body, command = runner.prepare_job(model, candidate, 'full' if full else 'summary', observer_library())
            runner.work(job, bundle, body, command)
            row = runner.job(job)
            if row['status'] != 'completed':
                stages = read_json(bundle / 'pipeline.json') or {}
                measurement = (bundle / 'objective-status.json').exists() or stages.get('stages', {}).get('metrics', {}).get('status') == 'failed'
                raise EvaluationFailed('invalid_measurement' if measurement else 'run_failed', row['error'])
            metrics = read_json(bundle / 'metrics.json')
            objective = score(metrics)
            record = dict(identity=identity, objective=objective, cost=metrics['cost'],
                          attempt=attempt, worker=self.metadata, input_hashes=body['manifest']['file_hashes'])
            if phase != 'search':
                record['flows'] = {
                    key: {field: value for field, value in flow.items() if field != 'latency_trace'}
                    for key, flow in metrics['flows'].items()
                }
                record['buffers'] = metrics.get('buffers', [])
            if full:
                with tempfile.TemporaryDirectory(prefix='.artifacts-', dir=directory) as staging:
                    shutil.copytree(bundle, Path(staging) / 'bundle')
                    os.rename(Path(staging) / 'bundle', directory / attempt_name)
                record['artifacts'] = attempt_name
            write_json(record_path, record)
            write_json(attempt_path, dict(attempt_record, status='completed', elapsed_seconds=time.monotonic() - started))
            return record
        except (Exception, KeyboardInterrupt) as exc:
            if isinstance(exc, KeyboardInterrupt):
                kind = 'interrupted'
            elif isinstance(exc, EvaluationFailed):
                kind = exc.kind
            elif isinstance(exc, IncompleteDropMeasurements):
                kind = 'invalid_measurement'
            else:
                kind = 'worker_error'
            write_json(attempt_path, dict(attempt_record, status=kind, error=str(exc), elapsed_seconds=time.monotonic() - started))
            if bundle is not None:
                preserve_diagnostics(bundle, directory / f'{attempt_name}-logs')
            raise
        finally:
            if bundle is not None:
                shutil.rmtree(bundle, ignore_errors=True)


def evaluate_fixed_cases(store, network, spec, candidate, baseline):
    observations = []
    if baseline:
        for seed in spec.search_seeds:
            observations.append(store.evaluate('baseline', 0, 'search', seed, network['scenario'], None))
    for case, scenario, seed in validation_cases(network, spec):
        phase = 'baseline' if baseline else 'validation'
        case_id = f'validation-{case}' if baseline else case
        observations.append(store.evaluate(phase, 0, case_id, seed, scenario, candidate))
    return observations


def run_trial(directory, task, network, spec, store):
    scenario = Scenario.model_validate(network['scenario'])
    space = SearchSpace(scenario, spec.cap, spec.lower, spec.upper)
    algorithm = task['algorithm']
    adapter = Adapter(algorithm, space.dimension, task['optimizer_seed'], spec.budget, spec.algorithm_options.get(algorithm),
                      starting_proposal=network['starting_configuration']['proposal'])
    checkpoint = directory / 'search.json'
    state = read_json(checkpoint) or new_search()

    def candidate_result(step, proposal, candidate):
        rows = [store.evaluate('search', step, 'nominal', seed, network['scenario'], candidate, proposal)
                for seed in spec.search_seeds]
        return (aggregate_scores([row['objective'] for row in rows]),
                sum(row['cost'].get(stage, 0) for row in rows for stage in COMPUTE_STAGES))

    run_search(adapter, space, spec.budget, state, network['starting_configuration']['proposal'],
               candidate_result, lambda current: write_json(checkpoint, current), lambda: None)
    held_out = evaluate_fixed_cases(store, network, spec, state['best']['candidate'], baseline=False)
    return dict(best=state['best'], evaluations=state['n'], settings=adapter.settings,
                optimizer_seconds=state['optimizer_seconds'], validation=aggregate_scores([row['objective'] for row in held_out]))


def worker(directory, batch, kind, index):
    tasks = batch['tasks'][kind]
    if not 0 <= index < len(tasks):
        raise ValueError(f'Invalid {kind} array index {index}')
    task = tasks[index]
    network = batch['networks'][task['network']]
    target = directory / 'tasks' / task['id']
    target.mkdir(parents=True, exist_ok=True)
    with lock(target / 'worker.lock'):
        status_file = target / 'status.json'
        previous = read_json(status_file)
        if previous and previous['status'] == 'completed':
            return
        status = dict(task=task, kind=kind, batch=batch['sha256'], worker=host_metadata(), started=time.time())
        write_json(status_file, dict(status, status='running'))
        try:
            verify_runtime(batch)
            spec = BatchSpec.model_validate(batch['spec'])
            store = EvaluationStore(target, spec.retention == 'full', batch['sha256'])
            with local_runner(batch['cluster']['scratch_root']):
                if kind == 'baseline':
                    results = evaluate_fixed_cases(store, network, spec, None, baseline=True)
                    summary = dict(evaluations=len(results))
                else:
                    summary = run_trial(target, task, network, spec, store)
            write_json(target / 'summary.json', summary)
            write_json(status_file, dict(status, status='completed', finished=time.time()))
        except (Exception, KeyboardInterrupt) as exc:
            reason = exc.kind if isinstance(exc, EvaluationFailed) else 'worker_error'
            write_json(status_file, dict(status, status='interrupted' if isinstance(exc, KeyboardInterrupt) else 'failed',
                                         reason=reason, error=str(exc), finished=time.time()))
            raise
