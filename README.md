# CBS Optimizer

How efficiently can a black-box optimizer find Credit-Based Shaper (CBS) `idleSlope` settings that meet traffic deadlines as a Time-Sensitive Networking (TSN) network grows? This framework runs OMNeT++/INET simulations to compare six algorithms on solution quality, simulation cost, scalability and reliability across repeated trials. [Research plan](tcc_plan.pdf)

## Experimental design

- **Networks.** The paper campaign selects 12 of the 17 templates. Five small topologies (chain, star, ring, tree and ladder) each have a stress variant with tighter deadlines and heavier traffic. Two larger stress ladders extend the comparison to 24 and 48 end devices. [Network catalogue](docs/research-templates.md) · [Stress workloads](docs/stress-templates.md)
- **Search.** Bayesian optimization, genetic algorithm, CMA-ES, particle swarm optimization, differential evolution and random search tune selected Class A and B reservations on end-device egress ports. Switches use strict priority. Each trial evaluates the saved idleSlopes within the configured search bounds as its first candidate, counted against the common budget. The original reservations provide a separate baseline.
- **Scoring.** A candidate is feasible when every scored flow/receiver pair has zero deadline misses and zero confirmed drops across the search seeds. Feasible candidates rank by mean completion latency. For bursts, latency runs from generation of the first member to arrival of the last required member. Scoring excludes units generated during warm-up or whose deadlines extend beyond simulation end. [Objective and optimizer settings](docs/optimization-campaigns.md)

## Run a campaign

Simulations use OMNeT++ 6.4.0 and INET 4.7.0 in Cmdenv. From the repository root, install the Python dependencies and preview the two-network cluster pilot:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-optimization.txt
.venv/bin/python -E scripts/cluster_campaign.py preview campaign.slurm.pilot.json
```

The paper configuration specifies 100 candidates per trial and five repetitions per algorithm and network. Follow the cluster guide to build the measurement library, configure Slurm and submit the pilot. [Paper campaign configuration](campaign.slurm.example.json) · [Slurm setup and submission](docs/slurm-campaigns.md)

## Analyze results

The Slurm collector writes CSVs under the batch's `reports/` directory. Use `history.csv` for convergence versus evaluation count, `trials.csv` for comparisons across repetitions, and `flows.csv` for per-flow latency, jitter, deadline misses and drops in baseline and finalist runs. Finalists are evaluated on held-out cases after search. [Measurement definitions](docs/results-pipeline.md)

For interactive scenario editing and local runs, build the web client with `npm --prefix web ci && npm --prefix web run build`, then launch with `TSN_PYTHON=.venv/bin/python scripts/serve.sh`.
