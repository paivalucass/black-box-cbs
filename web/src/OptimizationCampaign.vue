<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import EChart from './EChart.vue'
import MultiSelectDropdown from './MultiSelectDropdown.vue'
import { campaignConvergence } from './campaignCharts'
import { comparisonHighlights } from './campaignComparison'
const props=defineProps<{analysis?:boolean;theme:string}>()
const emit=defineEmits<{openRun:[id:string]}>()
const models=ref<any[]>([]),campaigns=ref<any[]>([]),selected=ref(''),detail=ref<any>(),records=ref<any[]>([]),error=ref(''),busy=ref(false),preview=ref<any>(),offset=ref(0)
const spec=ref({version:1,name:'CBS comparison',retention:'summary',scenario_ids:[] as string[],algorithms:['bo','ga','cmaes','pso','de','random'],budget:100,repetitions:5,optimizer_seed:1000,cap:.95,lower:.001,upper:.95})
const search=ref('1'),validation=ref('101,102,103'),options=ref('{}'),scenario=ref(''),axis=ref('evaluation'),metric=ref('score'),configurationTrial=ref('')
const policy='explicit-burst-members-v4'
const initialization='shared-saved-idleslopes-v1'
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
const loadingList=ref(true), loadingCampaign=ref(false), listError=ref(''), campaignError=ref('')
let selectionRequest=0, listRequest=0, disposed=false, polling=false
async function loadList(){
 const request=++listRequest
 try{
  const rows=await api('campaigns')
  if(request===listRequest&&!disposed){campaigns.value=rows;listError.value=''}
 }catch(e){if(request===listRequest&&!disposed)listError.value=String(e)}
 finally{if(request===listRequest&&!disposed)loadingList.value=false}
}
async function loadCampaign(){
 const request=++selectionRequest,id=selected.value,page=offset.value
 if(!id)return
 loadingCampaign.value=true
 campaignError.value=''
 try{
  const d=await api('campaigns/'+id)
  if(request!==selectionRequest)return
  detail.value=d
  if(!scenario.value)scenario.value=d.body.scenarios[0]?.scenario.name||''
  const rows=await api('campaigns/'+id+'/evaluations?view=summary&offset='+page)
  if(request===selectionRequest)records.value=rows
 }catch(e){if(request===selectionRequest)campaignError.value=String(e)}
 finally{if(request===selectionRequest)loadingCampaign.value=false}
}
function selectCampaign(id:string){
 selected.value=id
 detail.value=null;records.value=[];scenario.value='';offset.value=0
 loadingCampaign.value=false;campaignError.value=''
 return loadCampaign()
}
async function poll(){
 if(disposed||polling||busy.value||loadingCampaign.value)return
 polling=true
 const request=selectionRequest
 try{
  await loadList()
  const listed=campaigns.value.find(c=>c.id===selected.value)
  if(!disposed&&request===selectionRequest&&listed&&detail.value&&
     (listed.status==='running'||detail.value.status!==listed.status))await loadCampaign()
 }finally{polling=false}
}
async function prepare(){preview.value=null;const result=await api('campaigns/preview',document());if(result.initialization?.version!==initialization||result.objective!==policy||result.scenarios.some((s:any)=>s.manifest.compiler_version!=='3.9'))throw Error('Restart the backend to load the current compiler, scoring policy and saved idleSlope initialization before creating a campaign.');preview.value=result}
async function create(){const p=await api('campaigns',document());await Promise.all([loadList(),selectCampaign(p.id)])}
async function control(command:string){if(command!=='cancel'&&(detail.value?.body.objective!==policy||detail.value?.body.initialization?.version!==initialization))throw Error('This campaign uses an older objective or initialization protocol. Create a new campaign; historical results are preserved.');await api('campaigns/'+selected.value+'/'+command,{});await Promise.all([loadList(),loadCampaign()])}
let timer:ReturnType<typeof setInterval>|undefined
onMounted(()=>{
 void loadList()
 if(!props.analysis)void action(async()=>{models.value=await api('scenarios')})
 timer=setInterval(poll,3000)
})
onUnmounted(()=>{disposed=true;++selectionRequest;clearInterval(timer)})
const trials=computed<any[]>(()=>{
 const saved=detail.value?.trials||{},current=detail.value?.current_candidates||{}
 return [...new Set([...Object.keys(saved),...Object.keys(current)])].map(id=>{
  const [si,algorithm,repeat]=id.split('/')
  return {id,algorithm,repeat:Number(repeat.slice(1)),scenario:detail.value.body.scenarios[Number(si.slice(1))]?.scenario.name,history:[],...saved[id],current:current[id]}
 }).filter(t=>t.scenario===scenario.value)
})
watch(trials,rows=>{if(!rows.some(t=>t.id===configurationTrial.value))configurationTrial.value=rows[0]?.id||''})
const inspectedTrial=computed(()=>trials.value.find(t=>t.id===configurationTrial.value))
const configurationKeys=computed(()=>[...new Set<string>([...Object.keys(inspectedTrial.value?.current?.candidate||{}),...Object.keys(inspectedTrial.value?.best?.candidate||{})])].sort())
function decimal(value:any,digits=4){return typeof value==='number'&&Number.isFinite(value)?value.toFixed(digits):'—'}
function latency(objective:any){return objective?.latency_seconds==null?'—':decimal(objective.latency_seconds*1000)}
function percent(value:any){return value==null?'—':decimal(value*100,2)+'%'}
function feasibility(objective:any){return objective?.feasible===true?'Feasible':objective?.feasible===false?'Infeasible':'Not evaluated'}
function seedStatus(current:any){return current?.seeds?.map((s:any)=>'Seed '+s.seed+': '+s.status).join(' · ')||'Awaiting evaluation'}
const color=computed(()=>props.theme==='dark'?'#ddd':'#222')
const chart=computed(()=>campaignConvergence(trials.value,algorithmNames,metric.value,axis.value,props.theme))
const summaries=computed(()=>Object.keys(algorithmNames).map(algorithm=>{
 const rows=trials.value.filter(t=>t.algorithm===algorithm&&t.validation), good=rows.filter(t=>t.validation.feasible)
 const values=rows.map(t=>t.validation.latency_seconds).filter((v:any)=>v!=null)
 const mean=values.length?values.reduce((a:number,b:number)=>a+b,0)/values.length:null
 const scores=rows.map(t=>t.validation.score)
 const meanScore=scores.length&&scores.every(Number.isFinite)
  ? scores.reduce((sum:number,score:number)=>sum+score,0)/scores.length
  : null
 return {algorithm,n:rows.length,feasible:good.length,mean,meanScore,std:mean==null?null:Math.sqrt(values.reduce((a:number,b:number)=>a+(b-mean)**2,0)/values.length)}
}).filter(s=>s.n))
const bestTrials=computed(()=>trials.value.filter(t=>t.best?.objective))
const bestRanks=computed(()=>comparisonHighlights(bestTrials.value,t=>t.best.objective.score))
const validationRanks=computed(()=>comparisonHighlights(trials.value,t=>t.validation?.score))
const algorithmRanks=computed(()=>comparisonHighlights(summaries.value,s=>s.meanScore,s=>s.feasible/s.n))
function jitter(t:any){const v=t.validation?.per_seed.map((s:any)=>s.jitter_seconds);return v?.length&&v.every((x:any)=>x!=null)?(v.reduce((a:number,b:number)=>a+b,0)/v.length*1000).toFixed(4):'—'}
const distribution=computed(()=>({backgroundColor:'transparent',textStyle:{color:color.value},tooltip:{trigger:'axis'},xAxis:{type:'category',data:detail.value?.body.spec.algorithms.map((a:string)=>algorithmNames[a])||[],axisLabel:{rotate:20}},yAxis:{type:'value',name:'Held-out mean latency (ms)',scale:true},series:[{type:'scatter',symbolSize:10,data:trials.value.filter(t=>t.validation?.latency_seconds!=null).map(t=>[algorithmNames[t.algorithm],t.validation.latency_seconds*1000])}]}))
const scaling=computed(()=>({backgroundColor:'transparent',textStyle:{color:color.value},tooltip:{trigger:'item'},legend:{textStyle:{color:color.value}},xAxis:{type:'value',name:'Selected CBS variables'},yAxis:{type:'value',name:'Held-out latency (ms)',scale:true},series:Object.keys(algorithmNames).map(a=>({name:algorithmNames[a],type:'scatter',data:Object.values(detail.value?.trials||{}).filter((t:any)=>t.algorithm===a&&t.validation?.latency_seconds!=null).map((t:any)=>[t.dimension,t.validation.latency_seconds*1000])}))}))
const totals=computed(()=>preview.value?Object.values(preview.value.estimates).reduce((a:number,b:any)=>a+Number(b),0):0)
</script>
<template>
 <section v-if="!analysis" class="panel">
  <h2>Create optimization campaign</h2>
  <p>All six algorithms tune selected CBS idleSlopes against frozen saved models. A burst is one delivery unit: latency runs from its first generation until every member reaches the receiver. Periodic/once traffic uses packets. Only units whose start + deadline is at or before simulation end affect latency, jitter, drop ratios and deadline feasibility. A failed burst counts once. Feasibility requires zero dropped units and zero deadline misses on every flow/receiver. Incomplete drop measurements pause the campaign.</p>
  <label class="campaign-retention">Campaign size preset<select :value="sizing" @change="applySizing"><option value="research">Research defaults — 100 candidates, 5 repetitions</option><option value="pilot">Pilot comparison — 40 candidates, 1 repetition</option><option value="smoke">Smoke test — 20 candidates, 1 repetition</option><option value="custom">Custom</option></select><span class="field-help">Pilot/smoke presets use one validation seed; search seeds and selected models/algorithms remain unchanged. Smoke mode checks the pipeline: BO uses its budget on initialization, so it is not a meaningful BO benchmark.</span></label>
  <p class="muted">Every algorithm starts by evaluating the saved simulation’s CBS idleSlopes, projected to the configured queue bounds and port reservation limits. This is candidate 1 within each trial’s budget. Later proposals use that algorithm’s own search method.</p>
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
 <section class="panel"><h2>{{analysis?'Campaign comparison':'Campaign progress'}}</h2><p v-if="error" role="alert" class="notice">{{error}}</p><label>Campaign<select :value="selected" @change="selectCampaign(($event.target as HTMLSelectElement).value)"><option value="">{{loadingList?'Loading campaigns…':campaigns.length||listError?'Select campaign':'No saved campaigns'}}</option><option v-for="c in campaigns" :key="c.id" :value="c.id">{{c.name}} · {{c.status}} · {{c.id.slice(0,8)}}</option></select></label>
 <p v-if="listError" role="alert" class="notice">Could not list campaigns. {{listError}} <button @click="loadList">Retry</button></p>
 <p v-if="campaignError" role="alert" class="notice">Could not load campaign data. {{campaignError}} <button @click="loadCampaign">Retry</button></p>
 <p v-if="loadingCampaign&&!detail" role="status">Opening campaign…</p>
 <template v-if="detail"><h3>{{detail.body.spec.name}} · {{detail.status}}</h3><p>Initialization: {{detail.body.initialization?.version||'Legacy algorithm-specific initialization'}}. Objective policy: {{detail.body.objective}}. Historical campaigns keep their original scoring policy.</p><p v-if="(detail.body.objective!==policy||detail.body.initialization?.version!==initialization)" class="notice">This campaign uses an older objective or initialization protocol and cannot resume with the new setup. Create a new campaign; the historical results are preserved.</p><p v-if="detail.error" class="notice">{{detail.error}}</p><div class="actions"><button v-if="['draft','paused','interrupted'].includes(detail.status)" :disabled="busy" @click="action(()=>control('start'))">{{detail.status==='draft'?'Start campaign':'Resume / retry failed evaluation'}}</button><button v-if="detail.status==='running'" :disabled="busy" @click="action(()=>control('cancel'))">Cancel campaign</button><a :href="'/api/campaigns/'+selected+'/export'">Export JSON and CSV</a></div><p>Recorded evaluations: {{detail.progress.map((p:any)=>p.phase+': '+p.attempts).join(' · ')}}</p>
 <label>Scenario<select v-model="scenario"><option v-for="s in detail.body.scenarios" :value="s.scenario.name">{{s.scenario.name}} · {{s.space.dimension}} variables</option></select></label>
 <div class="actions"><label>Horizontal axis<select v-model="axis"><option value="evaluation">Candidate evaluations</option><option value="time">Elapsed seconds</option></select></label><label>Metric<select v-model="metric"><option value="score">Objective score</option><option value="latency_seconds">Observed latency</option><option value="violation">Deadline violations</option><option value="loss_violation">Confirmed-drop ratio</option><option value="constraint_violation">Combined constraint violation</option></select></label></div>
 <EChart :option="chart" label="Candidate results and best so far"/>
 <p>Points show each evaluated candidate; lines show the best configuration found so far. Filled points are feasible and hollow points are infeasible. A flat best-so-far line can accompany changing candidates. Objective score shows both feasible and infeasible results; lower is better. Latency points include measurable infeasible candidates, while latency lines show only feasible winners. Unavailable measurements are left blank.</p>
 <h3>Best so far</h3>
 <p>Scores combine all search seeds. Green marks the lowest score and red marks the highest.</p>
 <div class="table-scroll"><table><thead><tr><th>Algorithm / trial</th><th>Best candidate</th><th>Feasibility</th><th>Objective score</th><th>Mean latency (ms)</th><th>Deadline violation</th><th>Drop ratio</th><th>Combined violation</th></tr></thead><tbody>
  <tr v-if="!bestTrials.length"><td colspan="8">Waiting for the first candidate result.</td></tr>
  <tr v-for="t in bestTrials" :key="t.id" :data-rank="bestRanks.get(t)">
   <td>{{algorithmNames[t.algorithm]}} / {{t.repeat+1}} <small v-if="bestRanks.has(t)" class="rank-label">{{bestRanks.get(t)}}</small></td>
   <td>{{t.best.evaluation??'—'}}</td>
   <td>{{feasibility(t.best.objective)}}</td>
   <td>{{decimal(t.best.objective.score)}}</td>
   <td>{{latency(t.best.objective)}}</td>
   <td>{{percent(t.best.objective.violation)}}</td>
   <td>{{percent(t.best.objective.loss_violation)}}</td>
   <td>{{percent(t.best.objective.constraint_violation)}}</td>
  </tr>
 </tbody></table></div>
 <details class="candidate-configurations"><summary>Compare applied CBS idleSlopes</summary>
  <label>Algorithm / trial<select v-model="configurationTrial"><option v-for="t in trials" :key="t.id" :value="t.id">{{algorithmNames[t.algorithm]}} / {{t.repeat+1}}</option></select></label>
  <template v-if="inspectedTrial"><p>Current candidate {{inspectedTrial.current?.evaluation??'—'}}: {{seedStatus(inspectedTrial.current)}}. Best candidate: {{inspectedTrial.best?.evaluation??'—'}}. Values below are the applied reservations after projection to port limits.</p>
   <div class="table-scroll"><table><thead><tr><th>Node / port / queue</th><th>Current idleSlope (Mb/s)</th><th>Best idleSlope (Mb/s)</th><th>Current − best (Mb/s)</th></tr></thead><tbody><tr v-for="key in configurationKeys" :key="key"><td>{{key}}</td><td>{{decimal(inspectedTrial.current?.candidate?.[key]==null?null:inspectedTrial.current.candidate[key]/1e6)}}</td><td>{{decimal(inspectedTrial.best?.candidate?.[key]==null?null:inspectedTrial.best.candidate[key]/1e6)}}</td><td>{{decimal(inspectedTrial.current?.candidate?.[key]==null||inspectedTrial.best?.candidate?.[key]==null?null:(inspectedTrial.current.candidate[key]-inspectedTrial.best.candidate[key])/1e6)}}</td></tr></tbody></table></div>
  </template>
 </details>
 <EChart :option="distribution" label="Held-out performance across optimizer trials"/>
 <p>Algorithm highlights use the share of completed trials that passed held-out validation. Mean held-out objective score breaks ties, with lower scores ranking higher.</p>
 <div class="table-scroll"><table>
  <thead><tr><th>Algorithm</th><th>Completed trials</th><th>Held-out feasible trials</th><th>Mean held-out score</th><th>Mean latency across trials (ms)</th><th>Trial standard deviation (ms)</th></tr></thead>
  <tbody>
   <tr v-for="s in summaries" :key="s.algorithm" :data-rank="algorithmRanks.get(s)">
    <td>{{algorithmNames[s.algorithm]}} <small v-if="algorithmRanks.has(s)" class="rank-label">{{algorithmRanks.get(s)}}</small></td>
    <td>{{s.n}}</td>
    <td>{{s.feasible}} / {{s.n}}</td>
    <td>{{decimal(s.meanScore)}}</td>
    <td>{{s.mean==null?'—':(s.mean*1000).toFixed(4)}}</td>
    <td>{{s.std==null?'—':(s.std*1000).toFixed(4)}}</td>
   </tr>
  </tbody>
 </table></div>
 <p>Confirmed-drop counts may be partial when exported unattributed-drop counts are nonzero. Latency summaries include measurable infeasible trials; feasibility is shown separately. Dispersion is across optimizer trials, not pooled packets.</p>
 <p>Trial highlights use the held-out objective score.</p>
 <div class="table-scroll"><table>
  <thead><tr><th>Algorithm / trial</th><th>Evaluations</th><th>Dimension</th><th>Search feasible</th><th>Validation feasible</th><th>Held-out score</th><th>Loss constraint</th><th>Validation mean latency (ms)</th><th>Jitter mean abs (ms)</th><th>Dropped scored units</th><th>Missing scored units</th><th>Excluded units</th></tr></thead>
  <tbody>
   <tr v-for="t in trials" :key="t.id" :data-rank="validationRanks.get(t)">
    <td>{{algorithmNames[t.algorithm]}} / {{t.repeat+1}} <small v-if="validationRanks.has(t)" class="rank-label">{{validationRanks.get(t)}}</small></td>
    <td>{{t.evaluations}}</td>
    <td>{{t.dimension}}</td>
    <td>{{t.best?.objective.feasible}}</td>
    <td>{{t.validation?.feasible??'Pending'}}</td>
    <td>{{decimal(t.validation?.score)}}</td>
    <td>{{t.validation?.loss_feasibility??'Not assessed'}}</td>
    <td>{{t.validation?.latency_seconds==null?'—':(t.validation.latency_seconds*1000).toFixed(4)}}</td>
    <td>{{jitter(t)}}</td>
    <td>{{t.validation?.per_seed.map((s:any)=>s.confirmed_drops).join(', ')??'—'}}</td>
    <td>{{t.validation?.per_seed.map((s:any)=>s.scored_missing_at_horizon??'—').join(', ')??'—'}}</td>
    <td>{{t.validation?.per_seed.map((s:any)=>s.excluded_units??'—').join(', ')??'—'}}</td>
   </tr>
  </tbody>
 </table></div>
 <EChart :option="scaling" label="Scenario complexity and held-out latency"/><p>Each point is a trial. Topology and traffic differ across scenarios; this plot does not isolate dimension as a causal effect.</p>
 <h3>Evaluation records</h3><div class="actions"><button :disabled="offset===0||busy||loadingCampaign" @click="action(async()=>{offset=Math.max(0,offset-100);records=[];await loadCampaign()})">Previous 100</button><button :disabled="records.length<100||busy||loadingCampaign" @click="action(async()=>{offset+=100;records=[];await loadCampaign()})">Next 100</button></div><table><thead><tr><th>Trial</th><th>Phase / candidate / seed</th><th>State</th><th>Feasible</th><th>Loss constraint</th><th>Mean latency (ms)</th><th>Simulation</th></tr></thead><tbody><tr v-for="e in records" :key="e.id"><td>{{e.trial}}</td><td>{{e.phase}} / {{e.step+1}} / {{e.seed}}</td><td>{{e.body.status}}</td><td>{{e.body.objective?.feasible??'Unknown'}}</td><td>{{e.body.objective?.loss_feasibility??'Not assessed'}}</td><td>{{e.body.objective?.latency_seconds==null?'—':(e.body.objective.latency_seconds*1000).toFixed(4)}}</td><td><button v-if="e.job" @click="emit('openRun',e.job)">{{e.job.slice(0,8)}}</button></td></tr></tbody></table>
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
[data-rank="best"] {
 --rank-color: var(--comparison-best);
}
[data-rank="worst"] {
 --rank-color: var(--comparison-worst);
}
[data-rank] > td {
 background-color: color-mix(in srgb, var(--rank-color) 16%, var(--surface));
}
[data-rank] > td:first-child {
 box-shadow: inset 4px 0 var(--rank-color);
}
.rank-label {
 color: var(--rank-color);
 font-weight: 700;
 text-transform: capitalize;
}
.candidate-configurations {margin:20px 0;}
.candidate-configurations > label {max-width:480px;}
@media(max-width:1100px){.campaign-parameters{grid-template-columns:repeat(2,minmax(0,1fr));}}
@media(max-width:700px){.campaign-parameters,.campaign-selections{grid-template-columns:minmax(0,1fr);}}
</style>
