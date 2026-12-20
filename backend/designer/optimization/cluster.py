"""Plan, submit, resume, and collect headless Slurm campaigns."""
import argparse
from collections import Counter
import getpass
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import time

from .. import runner
from .batch_export import collect, task_status
from .batch_spec import ClusterProfile, digest, load_batch, lock, plan_batch, read_json, write_json
from .batch_worker import BatchInterrupted, runtime_fingerprint, sha256_file, worker


LAUNCHER = runner.ROOT / 'scripts/slurm_campaign.sh'


def output_json(value):
    print(json.dumps(value, indent=2, allow_nan=False))


def fingerprint_from_setup(setup, algorithms):
    command = ['bash', str(LAUNCHER), setup, 'fingerprint', *algorithms]
    result = subprocess.run(command, cwd=runner.ROOT, capture_output=True, text=True, timeout=180)
    if result.returncode:
        raise ValueError(f'Cluster setup preflight failed:\n{result.stderr[-4000:]}\n{result.stdout[-2000:]}')
    try:
        # Site setup scripts may print an environment banner before the fingerprint.
        fingerprint = json.loads(result.stdout.strip().splitlines()[-1])
        if not isinstance(fingerprint, dict) or 'binaries' not in fingerprint:
            raise ValueError('Missing runtime fingerprint')
        return fingerprint
    except (ValueError, IndexError) as exc:
        raise ValueError('The cluster setup did not produce a runtime fingerprint') from exc


def submit_job(directory, command, metadata):
    result = subprocess.run(command, capture_output=True, text=True, timeout=60, check=True)
    job = result.stdout.strip().split(';', 1)[0]
    if not job.isdecimal():
        raise ValueError(f'Unexpected sbatch job ID: {result.stdout.strip()}')
    path = directory / 'submissions.json'
    submissions = read_json(path) or []
    submissions.append(dict(metadata, job=job, command=command, submitted=time.time()))
    write_json(path, submissions)
    return job


def schedule(directory, batch, remaining):
    if not any(remaining.values()):
        raise ValueError('No unfinished tasks to submit')
    profile = batch['cluster']
    prefix = f"cbs-{batch['sha256'][:12]}-{digest(str(directory))[:8]}"
    logs = str(directory / 'logs').replace('%', '%%')
    # Numeric IDs and the job-name prefix also identify submissions that were
    # accepted by Slurm just before the submitter was interrupted.
    active = subprocess.run(['squeue', '--noheader', '--user', getpass.getuser(), '--format=%F|%j'],
                            check=True, capture_output=True, text=True, timeout=60).stdout.splitlines()
    known_jobs = {entry['job'] for entry in read_json(directory / 'submissions.json') or []}
    for line in active:
        fields = line.strip().split('|', 1)
        if fields[0] in known_jobs or (len(fields) == 2 and fields[1].startswith(prefix + '-')):
            raise ValueError('This batch already has jobs in Slurm; wait for those jobs to finish before retrying')

    common = ['sbatch', '--parsable', '--nodes=1', '--ntasks=1', '--cpus-per-task=1',
              f"--mem={profile['memory']}", f"--time={profile['wall_time']}", f'--chdir={runner.ROOT}']
    for option in ['partition', 'account']:
        if profile[option]:
            common.append(f'--{option}={profile[option]}')
    launcher = [str(LAUNCHER), profile['setup_script']]
    jobs = []
    limit = profile['max_array_tasks']
    for kind, indices in remaining.items():
        for offset in range(0, len(indices), limit):
            chunk = indices[offset:offset + limit]
            parallel = min(profile['max_parallel'], len(chunk))
            id_map = ','.join(map(str, chunk))
            # A single active array at a time enforces the configured cap
            # even when site array limits require splitting the task list.
            dependency = [f'--dependency=afterany:{jobs[-1]}'] if jobs else []
            command = [*common, *dependency, f'--job-name={prefix}-{kind}',
                       f'--output={logs}/%A_%a.log', '--signal=B:USR1@60',
                       f'--array=0-{len(chunk)-1}%{parallel}',
                       *launcher, 'worker', str(directory), kind, '--indices', id_map]
            jobs.append(submit_job(directory, command, dict(kind=kind, indices=chunk)))
    collector = [*common, f'--dependency=afterany:{jobs[-1]}', f'--job-name={prefix}-collect',
                 f'--output={logs}/%j-collect.log', *launcher, 'collect', str(directory)]
    collection_job = submit_job(directory, collector, dict(kind='collect'))
    return dict(batch_directory=str(directory), arrays=jobs, collector=collection_job)


