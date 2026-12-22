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

The runner loads `src/libblack_box_cbs.so` for burst traffic or confirmed-drop recording. It builds the library if it is missing or its sources have changed. The library provides the tagged burst source, receiver recorder and passive queue-drop observer. INET supplies Ethernet forwarding, queueing and scheduling.

Instrumented exported bundles also require `BLACK_BOX_CBS_ROOT` to point to this application directory when launching their `run.sh`.

Rebuild the Vue frontend with `npm --prefix web run build` and restart the Python server. Open **Optimization**, select saved models and algorithms, and preview the campaign. Review the simulator-call estimate and dimensions, create the frozen campaign, then start it. Failures pause a campaign with the underlying job ID; fix the environment and use Resume to retry. Cancel preserves completed results. Backend restarts interrupt campaigns and require an explicit resume.

**Analysis → Campaign comparisons** provides convergence plots and held-out distributions across optimizer trials. Results remain separated by scenario. Evaluation records open the existing per-run analysis; pending/failed jobs can be inspected in Run Simulation. Full JSON and campaign/trial/evaluation/flow CSV exports remain available for partial campaigns.

In both Optimization and Campaign comparisons, convergence now plots each evaluated candidate as a point alongside the best-so-far line. Filled points are feasible; hollow points are infeasible. Objective score is the default metric so failed constraints remain visible even when latency is unavailable. Latency points include measurable infeasible candidates; the latency line shows only feasible winners. The latest-evaluated/best comparison table shows candidate numbers, feasibility, scores, latency and deadline/drop/combined violation ratios. Pending simulator seeds are labelled separately and receive no invented score. Expand **Compare applied CBS idleSlopes** to compare the latest proposed candidate (including one still running) with the winner, in Mb/s after projection to port limits. This view works with existing campaign records after rebuilding the frontend and restarting the backend; it does not change scoring, budgets or optimizer feedback.

## Defaults and objective

Pilot defaults are 100 candidate evaluations, five optimizer repetitions, search seed `[1]`, held-out validation seeds `[101,102,103]`, and all six algorithms. For any five selected scenarios, the maximum is 15,000 search calls, 450 finalist validation calls and 20 shared baseline calls. Population members and initialization count toward the search budget. Repeated candidates are simulated again; there is no cross-evaluation cache. An optimizer that terminates early reports its actual evaluation count. An incomplete final generation is evaluated only up to the budget; remaining population members never receive fabricated feedback.

New campaigns use objective policy `explicit-burst-members-v4`, compiler 3.9, and measurement version 6 (`explicit-burst-members-v1` evaluation contract):

- A delivery unit is one whole burst for burst traffic, or one packet for periodic/once traffic. Each flow/receiver is weighted equally, independent of packet rate or burst size. All must have at least one unit with an observable deadline.
- Every score component uses the same cohort: unit generation is after warm-up and `unit start + deadline <= simulation end`. Units whose deadlines fall after the end are excluded from latency, jitter, deadline misses and both the loss numerator and denominator, even if they already arrived or were confirmed dropped. Their traffic still runs and affects the network normally.
- A burst contributes exactly one latency: `last member arrival - first member generation`. All configured members must arrive at that receiver to produce a sample. A matured incomplete burst is one deadline miss; a complete burst finishing late is also one miss. Several dropped members count as one dropped burst per receiver. Missing members never produce a partial-burst latency. The source tags each packet with its flow, burst ID and member index. Each receiver counts the first arrival of each distinct member. Clock drift and reordered or repeated arrivals preserve this identity. Incomplete eligible source bursts fail measurement validation.
- A configuration is feasible only when every flow/receiver has **zero dropped scored units and zero scored deadline misses**, on every search seed. Drop observations must be complete and attributed; unavailable counts or unattributed eligible drops give unknown loss feasibility and pause the campaign without numeric optimizer feedback.
- Feasible scores are `L / (0.001 + L)`, where `L` is the equally weighted mean completion latency in seconds across flow/receiver pairs and search seeds. Jitter uses consecutive complete scored units, without bridging missing units. Burst delay breakdowns refer to the packet that completes each eligible burst.
- For each flow/receiver calculate `D = deadline_misses / scored_units` and `R = dropped_scored_units / scored_units`, where `scored_units` is the matured deadline denominator. The infeasibility severity is `V = mean(max(D, R))` across pairs, averaged across simulation seeds. Infeasible scores are `1 + V`. This severity is not a probability of distinct failed deliveries. Feasible configurations always rank first; ties retain the earlier candidate.
- `measurement_unit` identifies packet or burst counts. `generated`, `received` and `missing_at_horizon` describe all post-warm-up units; `deadline_unmatured` reports excluded units. `scored_received`, `scored_missing_at_horizon`, completion-latency samples and `confirmed_drops` refer only to the scored cohort. Raw packet counts, packet latency summaries and all attributed physical packet drops remain under `packet_diagnostics`; they never update optimizers. The Analysis table labels both views. Flow CSV exports include unit type and diagnostic packet counts.

