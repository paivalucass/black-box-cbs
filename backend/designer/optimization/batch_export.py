"""Incrementally collect paper tables and audit the completion of every task."""
import csv
import json
from contextlib import ExitStack
from datetime import datetime
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from .batch_spec import BatchSpec, lock, read_json, validation_cases, write_json


OBJECTIVE_FIELDS = ('score', 'feasible', 'latency_seconds', 'jitter_seconds', 'violation',
                    'loss_violation', 'constraint_violation')
COST_FIELDS = ('simulation_seconds', 'event_loop_seconds', 'export_seconds', 'extraction_seconds',
               'launch_setup_shutdown_seconds', 'queue_wait_seconds', 'wall_seconds')
PREFIX = ('task', 'network', 'algorithm', 'repeat')
KEY = ('phase', 'case', 'step', 'seed')
WORKER = ('host', 'cpu', 'cpus', 'slurm_job', 'slurm_array', 'slurm_task')
COLUMNS = {
    'trials': (*PREFIX, 'optimizer_seed', 'dimension', 'duration', 'warmup', 'status', 'budget',
               'evaluations', 'search_calls', 'first_feasible', 'first_feasible_seconds',
               'optimizer_seconds', 'best_evaluation', 'best_score', 'best_feasible', 'idle_slopes_bps',
               *('validation_' + key for key in OBJECTIVE_FIELDS)),
    'history': (*PREFIX, 'evaluation', 'elapsed_seconds', 'calls',
                *('candidate_' + key for key in OBJECTIVE_FIELDS),
                *('incumbent_' + key for key in OBJECTIVE_FIELDS)),
    'evaluations': (*PREFIX, *KEY, *OBJECTIVE_FIELDS, *COST_FIELDS, *WORKER, 'attempt', 'artifacts',
                    'confirmed_drops', 'missing_at_horizon', 'excluded_units', 'loss_feasibility'),
    'attempts': (*PREFIX, *KEY, *WORKER, 'attempt', 'status', 'started', 'elapsed_seconds', 'error'),
    'flows': (*PREFIX, *KEY, 'flow', 'receiver', 'pcp', 'measurement_unit', 'packets_per_unit',
              'generated', 'received', 'missing_at_horizon', 'deadline_denominator', 'deadline_misses',
              'deadline_unmatured', 'scored_received', 'scored_missing_at_horizon', 'confirmed_drops',
              'packet_generated', 'packet_received', 'packet_confirmed_drops',
              'latency_mean', 'latency_min', 'latency_max', 'latency_p95', 'latency_p99', 'mean_absolute_ipdv_seconds'),
}
ACCOUNTING_FIELDS = ('JobID', 'Submit', 'Start', 'ElapsedRaw', 'State', 'ExitCode')


def task_status(directory, batch, task):
    status = read_json(directory / 'tasks' / task['id'] / 'status.json')
    if status is None:
        return {'status': 'pending'}
    if status.get('batch') != batch['sha256'] or status.get('task') != task:
        return {'status': 'invalid', 'error': 'Task status has different frozen inputs'}
    return status


def evaluation_key(identity):
    return tuple(identity[key] for key in KEY)


def expected_records(kind, spec, network, summary):
    validation = {(case, seed) for case, _, seed in validation_cases(network, spec)}
    if kind == 'baseline':
        return ({('baseline', 'search', 0, seed) for seed in spec.search_seeds}
                | {('baseline', f'validation-{case}', 0, seed) for case, seed in validation})
    count = summary['evaluations']
    if not 0 < count <= spec.budget:
        raise ValueError('Trial has an invalid candidate count')
    return ({('search', 'nominal', step, seed) for step in range(count) for seed in spec.search_seeds}
            | {('validation', case, 0, seed) for case, seed in validation})