def submit(config, profile_path, directory, baseline_only=False):
    batch = plan_batch(config, baseline_only=baseline_only)
    profile = ClusterProfile.load(profile_path)
    for command in ['sbatch', 'squeue']:
        if shutil.which(command) is None:
            raise ValueError(f'{command} is required on the Slurm submission host')
    batch['cluster'] = profile.model_dump()
    batch['setup_sha256'] = sha256_file(Path(profile.setup_script))
    batch['runtime'] = fingerprint_from_setup(profile.setup_script, batch['spec']['algorithms'])
    batch['sha256'] = digest(batch)
    directory.mkdir(parents=True)
    (directory / 'tasks').mkdir()
    (directory / 'logs').mkdir()
    write_json(directory / 'batch.json', batch)
    with lock(directory / 'submission.lock'):
        remaining = {kind: list(range(len(tasks))) for kind, tasks in batch['tasks'].items()}
        return schedule(directory, batch, remaining)


def retry(directory, batch):
    with lock(directory / 'submission.lock'):
        remaining = {kind: [index for index, task in enumerate(tasks)
                            if task_status(directory, batch, task)['status'] != 'completed']
                     for kind, tasks in batch['tasks'].items()}
        return schedule(directory, batch, remaining)


def show_status(directory, batch):
    states = Counter(task_status(directory, batch, task)['status']
                     for tasks in batch['tasks'].values() for task in tasks)
    return dict(batch=batch['sha256'], counts=dict(states), estimates=batch['estimates'],
                submissions=read_json(directory / 'submissions.json') or [],
                report=read_json(directory / 'reports' / 'status.json'))


def interrupt(signum, _frame):
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    signal.signal(signal.SIGUSR1, signal.SIG_IGN)
    raise BatchInterrupted(f'Received {signal.Signals(signum).name}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action', required=True)
    preview = commands.add_parser('preview')
    preview.add_argument('config', type=Path)
    preview.add_argument('--baseline-only', action='store_true')
    start = commands.add_parser('submit')
    start.add_argument('config', type=Path)
    start.add_argument('--cluster', type=Path, required=True)
    start.add_argument('--out', type=Path, required=True)
    start.add_argument('--baseline-only', action='store_true')
    for name in ['status', 'retry', 'collect', 'worker']:
        command = commands.add_parser(name)
        command.add_argument('directory', type=Path)
        if name == 'worker':
            command.add_argument('kind', choices=['baseline', 'trial'])
            group = command.add_mutually_exclusive_group(required=True)
            group.add_argument('--index', type=int)
            group.add_argument('--indices')
    commands.add_parser('fingerprint').add_argument('algorithms', nargs='+')
    args = parser.parse_args()
    try:
        if args.action == 'preview':
            batch = plan_batch(args.config, baseline_only=args.baseline_only)
            network_count = len(batch['networks'])
            calls = {key: value // network_count for key, value in batch['estimates'].items() if key.endswith('_calls')}
            output_json(dict(estimates=batch['estimates'], protocol=batch['protocol'],
                             networks=[dict(file=network['input_file'], name=network['scenario']['name'],
                                            active_variables=network['space']['dimension'],
                                            duration=network['scenario']['experiment']['duration'],
                                            warmup=network['scenario']['experiment']['warmup'],
                                            diagnostics=network['diagnostics'], **calls)
                                       for network in batch['networks']]))
        elif args.action == 'submit':
            output_json(submit(args.config.resolve(), args.cluster.resolve(), args.out.resolve(), args.baseline_only))
        elif args.action == 'fingerprint':
            print(json.dumps(runtime_fingerprint(args.algorithms)))
        else:
            directory = args.directory.resolve()
            batch = load_batch(directory)
            if args.action == 'status':
                output_json(show_status(directory, batch))
            elif args.action == 'retry':
                output_json(retry(directory, batch))
            elif args.action == 'collect':
                summary = collect(directory, batch)
                output_json(summary)
                return 0 if summary['complete'] else 1
            else:
                index = args.index
                if args.indices is not None:
                    indices = list(map(int, args.indices.split(',')))
                    position = int(os.environ['SLURM_ARRAY_TASK_ID'])
                    if not 0 <= position < len(indices):
                        raise ValueError('Slurm array index falls outside the submitted task map')
                    index = indices[position]
                signal.signal(signal.SIGTERM, interrupt)
                signal.signal(signal.SIGUSR1, interrupt)
                worker(directory, batch, args.kind, index)
    except BatchInterrupted as exc:
        print(str(exc), file=sys.stderr)
        return 75
    except subprocess.CalledProcessError as exc:
        print(f'{exc.cmd[0]} failed: {exc.stderr or exc}', file=sys.stderr)
        return 1
    except (ValueError, RuntimeError, OSError, KeyError, subprocess.TimeoutExpired) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0
