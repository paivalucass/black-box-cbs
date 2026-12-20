import assert from 'node:assert/strict'
import {readFile} from 'node:fs/promises'
import test from 'node:test'
import ts from 'typescript'
async function loadModule(filename) {
 const source=await readFile(new URL('../src/'+filename,import.meta.url),'utf8')
 const {outputText}=ts.transpileModule(source,{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.ES2022}})
 return import('data:text/javascript;base64,'+Buffer.from(outputText).toString('base64'))
}
const {campaignConvergence}=await loadModule('campaignCharts.ts')
const {comparisonHighlights}=await loadModule('campaignComparison.ts')
const best={score:.8,feasible:true,latency_seconds:.004,violation:0}
const worse={score:1.2,feasible:false,latency_seconds:.006,violation:.2}
const trial={algorithm:'bo',repeat:0,history:[{evaluation:1,elapsed_seconds:2,objective:best,incumbent:best},{evaluation:2,elapsed_seconds:4,objective:worse,incumbent:best}]}

test('changing candidates remain visible alongside a flat best-so-far score',()=>{
 const option=campaignConvergence([trial],{bo:'BO'},'score','evaluation','dark')
 assert.deepEqual(option.series[0].data,[[1,.8],[2,.8]])
 assert.deepEqual(option.series[1].data.map(p=>p.value),[[1,.8],[2,1.2]])
 assert.equal(option.series[1].data[0].symbol,'circle')
 assert.equal(option.series[1].data[1].symbol,'emptyCircle')
})
test('latency includes measurable infeasible candidates without making them best',()=>{
 const option=campaignConvergence([trial],{bo:'BO'},'latency_seconds','time','light')
 assert.deepEqual(option.series[0].data,[[2,4],[4,4]])
 assert.deepEqual(option.series[1].data.map(p=>p.value),[[2,4],[4,6]])
})
test('missing latency and absent legacy metrics stay unavailable instead of becoming zero',()=>{
 const history=[{evaluation:1,objective:{feasible:false,latency_seconds:null},incumbent:{feasible:false,latency_seconds:.01}}]
 const latency=campaignConvergence([{...trial,history}],{},'latency_seconds','evaluation','dark')
 assert.equal(latency.series[0].data[0][1],null)
 assert.equal(latency.series[1].data[0].value[1],null)
 const legacy=campaignConvergence([{...trial,history}],{},'loss_violation','evaluation','light')
 assert.equal(legacy.series[0].data[0][1],null)
 assert.equal(legacy.series[1].data[0].value[1],null)
 assert.deepEqual(campaignConvergence([],{},'score','evaluation','light').series,[])
})

test('comparison highlights share extrema across ties and skip pending or all-equal results',()=>{
 const pending={score:null}, bestA={score:0}, bestB={score:0}, middle={score:.8}, worst={score:1.2}
 const score=row=>row.score
 const highlights=comparisonHighlights([middle,bestA,worst,pending,bestB],score)
 assert.deepEqual(highlights,new Map([[bestA,'best'],[bestB,'best'],[worst,'worst']]))
 assert.equal(comparisonHighlights([bestA,pending],score).size,0)
 assert.equal(comparisonHighlights([bestA,bestB],score).size,0)
})

test('algorithm summaries rank feasible share first, then mean held-out score',()=>{
 const good={n:2,feasible:2,score:.8}
 const better={n:1,feasible:1,score:.6}
 const worst={n:3,feasible:2,score:.5}
 const highlights=comparisonHighlights([good,worst,better],row=>row.score,row=>row.feasible/row.n)
 assert.deepEqual(highlights,new Map([[better,'best'],[worst,'worst']]))
})