For example, a ten-packet burst generated at 100 ms whose last packet arrives at 108 ms has one 8 ms completion-latency sample. If only nine members arrive before simulation end and the burst deadline has passed, it has no latency sample and counts as one deadline miss. If the burst deadline falls after simulation end, the entire burst is excluded from all scoring.

Topology, traffic, clocks, routes, buffers and unselected CBS reservations remain fixed. Variables have stable `node/port/queue` keys and deterministic ordering. Queue bounds default to 0.1%–95% of link rate. The sum of selected and fixed CBS reservations cannot exceed 95% per port. Every algorithm uses the same bounded Euclidean projection; both raw proposals and applied bps values are stored. Compiler load warnings are retained and do not prevent congestion experiments.

The baseline uses the original idleSlopes without projecting them. It is measured separately on search and validation seeds and is not fed to optimizers. Each trial's search winner is validated on held-out seeds without changing that winner. Historical v1–v3 campaigns use different measurement contracts; restart the backend and create a new campaign. Existing archives keep their original interpretation. Summary archives have no individual arrival observations, so they cannot reconstruct whole-burst completion and must be rerun. Summary-mode runs with unknown loss feasibility retain raw observations and an `objective-status.json` explanation.

Fixed current traffic is deterministic, so different simulator seeds can produce identical measurements; changing a simulator seed does not regenerate workload inputs.

## Retention and simulation duration

New campaigns default to `"retention": "summary"`. This turns off per-link packet-event capture and suppresses Ethernet port/queue diagnostic vectors and scalars before the broad recording defaults. Required application generation, reception, latency and timing-breakdown observations remain enabled for extraction. The simulator still writes temporary native results: this policy reduces accumulation between evaluations, but is not a peak-disk quota.

After successful extraction and objective validation, the runner atomically publishes compact `metrics.json`. It retains completion-latency/jitter summaries and percentiles, unit delivery/deadline/drop counts, packet diagnostics, delay breakdowns, costs and a fixed 32-bin completion-latency histogram per flow/receiver (one bin for constant latency). A burst contributes one histogram sample. It then removes `.vec`, `.sca`, `.vci`, `.elog`, official exported JSON vectors, packet-event/drop files and derived packet timelines. `retention.json` records deletion counts, bytes and any cleanup errors. Generated inputs, manifests, commands and bounded log tails remain reproducible evidence. A failed run or failed summary publication retains raw files. Previously saved run archives are not retroactively pruned.

Summary runs support latency tables, fixed histogram charts and campaign comparisons. They cannot reconstruct packet timelines, change histogram binning, or re-extract different metrics from raw data; rerun with `"retention": "full"` when those are required. The GUI exposes both policies. Manual simulation jobs continue to default to full recording for detailed Analysis.

A campaign inherits **Simulation end** and warm-up from each frozen saved scenario. The horizon is simulated time, not a wall-clock timeout, and includes warm-up. Current template defaults are automotive 0.16 s, industrial 0.20 s, ring 0.18 s, leaf–spine 0.12 s and cascaded 0.20 s. The five small templates each use 0.12 s with 0.01 s warm-up. A new blank model defaults to 1.1 s. Edit the saved model before creating a campaign to change its horizon; all algorithms then evaluate that same horizon. These short template durations are pilot settings, not established convergence or steady-state guarantees.

Candidate budget is the maximum number of tested CBS vectors for each algorithm/scenario/repetition, including initialization. Optimizer repetitions are independent searches using optimizer seed base plus repetition index. Search seeds are simulator seeds used for every candidate; adding seeds multiplies simulation calls. Held-out seeds test the selected winner after search, without providing optimizer feedback. Queue lower/upper fractions bound **idleSlope as a fraction of port link rate**, not queue buffer sizes or packet priorities. With a 100 Mb/s port, bounds 0.001 and 0.95 mean 100 kb/s and 95 Mb/s; the default shared 95% cap includes fixed CBS queues and prevents all selected queues from simultaneously reserving their individual maxima.

## Algorithms and reproducibility

