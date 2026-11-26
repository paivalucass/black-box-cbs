# CBS optimization campaigns

Optimization selects idleSlopes for queues marked **Optimize** in the saved model. Campaigns freeze the selected models and compare BO, GA, CMA-ES, PSO, DE and Random Search without modifying saved simulations. All actual simulation and extraction work uses the existing Cmdenv runner.

## Install and start

From `black-box-cbs/`, install the optional numerical dependencies into the same Python environment that runs the backend:

```bash
.venv/bin/pip install -r requirements-optimization.txt
```

Campaign startup automatically builds the passive queue-drop observer through the existing `opp_env` environment if its library is missing. A failed build is reported with its output and saved in `var/campaign-observer-build.log`. You can also build it manually in a genuine OMNeT++/INET environment:

```bash
opp_env shell inet-4.7.0
cd black-box-cbs
sh scripts/build-campaign-observer.sh
```

The resulting `src/libblack_box_cbs.so` is loaded only when confirmed-drop recording is enabled. No bundled INET files are changed. The observer listens to concrete packet queues and writes actual drop events; it never modifies packets or scheduling. Its C++ syntax is verified against the installed headers. Actual building/running in the implementation sandbox failed because `opp_env` cannot open the workspace Git repository. Optional optimizer packages also could not be downloaded here because package-index DNS access is blocked. Native/library acceptance therefore remains a host-side check.

Instrumented exported bundles also require `BLACK_BOX_CBS_ROOT` to point to this application directory when launching their `run.sh`.

Rebuild the Vue frontend with `npm --prefix web run build` and restart the Python server. Open **Optimization**, select saved models and algorithms, and preview the campaign. Review the simulator-call estimate and dimensions, create the frozen campaign, then start it. Failures pause a campaign with the underlying job ID; fix the environment and use Resume to retry. Cancel preserves completed results. Backend restarts interrupt campaigns and require an explicit resume.

**Analysis → Campaign comparisons** provides convergence plots and held-out distributions across optimizer trials. Results remain separated by scenario. Evaluation records open the existing per-run analysis; pending/failed jobs can be inspected in Run Simulation. Full JSON and campaign/trial/evaluation/flow CSV exports remain available for partial campaigns.

## Defaults and objective

Pilot defaults are 100 candidate evaluations, five optimizer repetitions, search seed `[1]`, held-out validation seeds `[101,102,103]`, and all six algorithms. For any five selected scenarios, the maximum is 15,000 search calls, 450 finalist validation calls and 20 shared baseline calls. Population members and initialization count toward the search budget. Repeated candidates are simulated again; there is no cross-evaluation cache. An optimizer that terminates early reports its actual evaluation count. An incomplete final generation is evaluated only up to the budget; remaining population members never receive fabricated feedback.

New campaigns use objective policy `deadline-loss-first-v2`:

- Each flow/receiver is weighted equally, independent of packet rate. All must have matured deadline observations.
- A configuration is feasible only when every flow/receiver has **zero confirmed drops and zero matured deadline misses**, on every search seed. Drop observations must be complete and attributed; unavailable counts or unattributed drops give unknown loss feasibility and pause the campaign without numeric optimizer feedback.
- Feasible scores are `L / (0.001 + L)`, where `L` is the equally weighted mean latency in seconds across flow/receiver pairs and search seeds.
- For each flow/receiver calculate `D = deadline_misses / matured_deadline_packets` and `R = confirmed_drops / generated_packets`. The infeasibility severity is `V = mean(max(D, R))` across pairs, averaged across simulation seeds. Infeasible scores are `1 + V`. Max rather than addition avoids penalizing an expired dropped packet twice. This severity is not a count or probability of distinct failed packets. Feasible configurations always rank first; ties retain the earlier candidate.
- Deadline ratio, drop ratio and combined severity are retained separately in results and CSV exports. Jitter remains a comparison metric. Missing-at-horizon is not a loss constraint: packets may still be queued or in transit. Confirmed drops before their deadlines mature still violate the loss constraint.

Topology, traffic, clocks, routes, buffers and unselected CBS reservations remain fixed. Variables have stable `node/port/queue` keys and deterministic ordering. Queue bounds default to 0.1%–95% of link rate. The sum of selected and fixed CBS reservations cannot exceed 95% per port. Every algorithm uses the same bounded Euclidean projection; both raw proposals and applied bps values are stored. Compiler load warnings are retained and do not prevent congestion experiments.

