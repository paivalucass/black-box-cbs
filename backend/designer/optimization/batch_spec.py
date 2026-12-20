"""Portable experiment plans and durable, single-writer batch files."""
from contextlib import contextmanager
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import tempfile
from typing import Literal

from pydantic import Field

from ..compiler import COMPILER_VERSION, compile_scenario
from ..measurement import EVALUATION_CONTRACT
from ..schema import Model, Scenario
from .adapters import INITIALIZATION_VERSION
from .campaigns import CampaignOptions, freeze_scenario
from .problem import POLICY_VERSION


class BatchSpec(CampaignOptions):
    networks: list[str] = Field(min_length=1)
    simulation_duration_seconds: float | None = Field(None, gt=0, le=3600)
    validation: Literal['nominal_only', 'nominal_plus_phase_variants'] = 'nominal_plus_phase_variants'
    validation_seeds: list[int] = Field(default_factory=lambda: [101], min_length=1)


class ClusterProfile(Model):
    setup_script: str = Field(min_length=1)
    memory: str = Field(pattern=r'^[1-9][0-9]*[KMGT]?$')
    wall_time: str = Field(pattern=r'^(?:[0-9]+-)?[0-9]+:[0-5][0-9]:[0-5][0-9]$')
    max_parallel: int = Field(ge=1)
    max_array_tasks: int = Field(1000, ge=1)
    account: str | None = Field(None, pattern=r'^[A-Za-z0-9_.-]+$')
    partition: str | None = Field(None, pattern=r'^[A-Za-z0-9_.-]+$')
    scratch_root: str | None = None

    @classmethod
    def load(cls, path):
        profile = cls.model_validate_json(path.read_text())
        profile.setup_script = str((path.parent / profile.setup_script).resolve(strict=True))
        if not Path(profile.setup_script).is_file():
            raise ValueError('setup_script must be a readable shell file')
        if profile.scratch_root:
            profile.scratch_root = str((path.parent / profile.scratch_root).resolve())
        return profile


PROTOCOL = dict(compiler=COMPILER_VERSION, objective=POLICY_VERSION,
                evaluation_contract=EVALUATION_CONTRACT, initialization=INITIALIZATION_VERSION)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def read_json(path):
    return json.loads(path.read_text()) if path.exists() else None


def write_json(path, value):
    """Flush the record, then publish by rename in its destination directory."""
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        try:
            json.dump(value, stream, allow_nan=False, separators=(',', ':'))
            stream.flush()
            os.fsync(stream.fileno())
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


@contextmanager
def lock(path):
    with path.open('a') as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError(f'Another process already holds {path}') from exc
        yield


def verify_deadline_window(scenario):
    # Approximate the first post-warm-up generation from the configured clock.
    # Actual matured counts still come from the simulator.
    clocks = {node.id: 1 + node.clock_drift_ppm * 1e-6 for node in scenario.nodes}
    for flow in scenario.flows:
        rate = clocks[flow.source]
        local_start = flow.start
        if flow.sending_mode != 'once':
            period = flow.burst_period if flow.sending_mode == 'burst' else flow.interval
            periods = max(0, math.ceil((scenario.experiment.warmup * rate - flow.start - 1e-12) / period))
            local_start += periods * period
        start = local_start / rate
        if not (scenario.experiment.warmup - 1e-9 <= start < scenario.experiment.duration
                and start + flow.deadline <= scenario.experiment.duration + 1e-9):
            raise ValueError(f'{scenario.name}/{flow.id}: no generation with an observable deadline')


def phase_variant(scenario, variant_seed):
    variant = scenario.model_copy(deep=True)
    for flow in variant.flows:
        phase_key = hashlib.sha256(f'{variant_seed}/{flow.source}'.encode()).digest()
        # A common offset per sender preserves its relative application phases.
        flow.start += (int.from_bytes(phase_key[:8], 'big') % 500001) * 1e-9
    return variant


def ordered_tasks(networks, spec):
    trials = [(network, algorithm, repeat) for network in networks
              for algorithm in spec.algorithms for repeat in range(spec.repetitions)]
    return dict(
        baseline=[dict(id=f'baseline-{i:04d}', network=i) for i in range(len(networks))],
        trial=[dict(id=f'trial-{index:06d}', network=network['index'], algorithm=algorithm, repeat=repeat,
                    optimizer_seed=spec.optimizer_seed + repeat)
               for index, (network, algorithm, repeat) in enumerate(trials)],
    )


def plan_batch(path, baseline_only=False):
    spec = BatchSpec.model_validate_json(path.read_text())
    sources = [(path.parent / source).resolve(strict=True) for source in spec.networks]
    if len(set(sources)) != len(sources):
        raise ValueError('Duplicate network file')
    networks = []
    for index, (source, configured_path) in enumerate(zip(sources, spec.networks)):
        original = source.read_bytes()
        scenario = Scenario.model_validate_json(original)
        if spec.simulation_duration_seconds is not None:
            scenario.experiment.duration = spec.simulation_duration_seconds
        frozen = freeze_scenario(scenario, spec)
        nominal = Scenario.model_validate(frozen['scenario'])
        verify_deadline_window(nominal)
        variants = {}
        if spec.validation == 'nominal_plus_phase_variants':
            for seed in [8101, 8102]:
                variant = phase_variant(nominal, seed)
                verify_deadline_window(variant)
                compile_scenario(variant)
                variants[f'phase-{seed}'] = variant.model_dump()
        networks.append(dict(index=index, input_file=configured_path,
                             input_sha256=hashlib.sha256(original).hexdigest(),
                             variants=variants, **frozen))

    tasks = ordered_tasks(networks, spec)
    if baseline_only:
        tasks['trial'] = []
    validation_calls_per_trial = (1 + len(networks[0]['variants'])) * len(spec.validation_seeds)
    return dict(version=1, protocol=PROTOCOL, spec=spec.model_dump(), networks=networks, tasks=tasks,
                estimates=dict(trials=len(tasks['trial']),
                               search_calls=len(tasks['trial']) * spec.budget * len(spec.search_seeds),
                               validation_calls=len(tasks['trial']) * validation_calls_per_trial,
                               baseline_calls=len(networks) * (len(spec.search_seeds) + validation_calls_per_trial)))


def load_batch(directory):
    manifest = read_json(directory / 'batch.json')
    if manifest is None or manifest.get('version') != 1:
        raise ValueError(f'Missing or unsupported batch manifest in {directory}')
    data = {key: value for key, value in manifest.items() if key != 'sha256'}
    if digest(data) != manifest.get('sha256'):
        raise ValueError('Batch manifest hash does not match')
    return manifest


def validation_cases(network, spec):
    for case, scenario in [('nominal', network['scenario']), *network['variants'].items()]:
        for seed in spec.validation_seeds:
            yield case, scenario, seed
