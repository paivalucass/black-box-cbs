# CBS stress templates (11–17)

These five templates extend the small chain, star, ring, tree and ladder families without changing any of the existing ten template JSON files. Their end devices and physical connections match the corresponding small model. There are still only three queues per egress port: Class A (queue 2, CBS), Class B (queue 1, CBS) and best effort (queue 0, no CBS). Switches remain strict priority with no CBS.

Each end device now sends three competing flows, one for each class. Both selected CBS parameters on every sender therefore affect generated traffic. The ring also retains one neighbor flow to exercise every physical link. All five use VLAN 10, PCP 3 for A, PCP 2 for B and PCP 0 for best effort.

| Template | Devices / switches | Flows | A burst / period | B burst / period | A deadline | B deadline | Nominal busiest port |
| --- | --- | ---: | --- | --- | --- | --- | ---: |
| 11 Stress chain | 8 / 4 | 24 | 8 packets / 8 ms | 6 packets / 10 ms | 5 ms | 9 ms | 65.9% |
| 12 Stress star | 9 / 5 | 27 | 10 packets / 9 ms | 8 packets / 12 ms | 6 ms | 10 ms | 70.9% |
| 13 Stress ring | 10 / 6 | 31 | 12 packets / 10 ms | 8 packets / 10 ms | 7.5 ms | 12 ms | 82.5% |
| 14 Stress tree | 11 / 7 | 33 | 12 packets / 12 ms | 10 packets / 14 ms | 8 ms | 13 ms | 79.6% |
| 15 Stress ladder | 12 / 8 | 36 | 14 packets / 12 ms | 10 packets / 12 ms | 8.5 ms | 13 ms | 78.1% |

Access links are reduced from 100 Mb/s to **10 Mb/s**. Transit links normally remain 100 Mb/s; the generator slows one to 10 Mb/s only when its predicted offered load in both directions stays below 85% of that rate. This avoids simply creating a permanent aggregate overload which CBS cannot repair. Traffic destinations form a permutation so that one receiver is not forced to accept all senders' offered traffic.

Class A payload is 256 bytes, except tree (320 bytes). Class B payload is 400 bytes, except tree (480 bytes). Best effort sends 1000 bytes every **4 ms**, with deadlines of 12–15 ms. Although a burst's inter-burst period can be longer than an old individual packet period, its multiple packets create a substantially higher effective packet rate. The star and ladder synchronize all senders; the other models use small inter-sender phase offsets while A/B bursts on a given sender share the same phase.

Every egress port has a **72-packet shared buffer**, preserving the former total of 16 A + 24 B + 32 best-effort slots. The classes now share that pool; separate per-class limits are inactive. Regular templates use 384-packet shared pools. The simulation horizon is **300 ms**, including **60 ms warm-up**. Each evaluation generates approximately 4,500–8,200 source packets. The design seeds are 2411–2415. Longer simulation horizons and robustness studies can be configured in saved copies.

## Why idleSlope matters

The initial idleSlopes remain A = 80% and B = 15% of port rate. B's configured average traffic now exceeds that 15% reservation at every sender. Consequently the compiler emits one expected `load exceeds service budget` warning per device. This is a valid stress configuration, not a schema error: the optimizer can reallocate reservation from A to B while respecting the shared 95% cap.

Static checks verify that an alternative allocation of **50% to A and 40% to B** clears the compiler's average queue-load warnings, and aggregate offered load stays below link capacity. This allocation is an average-load witness, not a simulated deadline-feasible solution. It is not fed into the optimizer. Passing average checks does not establish burst-delay bounds, zero drops or achievable deadline feasibility; those need native simulation. Existing sandbox restrictions prevent that verification here.

These cases test whether optimizers can repair B under-reservation while retaining A deadlines, reducing latency and leaving service for best effort. The objective still enforces deadlines for all three traffic classes. Compare convergence, deadline-miss reduction, feasibility rate and held-out results rather than assuming every model has a proven feasible optimum.

## Scaled stress ladders

| Template | End devices | Switches | Links | Flows | Active CBS variables | Simulation / warm-up |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| 16 Stress ladder | 24 | 16 | 46 | 72 | 48 | 1 s / 60 ms |
| 17 Stress ladder | 48 | 32 | 94 | 144 | 96 | 1 s / 60 ms |

These ladders keep the per-device workload, deadlines, 10 Mb/s access links and 72-packet shared buffers of template 15. Static routes carry traffic on every rail link and rung. The paths stay within five links, including the two access links, and the estimated busiest output stays at 78.1% of its link rate. The design seeds are 2416 and 2417.

At the 1 s horizon with those seeds, the baseline allocation of 80% to A and 15% to B missed deadlines and dropped units in both networks. A fixed allocation of 50% to A and 40% to B produced zero scored deadline misses and zero scored drops in both Cmdenv runs. Mean latency across flows at that allocation was 6.657 ms for template 16 and 6.633 ms for template 17.

## Use and regenerate

Load a template numbered 11–17 in the GUI, save it under a simulation name and select it in a campaign. Summary retention limits the storage used by per-packet outputs.

```bash
python3 scripts/generate_research_templates.py --only-stress
python3 scripts/generate_research_templates.py --only-stress --check
PYTHONPATH=backend python3 -m pytest -q tests/test_stress_templates.py
```

`--only-stress` regenerates templates 11–17. The full generator/check supports all seventeen models. Both CBS queues on every stress-template end device carry traffic and are selected for optimization.