The baseline uses the original idleSlopes without projecting them. It is measured separately on search and validation seeds and is not fed to optimizers. Each trial's search winner is validated on held-out seeds without changing that winner. Historical `deadline-first-v1` campaigns are not rescored or resumed under v2; create a new campaign. This prevents mixing incompatible feedback in a single optimizer history. Summary-mode runs with unknown loss feasibility retain their raw observations and an `objective-status.json` explanation rather than deleting evidence.

Fixed current traffic is deterministic, so different simulator seeds can produce identical measurements; changing a simulator seed does not regenerate workload inputs.

## Retention and simulation duration

New campaigns default to `"retention": "summary"`. This turns off per-link packet-event capture and suppresses Ethernet port/queue diagnostic vectors and scalars before the broad recording defaults. Required application generation, reception, latency and timing-breakdown observations remain enabled for extraction. The simulator still writes temporary native results: this policy reduces accumulation between evaluations, but is not a peak-disk quota.

After successful extraction and objective validation, the runner atomically publishes compact `metrics.json`. It retains exact computed latency/jitter summaries and percentiles, generation/delivery/missing/drop/deadline counts, delay breakdowns, costs and a fixed 32-bin latency histogram per flow/receiver (one bin for constant latency). It then removes `.vec`, `.sca`, `.vci`, `.elog`, official exported JSON vectors, packet-event/drop files and derived packet timelines. `retention.json` records deletion counts, bytes and any cleanup errors. Generated inputs, manifests, commands and bounded log tails remain reproducible evidence. A failed run or failed summary publication retains raw files. Previously saved run archives are not retroactively pruned.

Summary runs support latency tables, fixed histogram charts and campaign comparisons. They cannot reconstruct packet timelines, change histogram binning, or re-extract different metrics from raw data; rerun with `"retention": "full"` when those are required. The GUI exposes both policies. Manual simulation jobs continue to default to full recording for detailed Analysis.

A campaign inherits **Simulation end** and warm-up from each frozen saved scenario. The horizon is simulated time, not a wall-clock timeout, and includes warm-up. Current template defaults are automotive 0.16 s, industrial 0.20 s, ring 0.18 s, leaf–spine 0.12 s and cascaded 0.20 s. The five small templates each use 0.12 s with 0.01 s warm-up. A new blank model defaults to 1.1 s. Edit the saved model before creating a campaign to change its horizon; all algorithms then evaluate that same horizon. These short template durations are pilot settings, not established convergence or steady-state guarantees.

Candidate budget is the maximum number of tested CBS vectors for each algorithm/scenario/repetition, including initialization. Optimizer repetitions are independent searches using optimizer seed base plus repetition index. Search seeds are simulator seeds used for every candidate; adding seeds multiplies simulation calls. Held-out seeds test the selected winner after search, without providing optimizer feedback. Queue lower/upper fractions bound **idleSlope as a fraction of port link rate**, not queue buffer sizes or packet priorities. With a 100 Mb/s port, bounds 0.001 and 0.95 mean 100 kb/s and 95 Mb/s; the default shared 95% cap includes fixed CBS queues and prevents all selected queues from simultaneously reserving their individual maxima.

## Algorithms and reproducibility

BO uses scikit-optimize's Gaussian-process `Optimizer`, expected improvement, up to 20 random initialization points and acquisition optimization by sampling 2,048 points. GA, DE and PSO use pymoo with population 20 and its pinned library defaults. CMA-ES uses pymoo's CMAES with normalized mean 0.5, sigma 0.25 and its dimension-dependent population. Random Search uses NumPy's seeded uniform generator. The same per-repetition optimizer seed base is used across algorithms; their random streams need not produce identical initial populations.

Advanced JSON options are passed to the selected algorithm constructor. Campaign-controlled seeds, termination and budget cannot be overridden. Effective constructor settings and library metadata are retained; pinned library defaults define unspecified operators. Do not tune one algorithm using held-out measurements and compare it against untuned defaults without documenting a separate study.

