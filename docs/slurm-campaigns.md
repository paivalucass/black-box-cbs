# CBS campaigns on Slurm

Run these commands from the application checkout on the submission host. Workers use the same search space, shared starting candidate (the saved idleSlopes projected to the configured limits), and objective as the local campaign runner. Each Slurm trial task runs one network, algorithm, and repetition. Each baseline task evaluates the original allocations on one network. The collector runs after the arrays finish.

## Configure and preview

Copy `campaign.slurm.example.json` for the paper batch or use `campaign.slurm.pilot.json` for the two-network cluster pilot. Specify explicit network JSON paths relative to the campaign file. Export an edited model from the GUI as scenario JSON to use it here. The budget counts candidates per trial, including the shared starting candidate. Set `simulation_duration_seconds` to apply the same horizon to all networks, or omit it to use each model's duration. Warm-up comes from each model.

The paper configuration selects 12 networks, six algorithms, and five repetitions. It plans 360 trials and up to 37,128 logical simulator calls. Completed trials may use fewer calls if their optimizer stops early. A retry is recorded as another attempt at the same logical evaluation.

```bash
.venv/bin/python -E scripts/cluster_campaign.py preview campaign.slurm.example.json
.venv/bin/python -E scripts/cluster_campaign.py preview campaign.slurm.pilot.json
```

Search uses the nominal workload with simulator seed 1 by default. Validation uses simulator seed 101 on the nominal workload and two frozen phase variants. Each variant gives every sender a reproducible additional start offset of up to 0.5 ms, shared among that sender's flows. Baselines and finalists use the same cases. Set `validation` to `"nominal_only"` for a smaller check. Optional `search_seeds`, `validation_seeds`, `optimizer_seed`, `cap`, `lower`, `upper`, and `algorithm_options` follow the local campaign settings. Each supplied validation seed runs on every selected validation case.

## Configure the site and submit

Install the Python dependencies from `requirements-optimization.txt` and prepare OMNeT++ 6.4 and INET 4.7. Build the observer once with `scripts/build-campaign-observer.sh` in the working simulator environment. Copy `cluster.slurm.example.json` and `scripts/cluster_setup.example.sh`. Update `setup_script` in your cluster file, with paths relative to that file. The setup runs on the submission host and once per worker. It must expose the simulator directories, the pinned Python virtual environment, and shared libraries. For an installation that requires an active opp_env shell, activate it through the site's runtime setup.

Set `account` or `partition` if required. The example's `memory`, `wall_time`, and `max_parallel` are pilot values. Each task requests one CPU and limits numerical-library threads to one. The launcher splits arrays at `max_array_tasks` and runs array chunks in sequence so they share a concurrency cap. Use a persistent directory visible to all workers for `--out`. Temporary simulation bundles use the configured `scratch_root`, then `SLURM_TMPDIR`, `TMPDIR`, or `/tmp`. The persistent filesystem must support atomic rename and advisory file locks across nodes.

```bash
# Check every network's baseline and validation cases before the full batch.
.venv/bin/python -E scripts/cluster_campaign.py submit campaign.slurm.example.json \
  --cluster cluster.slurm.json --out /shared/cbs/baseline-check --baseline-only

# Exercise all six algorithms past initialization on the small and largest ladder case.
.venv/bin/python -E scripts/cluster_campaign.py submit campaign.slurm.pilot.json \
  --cluster cluster.slurm.json --out /shared/cbs/pilot

.venv/bin/python -E scripts/cluster_campaign.py status /shared/cbs/pilot
```

Review failure reasons, elapsed time, memory use in Slurm accounting, and the CSVs before selecting production resources. During the pilot, interrupt one task, wait for the submitted jobs to leave the queue, then run `retry` and verify that completed calls were reused. The worker responds to the Slurm time-limit signal by recording an interruption. If the task is killed before writing that status, retry still uses its durable checkpoint and evaluation records.

```bash
.venv/bin/python -E scripts/cluster_campaign.py retry /shared/cbs/pilot
.venv/bin/python -E scripts/cluster_campaign.py collect /shared/cbs/pilot

.venv/bin/python -E scripts/cluster_campaign.py submit campaign.slurm.example.json \
  --cluster cluster.slurm.json --out /shared/cbs/paper
```

Use a new output directory for each new submission. A batch freezes the scenarios, variants, experiment settings, task indices and runtime fingerprint. Keep the same checkout and runtime available until the batch finishes. Retry uses the frozen manifest and skips completed tasks. Failed measurements and infrastructure failures are recorded separately from legitimate infeasible configurations.

## Analyze results

The collector writes `reports/trials.csv`, `history.csv`, `evaluations.csv`, `attempts.csv`, and `flows.csv`. Search keeps compact objectives, candidate settings, and timing for every completed simulation. Baselines and finalists additionally keep per-flow metrics and buffer summaries. Setting `retention` to `"full"` adds raw artifacts for baselines and finalist validation. Candidate steps in the evaluation and attempt exports are zero-based, while the convergence history's candidate number is one-based. When `sacct` is available, `scheduler.csv` records queue wait separately from compute time. Rerun collection if accounting has yet to publish the final jobs.

`reports/status.json` indicates whether all expected tasks and records are present. Collection writes the available tables and returns a nonzero exit code for an incomplete batch. Each completed trial also keeps its optimizer settings and final idleSlopes in its task directory.
