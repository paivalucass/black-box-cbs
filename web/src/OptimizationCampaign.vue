<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import EChart from './EChart.vue'
import MultiSelectDropdown from './MultiSelectDropdown.vue'
const props=defineProps<{analysis?:boolean;theme:string}>()
const emit=defineEmits<{openRun:[id:string]}>()
const models=ref<any[]>([]),campaigns=ref<any[]>([]),selected=ref(''),detail=ref<any>(),records=ref<any[]>([]),error=ref(''),busy=ref(false),preview=ref<any>(),offset=ref(0)
const spec=ref({version:1,name:'CBS comparison',retention:'summary',scenario_ids:[] as string[],algorithms:['bo','ga','cmaes','pso','de','random'],budget:100,repetitions:5,optimizer_seed:1000,cap:.95,lower:.001,upper:.95})
const search=ref('1'),validation=ref('101,102,103'),options=ref('{}'),scenario=ref(''),axis=ref('evaluation'),metric=ref('latency_seconds')
const policy='deadline-loss-first-v2'
const algorithmNames:Record<string,string>={bo:'Bayesian Optimization',ga:'Genetic Algorithm',cmaes:'CMA-ES',pso:'Particle Swarm Optimization',de:'Differential Evolution',random:'Random Search'}
const sizing=computed(()=>spec.value.budget===100&&spec.value.repetitions===5&&validation.value==='101,102,103'?'research':spec.value.budget===40&&spec.value.repetitions===1&&validation.value==='101'?'pilot':spec.value.budget===20&&spec.value.repetitions===1&&validation.value==='101'?'smoke':'custom')
function applySizing(event:Event){
 const value=(event.target as HTMLSelectElement).value
 if(value==='custom')return
 spec.value.budget=value==='research'?100:value==='pilot'?40:20
 spec.value.repetitions=value==='research'?5:1
 validation.value=value==='research'?'101,102,103':'101'
}
async function api(path:string,body?:unknown){const response=await fetch('/api/'+path,body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});const data=await response.json();if(!response.ok)throw Error(data.error||JSON.stringify(data));return data}
async function action(fn:()=>Promise<void>){busy.value=true;error.value='';try{await fn()}catch(e){error.value=String(e)}finally{busy.value=false}}
watch([spec,search,validation,options],()=>{preview.value=null},{deep:true})
function document(){return {...spec.value,search_seeds:search.value.split(',').map(Number),validation_seeds:validation.value.split(',').map(Number),algorithm_options:JSON.parse(options.value)}}
async function refresh(){campaigns.value=await api('campaigns');if(selected.value){const id=selected.value;const d=await api('campaigns/'+id);if(id!==selected.value)return;detail.value=d;records.value=await api('campaigns/'+id+'/evaluations?offset='+offset.value);if(!scenario.value)scenario.value=d.body.scenarios[0]?.scenario.name||''}}
async function inspect(){detail.value=null;scenario.value='';offset.value=0;await refresh()}
async function prepare(){preview.value=null;const result=await api('campaigns/preview',document());if(result.objective!==policy||result.scenarios.some((s:any)=>s.manifest.compiler_version!=='3.7'))throw Error('Restart the backend to load compiler 3.7 and the deadline-and-loss policy before creating a campaign.');preview.value=result}
async function create(){const p=await api('campaigns',document());selected.value=p.id;await inspect()}
async function control(command:string){if(command!=='cancel'&&detail.value?.body.objective!==policy)throw Error('This campaign uses an older objective. Create a new campaign; historical results are preserved.');await api('campaigns/'+selected.value+'/'+command,{});await refresh()}
let timer:ReturnType<typeof setInterval>|undefined
onMounted(()=>action(async()=>{models.value=await api('scenarios');await refresh();timer=setInterval(()=>{if(!busy.value)action(refresh)},3000)}))
onUnmounted(()=>clearInterval(timer))
const trials=computed<any[]>(()=>Object.entries(detail.value?.trials||{}).map(([id,t]:[string,any])=>({id,...t})).filter(t=>t.scenario===scenario.value))
const color=computed(()=>props.theme==='dark'?'#ddd':'#222')
const chart=computed(()=>({backgroundColor:'transparent',textStyle:{color:color.value},tooltip:{trigger:'axis'},legend:{type:'scroll',textStyle:{color:color.value}},xAxis:{type:'value',name:axis.value==='evaluation'?'Candidate evaluations':'Computation seconds (excludes queue wait)'},yAxis:{type:'value',name:metric.value==='latency_seconds'?'Best feasible mean latency (ms)':metric.value==='loss_violation'?'Confirmed-drop ratio':metric.value==='constraint_violation'?'Combined constraint violation':'Deadline violation ratio',scale:true},series:trials.value.map(t=>({name:algorithmNames[t.algorithm]+' · trial '+(t.repeat+1),type:'line',showSymbol:false,connectNulls:false,data:t.history.map((h:any)=>[axis.value==='evaluation'?h.evaluation:h.elapsed_seconds,metric.value==='latency_seconds'?(h.incumbent.feasible?h.incumbent.latency_seconds*1000:null):h.incumbent[metric.value]??null])}))}))
const summaries=computed(()=>Object.keys(algorithmNames).map(algorithm=>{
 const rows=trials.value.filter(t=>t.algorithm===algorithm&&t.validation), good=rows.filter(t=>t.validation.feasible)
 const values=rows.map(t=>t.validation.latency_seconds).filter((v:any)=>v!=null)
 const mean=values.length?values.reduce((a:number,b:number)=>a+b,0)/values.length:null
 return {algorithm,n:rows.length,feasible:good.length,mean,std:mean==null?null:Math.sqrt(values.reduce((a:number,b:number)=>a+(b-mean)**2,0)/values.length)}
}).filter(s=>s.n))
function jitter(t:any){const v=t.validation?.per_seed.map((s:any)=>s.jitter_seconds);return v?.length&&v.every((x:any)=>x!=null)?(v.reduce((a:number,b:number)=>a+b,0)/v.length*1000).toFixed(4):'—'}
const distribution=computed(()=>({backgroundColor:'transparent',textStyle:{color:color.value},tooltip:{trigger:'axis'},xAxis:{type:'category',data:detail.value?.body.spec.algorithms.map((a:string)=>algorithmNames[a])||[],axisLabel:{rotate:20}},yAxis:{type:'value',name:'Held-out mean latency (ms)',scale:true},series:[{type:'scatter',symbolSize:10,data:trials.value.filter(t=>t.validation?.latency_seconds!=null).map(t=>[algorithmNames[t.algorithm],t.validation.latency_seconds*1000])}]}))
const scaling=computed(()=>({backgroundColor:'transparent',textStyle:{color:color.value},tooltip:{trigger:'item'},legend:{textStyle:{color:color.value}},xAxis:{type:'value',name:'Selected CBS variables'},yAxis:{type:'value',name:'Held-out latency (ms)',scale:true},series:Object.keys(algorithmNames).map(a=>({name:algorithmNames[a],type:'scatter',data:Object.values(detail.value?.trials||{}).filter((t:any)=>t.algorithm===a&&t.validation?.latency_seconds!=null).map((t:any)=>[t.dimension,t.validation.latency_seconds*1000])}))}))
const totals=computed(()=>preview.value?Object.values(preview.value.estimates).reduce((a:number,b:any)=>a+Number(b),0):0)
</script>
<template>
 <section v-if="!analysis" class="panel">
  <h2>Create optimization campaign</h2>
  <p>All six algorithms tune selected CBS idleSlopes against frozen saved models. Feasibility requires zero confirmed drops and zero matured deadline misses on every flow/receiver. Feasible candidates are ranked by mean latency. Incomplete drop measurements pause the campaign.</p>
  <label class="campaign-retention">Campaign size preset<select :value="sizing" @change="applySizing"><option value="research">Research defaults — 100 candidates, 5 repetitions</option><option value="pilot">Pilot comparison — 40 candidates, 1 repetition</option><option value="smoke">Smoke test — 20 candidates, 1 repetition</option><option value="custom">Custom</option></select><span class="field-help">Pilot/smoke presets use one validation seed; search seeds and selected models/algorithms remain unchanged. Smoke mode checks the pipeline: BO uses its budget on initialization, so it is not a meaningful BO benchmark.</span></label>
  <div class="campaign-parameters"><label>Campaign name<input v-model="spec.name"></label><label>Candidate budget<input title="Maximum candidate CBS configurations per algorithm, scenario and optimizer repetition; initialization counts toward this budget." type="number" min="1" v-model.number="spec.budget"></label><label>Optimizer repetitions<input title="Independent optimization searches with different optimizer seeds, keeping the scenario and search-seed schedule fixed." type="number" min="1" v-model.number="spec.repetitions"></label><label>Optimizer seed base<input type="number" v-model.number="spec.optimizer_seed"></label><label>Search seeds (comma separated)<input title="Run each candidate once per listed simulator seed and combine the feedback." v-model="search"></label><label>Held-out validation seeds<input title="Evaluate only the final search winner on these independent seeds; their results never update the optimizer." v-model="validation"></label><label>Per-port CBS reservation fraction<input type="number" step=".01" v-model.number="spec.cap"></label><label>Queue lower idleSlope fraction<input title="Minimum idleSlope divided by the output link rate; 0.001 means 0.1% of link bandwidth." type="number" step=".001" v-model.number="spec.lower"></label><label>Queue upper idleSlope fraction<input title="Maximum idleSlope divided by link rate. The shared per-port reservation cap still applies." type="number" step=".01" v-model.number="spec.upper"></label></div>
  <label class="campaign-retention">Result retention<select v-model="spec.retention"><option value="summary">Summary — metrics and latency histograms only (recommended)</option><option value="full">Full — retain raw results and packet traces for debugging</option></select></label><p class="muted">Summary mode disables per-link packet recording and removes .vec, .sca, .vci, exported vectors and drop-event files only after successful metric extraction. Failed runs retain evidence. Simulation duration comes from each saved model.</p>
  <div class="campaign-selections">
   <MultiSelectDropdown id="campaign-models" label="Saved simulation models" v-model="spec.scenario_ids" :options="models.map(m=>({value:m.id,label:m.name}))" placeholder="Choose simulations" empty-message="Save a simulation in Experiment first."/>
   <MultiSelectDropdown id="campaign-algorithms" label="Algorithms" v-model="spec.algorithms" :options="Object.entries(algorithmNames).map(([value,label])=>({value,label}))" placeholder="Choose algorithms"/>
  </div>
  <details><summary>Advanced algorithm settings</summary><label>JSON keyed by algorithm ID<textarea v-model="options" rows="5"/></label><p>Effective parameters and library versions are retained in the campaign artifacts.</p></details>
  <div class="actions"><button :disabled="busy" @click="action(prepare)">Preview campaign</button><button :disabled="busy||!preview" @click="action(create)">Create frozen campaign</button></div>
  <div v-if="preview"><h3>Estimated maximum: {{totals}} simulation calls</h3><p>{{preview.seed_note}}</p><table><thead><tr><th>Simulation</th><th>Variables</th><th>Flows</th><th>Max hops</th><th>Duration / warm-up (s)</th></tr></thead><tbody><tr v-for="s in preview.scenarios"><td>{{s.scenario.name}}</td><td>{{s.complexity.variables}}</td><td>{{s.complexity.flows}}</td><td>{{s.complexity.max_hops}}</td><td>{{s.scenario.experiment.duration}} / {{s.scenario.experiment.warmup}}</td></tr></tbody></table></div>
 </section>
 <section class="panel"><h2>{{analysis?'Campaign comparison':'Campaign progress'}}</h2><p v-if="error" role="alert" class="notice">{{error}}</p><label>Campaign<select v-model="selected" @change="action(inspect)"><option value="">Select campaign</option><option v-for="c in campaigns" :value="c.id">{{c.name}} · {{c.status}} · {{c.id.slice(0,8)}}</option></select></label>
 <template v-if="detail"><h3>{{detail.body.spec.name}} · {{detail.status}}</h3><p>Objective policy: {{detail.body.objective}}. Historical campaigns keep their original scoring policy.</p><p v-if="detail.body.objective!==policy" class="notice">This campaign uses an older objective and cannot resume under the new policy. Create a new campaign to enforce zero confirmed drops.</p><p v-if="detail.error" class="notice">{{detail.error}}</p><div class="actions"><button v-if="['draft','paused','interrupted'].includes(detail.status)" :disabled="busy" @click="action(()=>control('start'))">{{detail.status==='draft'?'Start campaign':'Resume / retry failed evaluation'}}</button><button v-if="detail.status==='running'" :disabled="busy" @click="action(()=>control('cancel'))">Cancel campaign</button><a :href="'/api/campaigns/'+selected+'/export'">Export JSON and CSV</a></div><p>Recorded evaluations: {{detail.progress.map((p:any)=>p.phase+': '+p.attempts).join(' · ')}}</p>
 <label>Scenario<select v-model="scenario"><option v-for="s in detail.body.scenarios" :value="s.scenario.name">{{s.scenario.name}} · {{s.space.dimension}} variables</option></select></label>
 <div class="actions"><label>Horizontal axis<select v-model="axis"><option value="evaluation">Candidate evaluations</option><option value="time">Elapsed seconds</option></select></label><label>Metric<select v-model="metric"><option value="latency_seconds">Feasible latency</option><option value="violation">Deadline violations</option><option value="loss_violation">Confirmed-drop ratio</option><option value="constraint_violation">Combined constraint violation</option></select></label></div>
 <EChart :option="chart" label="Optimization convergence"/><EChart :option="distribution" label="Held-out performance across optimizer trials"/>
 <table><thead><tr><th>Algorithm</th><th>Completed trials</th><th>Held-out feasible trials</th><th>Mean latency across trials (ms)</th><th>Trial standard deviation (ms)</th></tr></thead><tbody><tr v-for="s in summaries"><td>{{algorithmNames[s.algorithm]}}</td><td>{{s.n}}</td><td>{{s.feasible}} / {{s.n}}</td><td>{{s.mean==null?'—':(s.mean*1000).toFixed(4)}}</td><td>{{s.std==null?'—':(s.std*1000).toFixed(4)}}</td></tr></tbody></table><p>Confirmed-drop counts may be partial when exported unattributed-drop counts are nonzero. Latency summaries include measurable infeasible trials; feasibility is shown separately. Dispersion is across optimizer trials, not pooled packets.</p>
 <div class="table-scroll"><table><thead><tr><th>Algorithm / trial</th><th>Evaluations</th><th>Dimension</th><th>Search feasible</th><th>Validation feasible</th><th>Loss constraint</th><th>Validation mean latency (ms)</th><th>Jitter mean abs (ms)</th><th>Confirmed drops</th><th>Missing at horizon</th></tr></thead><tbody><tr v-for="t in trials" :key="t.id"><td>{{algorithmNames[t.algorithm]}} / {{t.repeat+1}}</td><td>{{t.evaluations}}</td><td>{{t.dimension}}</td><td>{{t.best?.objective.feasible}}</td><td>{{t.validation?.feasible??'Pending'}}</td><td>{{t.validation?.loss_feasibility??'Not assessed'}}</td><td>{{t.validation?.latency_seconds==null?'—':(t.validation.latency_seconds*1000).toFixed(4)}}</td><td>{{jitter(t)}}</td><td>{{t.validation?.per_seed.map((s:any)=>s.confirmed_drops).join(', ')??'—'}}</td><td>{{t.validation?.per_seed.map((s:any)=>s.missing_at_horizon).join(', ')??'—'}}</td></tr></tbody></table></div>
 <EChart :option="scaling" label="Scenario complexity and held-out latency"/><p>Each point is a trial. Topology and traffic differ across scenarios; this plot does not isolate dimension as a causal effect.</p>
 <h3>Evaluation records</h3><div class="actions"><button :disabled="offset===0||busy" @click="action(async()=>{offset=Math.max(0,offset-100);await refresh()})">Previous 100</button><button :disabled="records.length<100||busy" @click="action(async()=>{offset+=100;await refresh()})">Next 100</button></div><table><thead><tr><th>Trial</th><th>Phase / candidate / seed</th><th>State</th><th>Feasible</th><th>Loss constraint</th><th>Mean latency (ms)</th><th>Simulation</th></tr></thead><tbody><tr v-for="e in records" :key="e.id"><td>{{e.trial}}</td><td>{{e.phase}} / {{e.step+1}} / {{e.seed}}</td><td>{{e.body.status}}</td><td>{{e.body.objective?.feasible??'Unknown'}}</td><td>{{e.body.objective?.loss_feasibility??'Not assessed'}}</td><td>{{e.body.objective?.latency_seconds==null?'—':(e.body.objective.latency_seconds*1000).toFixed(4)}}</td><td><button v-if="e.job" @click="emit('openRun',e.job)">{{e.job.slice(0,8)}}</button></td></tr></tbody></table>
 </template></section>
</template>

<style scoped>
.campaign-parameters {
 display:grid;
 grid-template-columns:repeat(3,minmax(0,1fr));
 gap:12px 20px;
 max-width:960px;
 margin-bottom:16px;
}
.campaign-parameters > label {min-width:0;margin:0;}
.campaign-retention {max-width:640px;}
.campaign-selections {
 display:grid;
 grid-template-columns:repeat(2,minmax(0,1fr));
 gap:16px 20px;
 max-width:960px;
 margin:20px 0;
}
.campaign-selections > * {min-width:0;}
@media(max-width:1100px){.campaign-parameters{grid-template-columns:repeat(2,minmax(0,1fr));}}
@media(max-width:700px){.campaign-parameters,.campaign-selections{grid-template-columns:minmax(0,1fr);}}
</style>
