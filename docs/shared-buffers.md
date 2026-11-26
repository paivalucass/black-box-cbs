# Shared egress buffers

Schema version 5 and Ethernet compiler 3.6 support INET's native optional `PacketBuffer` inside both `Ieee8021qTimeAwareShaper` and `PriorityQueue`. Every output port has its own storage pool shared by that port's class queues. Different output ports, including ports of the same switch, do not share capacity. No bundled INET files are modified.

## GUI and models

Open a device under **Build Simulation → Topology**, then its output-port configuration. Choose **Shared across this port's queues**, select packets or bytes, and set the capacity. Three-queue templates retain Class A/CBS at queue 2, Class B/CBS at queue 1 and unshaped best effort at queue 0. Switch queues stay strict priority without CBS.

All fifteen templates now use shared storage, preserving each port's previous total packet capacity: 384 packets for regular templates, 72 for stress templates. Pooling changes which classes can use spare storage and therefore can change timing and losses even when total capacity is identical.

Existing schema-v1–v4 models are interpreted as **Separate buffer per queue (legacy)** and normalized to version 5 without changing that behavior. Select shared mode explicitly to convert a saved model. Conversion starts with the sum of its existing queue capacities. Those individual capacities remain stored and reappear when switching back. New ports default to shared storage. Campaign snapshots and archived bundles are not rewritten; campaigns freeze the selected mode/capacity, and optimizers still modify only idleSlopes. Compiler-version checks prevent resuming checkpoints under a different compiler.

The port JSON adds:

```json
"buffer": { "mode": "shared", "unit": "packets", "capacity": 384 }
```

`mode` can also be `per_queue`; `unit` can be `bytes`. Positive packet capacities are limited to INET's signed integer range. A missing shared packet capacity is derived from class capacities; byte capacity must be supplied explicitly. Byte capacity accounts for the packet length present at the egress queue, including headers there, not just application payload.

## Generated configuration

For a packet-limited CBS port:

```ini
*.host.eth[0].macLayer.queue.buffer.typename = "PacketBuffer"
*.host.eth[0].macLayer.queue.buffer.packetCapacity = 384
*.host.eth[0].macLayer.queue.buffer.dataCapacity = -1b
*.host.eth[0].macLayer.queue.buffer.dropperClass = "inet::queueing::PacketAtCollectionEndDropper"
*.host.eth[0].macLayer.queue.queue[0].bufferModule = "^.buffer"
*.host.eth[0].macLayer.queue.queue[0].packetCapacity = -1
*.host.eth[0].macLayer.queue.queue[0].dataCapacity = -1b
*.host.eth[0].macLayer.queue.queue[0].dropperClass = ""
```

The compiler emits corresponding queue settings for every class and equivalent shared buffers on switch ports. For byte mode it instead emits `packetCapacity = -1` and, for example, `dataCapacity = 4096B`. Local queue limits must be disabled with an external buffer: INET otherwise can report `Queue is overloaded while using a packet buffer`.

The shared pool drops the newest entry when overloaded. This drop policy is separate from scheduling priority; there is no class-based memory reservation. In-transmission packets are no longer in the waiting buffer. Native maxima can include an inserted packet immediately before synchronous overflow eviction; final occupancy reflects storage after those evictions.

## Measurements and retention

The updated passive observer listens directly to concrete `PacketBuffer` and legacy `PacketQueue` instances, not propagated compound signals. Shared-buffer drops are attributed from the port, flow and resolved receiver paths. Unattributed events remain explicit. The library is automatically rebuilt if its C++ source is newer than the existing binary.

`metrics.json` adds `buffers`, with configured capacity and unit, packet/bit occupancy final/max/mean, overflow-drop count and observation interval. **These native buffer summaries cover the whole simulation, including warm-up**; per-flow loss/latency statistics still use their generation-time cohort. Buffer drops count physical packet copies, whereas multicast per-flow losses count affected receivers. Do not add both counts together as separate losses.

Unused buffers have zero occupancy inferred only when native `addedPackets:count` explicitly confirms zero arrivals. Missing statistics for active buffers are an extraction error. Summary retention preserves this compact data while deleting raw observations. Full recording additionally retains buffer occupancy vectors. The existing latency Analysis view includes a collapsed shared-buffer summary table.

## Validation and startup

Restart the backend and refresh the rebuilt frontend. The compiler must report **3.6**. Rebuild is attempted automatically when confirmed-drop instrumentation needs the updated observer; manual build remains available inside a genuine `opp_env` environment:

```bash
sh scripts/build-campaign-observer.sh
PYTHONPATH=backend python3 -m pytest -q tests/test_shared_buffers.py tests/test_observer_build.py
TSN_NATIVE_TESTS=1 PYTHONPATH=backend python3 -m pytest -q tests/test_shared_buffers.py -k native_execution
```

Tests cover packet/byte configuration, independent ports, legacy conversion and round-trip persistence, multicast buffer-drop attribution, native scalar extraction and compact retention. Optional native overflow tests exercise both units. They could not start in the implementation environment: `opp_env` fails while opening the workspace Git repository. C++ syntax validation and regular tests do not establish native runtime acceptance.

Compiler 3.6 corrects the scalar-recording selector to `<buffer-module>.*.scalar-recording = true`. The extra `*` matches individual scalar names. Compiler 3.5 Summary runs may contain no buffer scalars; re-export cannot reconstruct them. The observer now reads the source timestamp from the named flow's ElapsedTimeTag, matching native elapsed-time measurement, rather than relying on optional CreationTimeTag. Rerun affected evaluations with the rebuilt observer and compiler 3.6; partial/unknown observations are never converted to zero loss.