def export_task(writers, directory, batch, spec, kind, task):
    target = directory / 'tasks' / task['id']
    network = batch['networks'][task['network']]
    status = task_status(directory, batch, task)
    base = dict(task=task['id'], network=network['scenario']['name'],
                algorithm=task.get('algorithm'), repeat=task.get('repeat'))
    flow_config = {flow['id']: flow for flow in network['scenario']['flows']}
    count = 0
    keys = set()

    for item in sorted((target / 'evaluations').glob('*')):
        result = read_json(item / 'result.json')
        for path in sorted(item.glob('attempt-*.json')):
            attempt = read_json(path)
            if attempt['identity']['batch'] != batch['sha256'] or attempt['identity']['task'] != task['id']:
                raise ValueError('Attempt belongs to another task or batch')
            # The committed result is authoritative if the worker stopped
            # before updating its attempt status.
            if result and result['attempt'] == attempt['attempt']:
                attempt['status'] = 'completed'
                attempt['error'] = None
            writers['attempts'].writerow(dict(base, **attempt['identity'], **attempt.get('worker', {}),
                                              **{key: attempt.get(key) for key in ['attempt', 'status', 'started', 'elapsed_seconds', 'error']}))
        if result is None:
            continue
        identity = result['identity']
        key = evaluation_key(identity)
        if identity['batch'] != batch['sha256'] or identity['task'] != task['id'] or key in keys:
            raise ValueError('Evaluation belongs to another task or batch, or has a duplicate key')
        keys.add(key)
        count += 1
        context = dict(base, **{key: identity[key] for key in KEY})
        artifacts = item / result['artifacts'] if result.get('artifacts') else None
        if artifacts is not None and not artifacts.is_dir():
            raise ValueError('An evaluation raw artifact directory is missing')
        writers['evaluations'].writerow(dict(context, **result['objective'], **result['cost'],
                                            **result['worker'], attempt=result['attempt'],
                                            artifacts=str(artifacts.relative_to(directory)) if artifacts else None))
        for flow, measurements in result.get('flows', {}).items():
            flow_id = measurements.get('flow_id', flow)
            packets = measurements.get('packet_diagnostics', {})
            latency = measurements['latency_seconds']
            writers['flows'].writerow(dict(
                context, **measurements, flow=flow, pcp=flow_config.get(flow_id, {}).get('pcp'),
                packet_generated=packets.get('generated'), packet_received=packets.get('received'),
                packet_confirmed_drops=packets.get('confirmed_drops'),
                **{'latency_' + key: latency.get(key) for key in ['mean', 'min', 'max', 'p95', 'p99']},
            ))

    state = status['status']
    error = status.get('error')
    summary = read_json(target / 'summary.json') or {}
    checkpoint = read_json(target / 'search.json') if kind == 'trial' else None
    history = checkpoint['history'] if checkpoint else []
    if state == 'completed':
        if not summary or keys != expected_records(kind, spec, network, summary):
            state, error = 'invalid', 'Completed task has missing or unexpected evaluation records'
        elif kind == 'trial' and len(history) != summary['evaluations']:
            state, error = 'invalid', 'Completed trial has inconsistent search history'
    if kind == 'trial':
        for sample in history:
            writers['history'].writerow(dict(
                base, evaluation=sample['evaluation'], elapsed_seconds=sample['elapsed_seconds'],
                calls=sample['evaluation'] * len(spec.search_seeds),
                **{'candidate_' + key: sample['objective'].get(key) for key in OBJECTIVE_FIELDS},
                **{'incumbent_' + key: sample['incumbent'].get(key) for key in OBJECTIVE_FIELDS},
            ))
        first = next((sample for sample in history if sample['objective']['feasible']), {})
        best = summary.get('best') or (checkpoint['best'] if checkpoint else None) or {}
        experiment = network['scenario']['experiment']
        writers['trials'].writerow(dict(
            base, optimizer_seed=task['optimizer_seed'], dimension=network['space']['dimension'],
            duration=experiment['duration'], warmup=experiment['warmup'], status=state, budget=spec.budget,
            evaluations=len(history), search_calls=sum(key[0] == 'search' for key in keys),
            first_feasible=first.get('evaluation'), first_feasible_seconds=first.get('elapsed_seconds'),
            optimizer_seconds=summary.get('optimizer_seconds', checkpoint.get('optimizer_seconds') if checkpoint else None),
            best_evaluation=best.get('evaluation'), best_score=best.get('objective', {}).get('score'),
            best_feasible=best.get('objective', {}).get('feasible'),
            idle_slopes_bps=json.dumps(best['candidate'], sort_keys=True) if best else None,
            **{'validation_' + key: summary.get('validation', {}).get(key) for key in OBJECTIVE_FIELDS},
        ))
    return dict(id=task['id'], kind=kind, status=state, error=error, calls=count)


def export_accounting(directory, output):
    """Slurm accounting is optional at sites that disable or delay sacct."""
    jobs = {entry['job'] for entry in read_json(directory / 'submissions.json') or []}
    with output.open('w', newline='', encoding='utf-8') as stream:
        writer = csv.writer(stream)
        writer.writerow([*ACCOUNTING_FIELDS, 'scheduler_wait_seconds'])
        if not jobs or not shutil.which('sacct'):
            return 0
        command = ['sacct', '--allocations', '--noheader', '--parsable2',
                   '--jobs', ','.join(sorted(jobs)), '--format', ','.join(ACCOUNTING_FIELDS)]
        try:
            result = subprocess.run(command, env={**os.environ, 'TZ': 'UTC', 'SLURM_TIME_FORMAT': 'standard'},
                                    capture_output=True, text=True, timeout=30, check=True)
        except (OSError, subprocess.SubprocessError):
            return 0
        count = 0
        for line in result.stdout.splitlines():
            fields = line.split('|')
            if len(fields) != len(ACCOUNTING_FIELDS):
                continue
            try:
                wait = (datetime.fromisoformat(fields[2]) - datetime.fromisoformat(fields[1])).total_seconds()
            except ValueError:
                wait = None
            writer.writerow([*fields, wait])
            count += 1
        return count


def collect(directory, batch):
    spec = BatchSpec.model_validate(batch['spec'])
    reports = directory / 'reports'
    reports.mkdir(exist_ok=True)
    with lock(reports / 'collect.lock'), tempfile.TemporaryDirectory(prefix='.collect-', dir=reports) as temp:
        staging = Path(temp)
        with ExitStack() as stack:
            writers = {}
            for name, columns in COLUMNS.items():
                stream = stack.enter_context((staging / (name + '.csv')).open('w', newline='', encoding='utf-8'))
                writers[name] = csv.DictWriter(stream, columns, extrasaction='ignore')
                writers[name].writeheader()
            tasks = []
            for kind, entries in batch['tasks'].items():
                for task in entries:
                    try:
                        tasks.append(export_task(writers, directory, batch, spec, kind, task))
                    except (ValueError, KeyError, TypeError) as exc:
                        tasks.append(dict(id=task['id'], kind=kind, status='invalid', error=str(exc), calls=0))
        accounted_jobs = export_accounting(directory, staging / 'scheduler.csv')
        summary = dict(batch=batch['sha256'], complete=all(task['status'] == 'completed' for task in tasks),
                       completed_calls=sum(task['calls'] for task in tasks), scheduler_rows=accounted_jobs, tasks=tasks)
        for path in staging.iterdir():
            path.replace(reports / path.name)
        write_json(reports / 'status.json', summary)
    return summary
