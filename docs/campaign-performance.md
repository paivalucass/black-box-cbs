# Campaign runtime and performance

Simulation end is simulated network time, not elapsed wall time. A 300 ms model can process hundreds of thousands of events, then finish and export statistics. In recent saved runs, the simulation subprocess took approximately 18–20 seconds and export about 2 seconds. The Cmdenv event loop itself reported approximately 7–9 seconds; the remaining process time includes environment startup, NED loading, initialization, result writing and shutdown. These are observations of the previous pipeline, not a benchmark of the new changes.

## Enter the environment once

The standard launcher now enters the genuine `opp_env` environment once, before starting the Python backend:

```bash
cd /home/lucas/omnetpp/black-box-cbs
TSN_PYTHON=.venv/bin/python bash scripts/serve.sh
```

All candidate processes inherit that active environment. The runner invokes `opp_run` directly instead of starting a separate Nix/opp_env environment for each evaluation. This requires the working OMNeT++/INET environment already used for manual simulations. It does not fabricate installation-guard variables or rebuild INET. If the backend is already inside a genuine `opp_env` shell, the launcher uses that environment immediately.

For editor-only operation without entering opp_env, use:

```bash
TSN_PYTHON=.venv/bin/python bash scripts/serve.sh --plain
```

In plain mode, simulations launched outside a genuine active environment still pay the existing per-run `opp_env` startup cost. `TSN_DATA_DIR` and paths containing spaces are preserved by the wrapper.

## Reduce recording work

Compiler 3.7's optimization recording profile enables only:

- Source generation vectors and source/sink packet counts needed for cohort accounting.
- Receiver packet elapsed-time vectors and the five timing-breakdown vectors used by the metric extractor. Jitter is already computed from consecutive received delays.
- Shared-buffer occupancy and overflow summaries.
- The existing passive confirmed-drop observer, independent of NED statistics.

Other native statistic chains, throughput filters and histograms are disabled for this profile, rather than generated and deleted afterward. Required vector recording remains enabled: scalar mean/max alone cannot establish per-packet deadlines, warm-up cohorts or the latency distribution. Summary retention still derives its compact histogram and exact summary percentiles before removing raw files. Full/manual recording retains its previous diagnostic behavior.

The network, traffic, CBS, clock settings, generation horizon and `deadline-loss-first-v2` objective are unchanged. No caching, result approximation, simulator parallelism or hidden budget reduction is introduced. The compiler version changes to prevent mixing recording/timing profiles within an existing campaign; create a new campaign after restarting the backend. Existing artifacts remain unchanged.

## Choose a workload size deliberately

With one scenario, six algorithms and one search seed:

| GUI preset | Candidate budget | Optimizer repetitions | Held-out seeds | Maximum simulations |
| --- | ---: | ---: | ---: | ---: |
| Research defaults | 100 | 5 | 3 | 3,094 |
| Pilot comparison | 40 | 1 | 1 | 248 |
| Smoke test | 20 | 1 | 1 | 128 |

Initialization counts against the budget. All algorithms spend candidate 1 on the same saved idleSlope configuration, projected to the configured limits. Smoke mode does not evaluate BO's guided search, because its default 20-point initialization (the common point plus 19 random points) consumes that budget. Pilot/smoke runs are development checks, not substitutes for repeated thesis comparisons. Presets change only candidate budget, optimizer repetition count and validation seeds; selected algorithms/models and search seeds remain unchanged. Additional search seeds multiply candidate simulator calls; retries add calls.

At the old observed cost of roughly 21 seconds per evaluation, a full default single-model campaign takes approximately 18 hours before additional optimizer overhead. Therefore reducing startup overhead helps, but the selected experiment size still matters. Do not reduce traffic or simulation duration only for one algorithm, or compare algorithms using different budgets and label it an equal-budget study.

## Inspect measured costs

Run Simulation's **Execution timings** section reports the process time, Cmdenv event-loop time, remaining launch/setup/shutdown time, export time and whether the process inherited opp_env. Cmdenv's final `Elapsed` value measures the event loop; the residual is not purely environment startup. Timing data is also retained in `timings.json` and successful `metrics.json` cost fields. Older results may lack the new fields.

Runtime improvement must be measured on the working host. Launching native simulations is blocked by the implementation sandbox's workspace Git/flake environment, so no native speedup factor is claimed. Tests verify environment entry/argument handling, statistic whitelist behavior and preservation of extracted scientific metrics.

## Backend Python isolation

The backend interpreter starts with `-E`, ignoring `PYTHONPATH`, `PYTHONHOME` and other Python import settings injected by the simulator environment. A small bootstrap adds only the application backend directory to its import path. The selected virtualenv therefore uses its own matching NumPy extensions, while native child processes retain the original simulator environment. No environment variables are faked to bypass installation checks.

Check the selected interpreter and dependency paths without opening the server:

```bash
TSN_PYTHON=.venv/bin/python scripts/serve.sh --check
```

For a Python-only check outside opp_env, add `--plain --check`. This checks dependency imports, not native simulation availability. A healthy Python 3.10 virtualenv should report NumPy from `.venv/lib/python3.10/site-packages`, not a Python 3.13 Nix package.