Every algorithm evaluates the saved scenario's CBS idleSlopes as **candidate 1**, under initialization protocol `shared-saved-idleslopes-v1`. The selected reservations are expressed as fractions of the port bitrate, normalized to the queue bounds, and projected to the per-port cap using the same mapping as subsequent candidates. Under the default bounds, a stress port starts with its saved 80% Class A and 15% Class B reservations. If saved reservations exceed the configured limits, the starting candidate is projected into the search space. The frozen campaign stores the normalized proposal and the applied bps values.

Each algorithm/repetition simulates this point using the same search-seed schedule and receives its measured objective. It counts once within that trial's candidate budget. The separate original-model baseline still measures the unmodified model, including its validation cases. It can differ from candidate 1 when the search-space limits require projection. All search evaluations have their own measured results.

BO receives this point and score as its first observation. Its default initialization contains up to 20 observations total: the common point followed by up to 19 random points, then Gaussian-process expected-improvement search with acquisition optimization by sampling 2,048 points. GA, DE and PSO use pymoo populations of 20: the common point occupies one member, its measured score is reused within that population, and the remaining 19 members are sampled normally. CMA-ES receives the common point's score as its native x0 evaluation, then searches with sigma 0.25 and its dimension-dependent population. Random Search records the common point first, then uses NumPy's seeded uniform generator. The same per-repetition optimizer seed base is used across algorithms; subsequent proposals follow their own methods and need not match.

Advanced JSON options are passed to the selected algorithm constructor. Campaign-controlled seeds, termination, budget and shared initialization cannot be overridden. Effective constructor settings and library metadata are retained; pinned library defaults define unspecified operators. Do not tune one algorithm using held-out measurements and compare it against untuned defaults without documenting a separate study.

Restart the backend and create a new campaign to use saved idleSlope initialization. Previous campaigns retain their recorded initialization protocol and results for inspection and export. Resuming a campaign requires the same initialization version because replay depends on the original proposal sequence.

SQLite stores campaign specifications and per-seed evaluation records. `var/campaigns/ID/` retains frozen specifications, environment/library hashes, local adapter checkpoints and trial histories. Simulation jobs retain exact generated files and bounded logs. Summary mode retains metrics and histograms; full mode additionally retains raw/scavetool outputs. JSON checkpoints retain seeded ask/tell transcripts and pending generation results. Resume reconstructs the adapter by deterministic replay and rejects divergent proposals. This also supports optimizer implementations whose internal generator objects cannot be serialized. Legacy global random streams are isolated per adapter. Resume requires the same dependency versions and shared-library hashes.

Costs distinguish simulation subprocess time (including environment startup), export, extraction and queue wait. Convergence computation time excludes queue waiting and includes optimizer work. Retry attempts count separately from logical candidate budgets. Unfinished attempts are retried after interruption; completed evaluations are reused during resume only. Independent optimizer trials are the units used for the displayed standard deviation. Five trials are pilot evidence, not a final robustness study.

Confirmed drops are attributed by flow and affected receiver branches using resolved source-rooted paths. Measurement v6 deduplicates dropped units by flow, burst ID and affected receiver. The observer records the member index and burst start time on every tagged drop. Unattributed eligible events remain explicit; `confirmed_drop_attribution_complete=false` marks partial attribution. Queue-drop observations do not cover unobserved loss causes. Total missing units and raw packet diagnostics can include queued/in-flight traffic; the optimizer's reported missing count uses scored units only. There is no source Stop or drain period. Historical measurement-v1–v5 archives remain unchanged.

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

Regular tests exercise objective ordering, equal receiver weighting, reservation projection, frozen snapshots, API/export behavior, retry/resume, exact partial-generation budgets, multicast drop branches and deterministic Random Search. Deadline-cohort tests cover excluded received/dropped packets, incomplete/late bursts, drifted source times, warm-up, exact boundary deadlines, receiver-specific completion, burst histograms and unchanged scores after summary retention. Optional dependency tests feed actual extracted whole-burst scores through all six adapters. Native acceptance executes a two-candidate campaign for all six algorithms and verifies measurement-v6 outputs. Neither an optional test skip nor C++ syntax validation establishes successful native execution.

## Runtime

Compiler 3.9 records two additional integer vectors at each burst source and receiver, `burstId` and `memberIndex`. Summary retention removes the vectors after scoring. JSON export uses 17-digit precision for the new contract, matching the drop observer's timestamps. The standard server launcher enters opp_env once so evaluation subprocesses inherit it. Optional GUI smoke/pilot presets explicitly reduce budgets for development checks. Research defaults are unchanged. See [runtime measurements and launch instructions](campaign-performance.md).
