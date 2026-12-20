<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import EChart from './EChart.vue'
import { histogram, histogramOption } from './analysisCharts'
const props=defineProps<{metrics:any;theme:'dark'|'light'}>()
const flow=ref(''), binCount=ref(20)
const rows=computed(()=>Object.entries(props.metrics.flows) as [string,any][])
watch(rows,()=>{if(!props.metrics.flows[flow.value])flow.value=rows.value[0]?.[0]||''},{immediate:true})
const selected=computed(()=>props.metrics.flows[flow.value])
const delays=computed<number[]>(()=>selected.value?.latency_trace?.map((p:any)=>p.delay)||[])
const stored=computed(()=>selected.value?.latency_histogram?.bins)
const bins=computed(()=>stored.value?.map((b:any)=>({...b,lower:b.lower*1000,upper:b.upper*1000}))||histogram(delays.value,binCount.value))
const option=computed(()=>histogramOption(bins.value,props.theme,selected.value?.measurement_unit==='burst'?'burst':'packet'))
const ms=(value:number|null|undefined)=>value==null?'—':(value*1000).toFixed(6)
const cohort=computed(()=>['deadline-cohort-burst-v1','explicit-burst-members-v1'].includes(props.metrics.evaluation_contract))
const unit=(m:any)=>m.measurement_unit==='burst'?'Burst ('+m.packets_per_unit+' packets)':'Packet'
</script>
<template>
 <section class="panel">
  <h2>End-to-end latency</h2>
  <p v-if="cohort" class="muted">A burst contributes one completion latency: first packet generation to last member arrival. <template v-if="metrics.measurement_version>=6">Each distinct member index must arrive for the same flow and burst ID. Duplicate arrivals appear in Packet diagnostics.</template><template v-else>A burst with any missing member has no completion latency.</template> Periodic/once traffic contributes packet latencies. Only units generated after warm-up whose deadlines fall within the simulation are scored. All values are milliseconds; multicast receivers are listed separately.</p>
  <p v-else class="notice">Historical packet-based measurements: these results keep their original cohort and latency definition.</p>
  <div class="table-scroll"><table><thead><tr><th>Ethernet flow / receiver</th><th>Measurement unit</th><th>Scored completed samples</th><th>Min (ms)</th><th>Max (ms)</th><th>Mean (ms)</th></tr></thead><tbody>
   <tr v-for="[id,m] in rows" :key="id"><td><button @click="flow=id">{{id}}</button></td><td>{{unit(m)}}</td><td>{{m.latency_seconds.count}}</td><td>{{ms(m.latency_seconds.min)}}</td><td>{{ms(m.latency_seconds.max)}}</td><td>{{ms(m.latency_seconds.mean)}}</td></tr>
  </tbody></table></div>
  <h3>Completion latency distribution</h3>
  <div class="form-grid"><label>Ethernet flow / receiver<select v-model="flow"><option v-for="[id] in rows" :key="id" :value="id">{{id}}</option></select></label><label>Number of latency bins<input type="number" min="1" max="100" :disabled="!!stored" step="1" v-model.number="binCount"></label></div>
  <p v-if="stored" class="notice">Summary retention: fixed completion-latency histogram bins are preserved; individual traces and link timelines were removed after extraction.</p>
  <p class="muted">Each bar shows the percentage of completed {{selected?.measurement_unit==='burst'?'bursts':'packets'}} in its latency interval. The bars sum to 100%; this is a histogram, not a cumulative distribution.</p>
  <EChart v-if="bins.length" :option="option" :label="'Latency distribution — '+flow"/>
  <p v-else class="notice">No scored complete deliveries are available for this flow. Latency is unavailable rather than zero.</p>
  <details><summary>Delivery units and deadlines</summary><p>Counts use the measurement unit shown above. Generated, received and total missing counts include units near simulation end; excluded units never affect the score. Scored missing units are overdue incomplete deliveries.</p><div class="table-scroll"><table><thead><tr><th>Flow / receiver</th><th>Generated units</th><th>Completed units</th><th>Total missing</th><th>Scored missing</th><th>Deadline misses / matured</th><th>Excluded: deadline after end</th><th>Dropped scored units</th></tr></thead><tbody><tr v-for="[id,m] in rows" :key="id"><td>{{id}}</td><td>{{m.generated}}</td><td>{{m.received}}</td><td>{{m.missing_at_horizon}}</td><td>{{m.scored_missing_at_horizon??'—'}}</td><td>{{m.deadline_misses}} / {{m.deadline_denominator}}</td><td>{{m.deadline_unmatured??'—'}}</td><td>{{m.confirmed_drops??'Not observed'}}</td></tr></tbody></table></div></details>
  <details v-if="cohort"><summary>Packet diagnostics (not optimization feedback)</summary><p>Raw packet counts and packet latency include all post-warm-up traffic, including excluded units. These diagnostics do not enter the policy.</p><div class="table-scroll"><table><thead><tr><th>Flow / receiver</th><th>Generated packets</th><th>Received packets</th><th>Duplicate member arrivals</th><th>Missing packets</th><th>Confirmed packet drops</th><th>Packet mean latency (ms)</th></tr></thead><tbody><tr v-for="[id,m] in rows" :key="id"><td>{{id}}</td><td>{{m.packet_diagnostics?.generated}}</td><td>{{m.packet_diagnostics?.received}}</td><td>{{m.packet_diagnostics?.duplicates??'—'}}</td><td>{{m.packet_diagnostics?.missing_at_horizon}}</td><td>{{m.packet_diagnostics?.confirmed_drops??'Not observed'}}</td><td>{{ms(m.packet_diagnostics?.latency_seconds.mean)}}</td></tr></tbody></table></div></details>
  <details v-if="metrics.buffers?.length"><summary>Shared egress buffers</summary><p class="muted">Native occupancy and physical drop counts cover the whole simulation, including warm-up. Maxima can include an inserted packet immediately before overflow removal.</p><div class="table-scroll"><table><thead><tr><th>Device / port</th><th>Capacity</th><th>Max occupancy (packets)</th><th>Mean occupancy (packets)</th><th>Overflow drops</th></tr></thead><tbody><tr v-for="b in metrics.buffers" :key="b.module"><td>{{b.node}} / eth{{b.port}}</td><td>{{b.capacity}} {{b.unit}}</td><td>{{b.occupancy_packets_max}}</td><td>{{b.occupancy_packets_mean?.toFixed(3)??'—'}}</td><td>{{b.overflow_drops}}</td></tr></tbody></table></div></details>
 </section>
</template>