SQLite stores campaign specifications and per-seed evaluation records. `var/campaigns/ID/` retains frozen specifications, environment/library hashes, local adapter checkpoints and trial histories. Simulation jobs retain exact generated files and bounded logs. Summary mode retains metrics and histograms; full mode additionally retains raw/scavetool outputs. JSON checkpoints retain seeded ask/tell transcripts and pending generation results. Resume reconstructs the adapter by deterministic replay and rejects divergent proposals. This also supports optimizer implementations whose internal generator objects cannot be serialized. Legacy global random streams are isolated per adapter. Resume requires the same dependency versions and shared-library hashes.

Costs distinguish simulation subprocess time (including environment startup), export, extraction and queue wait. Convergence computation time excludes queue waiting and includes optimizer work. Retry attempts count separately from logical candidate budgets. Unfinished attempts are retried after interruption; completed evaluations are reused during resume only. Independent optimizer trials are the units used for the displayed standard deviation. Five trials are pilot evidence, not a final robustness study.

Confirmed drops are counted by flow and affected receiver branches using the resolved source-rooted paths. Warm-up is applied to packet generation time, retaining burst multiplicity. Unattributed events remain explicit; `confirmed_drop_attribution_complete=false` marks partial attribution. Confirmed queue drops do not include unobserved loss causes. Missing-at-horizon remains separate and may include queued/in-flight packets. There is no source Stop or drain period. Historical measurement-v3 runs remain unchanged; instrumented runs report measurement version 4.

## CLI and HTTP

Create a JSON specification using saved model IDs from `GET /api/scenarios`:

```json
{
  "name": "Pilot CBS comparison",
  "scenario_ids": ["SAVED_MODEL_ID"],
  "algorithms": ["bo", "ga", "cmaes", "pso", "de", "random"],
  "budget": 100,
  "repetitions": 5,
  "optimizer_seed": 1000,
  "search_seeds": [1],
  "validation_seeds": [101, 102, 103],
  "cap": 0.95,
  "lower": 0.001,
  "upper": 0.95,
  "algorithm_options": {}
}
```

```bash
PYTHONPATH=backend python3 -m designer.optimization.campaigns preview campaign.json
PYTHONPATH=backend python3 -m designer.optimization.campaigns create campaign.json
PYTHONPATH=backend python3 -m designer.optimization.campaigns start CAMPAIGN_ID
PYTHONPATH=backend python3 -m designer.optimization.campaigns status CAMPAIGN_ID
PYTHONPATH=backend python3 -m designer.optimization.campaigns resume CAMPAIGN_ID
PYTHONPATH=backend python3 -m designer.optimization.campaigns export CAMPAIGN_ID --output var/comparison
```

Run one campaign-owning backend or CLI process against a data directory. The CLI start command waits until completion or pause. Do not start another campaign-owning process against that directory while the backend is executing campaigns.

HTTP equivalents: `GET/POST /api/campaigns`, `POST /api/campaigns/preview`, `GET /api/campaigns/ID`, `POST /api/campaigns/ID/start|resume|cancel`, `GET /api/campaigns/ID/evaluations?offset=0&limit=100`, and `GET /api/campaigns/ID/export`. Creation freezes inputs; starting performs dependency/observer preflight. Export includes raw per-seed summaries and artifact job IDs so alternate comparison policies can be applied later.

## Validation

```bash
PYTHONPATH=backend python3 -m pytest -q
npm --prefix web test
npm --prefix web run build
TSN_NATIVE_TESTS=1 PYTHONPATH=backend python3 -m pytest -q -k native_campaign_execution
```

Regular tests exercise objective ordering, equal receiver weighting, reservation projection, frozen snapshots, API/export behavior, retry/resume, exact partial-generation budgets, multicast drop branches and deterministic Random Search. Optional dependency tests exercise ask/tell for each external adapter. Native acceptance executes a two-candidate campaign for all six algorithms and verifies measurement-v4 outputs. Neither an optional test skip nor C++ syntax validation establishes successful native execution.

## Runtime

Compiler 3.7 avoids unnecessary statistic chains in Summary mode; the standard server launcher enters opp_env once so evaluation subprocesses inherit it. Optional GUI smoke/pilot presets explicitly reduce budgets for development checks. Research defaults are unchanged. See [runtime measurements and launch instructions](campaign-performance.md).
