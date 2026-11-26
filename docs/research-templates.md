# Research network templates

The template menu contains fifteen models: five preserved large topologies, five small models and five constrained stress variants. See [stress profiles 11–15](stress-templates.md) for the additional burst, deadline and bandwidth settings. The table below lists the original ten models. All fifteen place CBS only on end-device egress ports. Switches have strict-priority queues without CBS. Load a template and save a new named simulation to use these settings; existing saved models, historical runs and the supplied automotive reference are not migrated.

## Catalogue

End-device counts exclude switches. Flows count source streams, not multicast receiver paths.

| Template | End devices | Switches | Links | Flows | Burst flows | CBS optimization variables |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 01 Automotive zonal mesh | 48 | 12 | 69 | 198 | 72 | 72 |
| 02 Industrial production | 56 | 14 | 81 | 231 | 84 | 84 |
| 03 Redundant backbone ring | 64 | 16 | 92 | 264 | 96 | 96 |
| 04 Leaf–spine compute fabric | 96 | 16 | 144 | 396 | 144 | 144 |
| 05 Cascaded bottlenecks | 48 | 12 | 59 | 198 | 72 | 72 |
| 06 Small four-switch chain | 8 | 4 | 11 | 10 | 4 | 16 |
| 07 Small aggregation star | 9 | 5 | 13 | 11 | 4 | 18 |
| 08 Small six-switch ring | 10 | 6 | 16 | 13 | 4 | 20 |
| 09 Small seven-switch tree | 11 | 7 | 17 | 13 | 5 | 22 |
| 10 Small eight-switch ladder | 12 | 8 | 22 | 14 | 5 | 24 |

The small networks use 100 Mb/s links and VLAN 10, with sparse periodic and burst traffic. Every end device sends at least one stream. Host00 generates competing Class A, Class B and best-effort streams to exercise all three of its output queues. One additional neighboring flow exercises the otherwise-unused ring edge. Static route validation confirms that every physical link in all ten templates carries configured traffic. Physical cycles use loop-free static forwarding, not flooding or failure-recovery protocols.

The five large topologies preserve their devices, links, VLAN admission, flows, phases, payloads, cable lengths and clock drift. Automotive and industrial backbones use 10 Gb/s core links; ring and fabric trunks use 1 Gb/s links. Cascaded bottlenecks retain two 100 Mb/s transit links among 1 Gb/s trunks. The queue placement and traffic-class mapping changed throughout these templates, so new timing results are not directly equivalent to the former switch-CBS profile.

## Queue and PCP policy

Every end-device output port has exactly three queues:

| Queue index / class | Traffic | Shaper | Initial idleSlope |
| --- | --- | --- | --- |
| 2 / Class A | PCP 3–7 | CBS | 80% of port link rate |
| 1 / Class B | PCP 2 | CBS | 15% of port link rate |
| 0 / Best effort | PCP 0–1 | Strict priority, no CBS | Not applicable |

The PCP→class mapping is `[0, 0, 1, 2, 2, 2, 2, 2]`; class→queue is `[0, 1, 2]`. Higher queue indices retain higher priority. Initial CBS reservations sum to 95% per device port. Each port now has one shared INET PacketBuffer: 384 packets in templates 01–10, or 72 in stress templates, preserving the former total storage. Individual queue capacities are retained for legacy-mode conversion but are inactive in shared mode. See [shared buffers](shared-buffers.md). In the large templates, only CBS queues carrying configured traffic are marked for optimization; the small templates select both CBS queues on every device, preserving their saved settings. In the large models, inactive CBS queues retain their fixed reservation. Consequently a port with only one optimized queue still accounts for the other queue's fixed reservation in campaign bounds.

Switch ports use the same three-class mapping and three queues, all strict priority, with no CBS shaper or selected optimization variables. All emitted CBS idleSlope parameters belong to end devices. This profile is a catalogue choice; the general editor/compiler and legacy regression/reference models continue to support their existing configurations.

Large models retain all eight PCP values and VLANs 10/20/30/40. Their source streams include sensor bursts, safety commands, status, diagnostics, heartbeats and synchronized bulk fan-in. Clock drift remains fixed per node. Small models use PCP 3, 2 and 0 explicitly for A, B and best effort, with 256–1200-byte payloads, three/four-message bursts, and modest periodic traffic. There is no per-flow stop or drain interval.

## Duration and nominal load

| Model | Duration | Warm-up | Design seed | Estimated source packets | Maximum nominal port load |
| --- | ---: | ---: | ---: | ---: | ---: |
| Automotive | 160 ms | 20 ms | 2401 | 25,308 | 81.3% |
| Industrial | 200 ms | 20 ms | 2402 | 36,102 | 73.6% |
| Ring | 180 ms | 20 ms | 2403 | 36,242 | 69.1% |
| Leaf–spine | 120 ms | 12 ms | 2404 | 33,805 | 68.5% |
| Cascaded | 200 ms | 20 ms | 2405 | 16,926 | 117.0% |
| Small chain | 120 ms | 10 ms | 2406 | 395 | 5.9% |
| Small star | 120 ms | 10 ms | 2407 | 413 | 5.9% |
| Small ring | 120 ms | 10 ms | 2408 | 498 | 6.4% |
| Small tree | 120 ms | 10 ms | 2409 | 508 | 9.0% |
| Small ladder | 120 ms | 10 ms | 2410 | 534 | 11.6% |

These are configuration-derived estimates, not measured results or latency/loss guarantees. The cascaded case still overloads a physical port on average. Its previous CBS-reservation warnings no longer apply because transit switches no longer have CBS; the compiler's per-queue load warnings are not a check of aggregate port load.

All templates enable link recording for manual analysis. Campaign Summary retention overrides this to disable packet timelines, and removes raw results after successful extraction. Short defaults keep pilot runs manageable; extend duration and warm-up in a saved simulation for longer studies. Small models are intentionally lightly loaded and are intended for functional checks before stress studies.

## Regenerate and verify

From `black-box-cbs/`, with Python dependencies installed:

```bash
python3 scripts/generate_research_templates.py
python3 scripts/generate_research_templates.py --check
python3 scripts/generate_research_templates.py --seed-base 3000
PYTHONPATH=backend python3 -m pytest -q tests/test_research_templates.py tests/test_native_compiler.py
```

The default seeds are 2401–2415. `--seed-base 3000` uses 3000–3014 and regenerates all fifteen JSON files. `--check` verifies committed JSON without changing it. The generator compiles each model and prints counts, resolved-link use and nominal loads. It does not run Cmdenv or change saved simulations. Design seeds freeze traffic/cable/drift choices; changing only the simulator seed does not regenerate those choices.

Tests verify exact three-queue mappings, CBS placement only on devices, selected-variable placement, route use, API compilation, regeneration and native NED syntax. Native execution remains a host acceptance check in a working `opp_env` environment; the implementation sandbox cannot launch it because of its workspace Git/flake context.

Legacy small networks remain in `tests/fixtures/legacy-scenarios/`; the supplied automotive reference remains in `scenarios/reference/sample-automotive.json`. Neither appears in the template menu, and `sample.ini`/`sample.ned` are untouched.
