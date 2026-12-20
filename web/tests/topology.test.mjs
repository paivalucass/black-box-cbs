import assert from 'node:assert/strict'
import { readFile, readdir } from 'node:fs/promises'
import test from 'node:test'
import ts from 'typescript'

const source=await readFile(new URL('../src/types.ts',import.meta.url),'utf8')
const { outputText }=ts.transpileModule(source,{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.ES2022}})
const { normalizeScenario,normalizeTopology }=await import('data:text/javascript;base64,'+Buffer.from(outputText).toString('base64'))
const legacy=JSON.parse(await readFile(new URL('../../tests/fixtures/legacy-scenarios/line-1.json',import.meta.url),'utf8'))
const layoutSource=await readFile(new URL('../src/topologyLayout.ts',import.meta.url),'utf8')
const layoutModule=ts.transpileModule(layoutSource,{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.ES2022}})
const { topologyLayout,NODE_WIDTH,NODE_HEIGHT }=await import('data:text/javascript;base64,'+Buffer.from(layoutModule.outputText).toString('base64'))
const template=async name=>JSON.parse(await readFile(new URL('../../scenarios/'+name+'.json',import.meta.url),'utf8'))

test('loading old models derives cable lengths and connected port counts',()=>{
 const s=normalizeScenario(legacy)
 assert.equal(s.schema_version,5)
 for(const n of s.nodes){
  const degree=s.links.filter(l=>l.a.node===n.id||l.b.node===n.id).length
  assert.deepEqual(n.ports.map(p=>p.index),Array.from({length:degree},(_,i)=>i))
 }
 for(const link of s.links)assert.equal(link.length_m,link.delay*200000000)
 assert.deepEqual(normalizeScenario(s),s)
})

test('deleting a connection keeps surviving queue settings with that connection',()=>{
 const s=normalizeScenario(legacy)
 const sw=s.nodes.find(n=>n.kind==='switch')
 const cable=s.links.find(l=>l.a.node==='listener'||l.b.node==='listener')
 const endpoint=cable.a.node===sw.id?cable.a:cable.b
 sw.ports[endpoint.port].queues[1].idle_slope=12345678
 const before=endpoint.port
 s.links=s.links.filter(l=>l.a.node!=='talker'&&l.b.node!=='talker')
 normalizeTopology(s)
 assert.equal(endpoint.port,before-1)
 assert.equal(sw.ports[endpoint.port].queues[1].idle_slope,12345678)
 assert.equal(s.nodes.find(n=>n.id==='talker').ports.length,0)
})

test('new connections need only node IDs and automatically create switch ports',()=>{
 const s=normalizeScenario(legacy), sw=s.nodes.find(n=>n.kind==='switch')
 const count=sw.ports.length
 s.nodes.push({id:'newHost',kind:'device',ports:[],clock_drift_ppm:0,x:0,y:0})
 s.links.push({id:'newCable',a:{node:sw.id},b:{node:'newHost'},bitrate:1e8,length_m:20})
 normalizeTopology(s)
 const link=s.links.at(-1)
 assert.equal(link.a.port,count)
 assert.equal(link.b.port,0)
 assert.equal(link.delay,100e-9)
 assert.equal(sw.ports.length,count+1)
 const snapshot=structuredClone(s)
 normalizeTopology(s)
 assert.deepEqual(s,snapshot)
})

test('legacy lower-index-first configurations preserve their priority through migration',()=>{
 const data=structuredClone(legacy), p=data.nodes[0].ports[0]
 p.higher_queue_index_first=false
 p.class_to_queue=[0,1]
 p.queues[0].capacity=111;p.queues[1].capacity=222
 const s=normalizeScenario(data), next=s.nodes[0].ports[0]
 assert.equal(next.higher_queue_index_first,true)
 assert.deepEqual(next.class_to_queue,[1,0])
 assert.deepEqual(next.queues.map(q=>q.capacity),[222,111])
 assert.deepEqual(normalizeScenario(s),s)
})


test('old traffic stops disappear from editable and exported models',()=>{
 const data=structuredClone(legacy)
 for(const f of data.flows)f.stop=.0001
 const s=normalizeScenario(data)
 assert.equal(s.experiment.duration,data.experiment.duration)
 assert.ok(s.flows.every(f=>!Object.hasOwn(f,'stop')))
})

test('legacy normalization keeps per-queue storage while new links have shared buffers',()=>{
 const legacyModel=normalizeScenario(legacy)
 assert.ok(legacyModel.nodes.every(n=>n.ports.every(p=>p.buffer.mode==='per_queue')))
 const current=normalizeScenario({...legacy,schema_version:5})
 assert.ok(current.nodes.every(n=>n.ports.every(p=>p.buffer.mode==='shared')))
 assert.ok(current.nodes.every(n=>n.ports.every(p=>p.buffer.capacity===p.queues.reduce((sum,q)=>sum+q.capacity,0))))
 assert.deepEqual(normalizeScenario(current),current)
})

test('chain switches form a straight backbone with devices on either side',async()=>{
 const s=await template('06-small-chain')
 const positions=topologyLayout(s.nodes,s.links)
 const switches=s.nodes.filter(n=>n.kind==='switch').map(n=>positions.get(n.id))
 assert.equal(new Set(switches.map(p=>p.y)).size,1)
 assert.ok(switches.every((p,i)=>i===0||p.x>switches[i-1].x))
 const hosts=s.nodes.filter(n=>n.kind==='device').map(n=>positions.get(n.id))
 assert.ok(hosts.some(p=>p.y<switches[0].y))
 assert.ok(hosts.some(p=>p.y>switches[0].y))
})

test('scaled ladder rails and rungs retain their actual connections',async()=>{
 for(const name of ['10-small-ladder','16-stress-ladder-24','17-stress-ladder-48']){
  const s=await template(name)
  const switches=s.nodes.filter(n=>n.kind==='switch')
  const positions=topologyLayout(switches,s.links)
  assert.equal(new Set([...positions.values()].map(p=>p.y)).size,2)
  for(const l of s.links){
   const a=positions.get(l.a.node),b=positions.get(l.b.node)
   if(a&&b)assert.ok(a.x===b.x||a.y===b.y)
  }
 }
})

test('ring switches form a circle, while the star hub sits inside its spokes',async()=>{
 const ring=await template('08-small-ring')
 const ringPositions=[...topologyLayout(ring.nodes.filter(n=>n.kind==='switch'),ring.links).values()]
 const center=ringPositions.reduce((sum,p)=>({x:sum.x+p.x/ringPositions.length,y:sum.y+p.y/ringPositions.length}),{x:0,y:0})
 const radii=ringPositions.map(p=>Math.hypot(p.x-center.x,p.y-center.y))
 assert.ok(Math.max(...radii)-Math.min(...radii)<1e-6)
 const star=await template('07-small-star')
 const positions=topologyLayout(star.nodes.filter(n=>n.kind==='switch'),star.links)
 const hub=positions.get('Sw00')
 const outer=[...positions.entries()].filter(([id])=>id!=='Sw00').map(([,p])=>p)
 assert.ok(outer.some(p=>p.x<hub.x)&&outer.some(p=>p.x>hub.x))
 assert.ok(outer.some(p=>p.y<hub.y)&&outer.some(p=>p.y>hub.y))
})

test('leaf-spine fabric has the two corresponding switch layers',async()=>{
 const s=await template('04-leaf-spine')
 const switches=s.nodes.filter(n=>n.kind==='switch')
 const positions=topologyLayout(switches,s.links)
 const spines=new Set(switches.filter(n=>n.id.startsWith('Spine')).map(n=>positions.get(n.id).y))
 const leaves=new Set(switches.filter(n=>n.id.startsWith('Access')).map(n=>positions.get(n.id).y))
 assert.equal(spines.size,1)
 assert.equal(leaves.size,1)
 assert.ok([...spines][0]<[...leaves][0])
})

test('automatic layouts keep every device visible without overlapping boxes',async()=>{
 const files=await readdir(new URL('../../scenarios/',import.meta.url))
 for(const name of files.filter(file=>/^\d\d-.*\.json$/.test(file)).map(file=>file.slice(0,-5))){
  const s=await template(name)
  const original=JSON.stringify(s)
  const positions=topologyLayout(s.nodes,s.links)
  assert.equal(positions.size,s.nodes.length,name)
  assert.equal(JSON.stringify(s),original,'Layout must preserve the scenario')
  const items=[...positions.entries()]
  for(let i=0;i<items.length;i++){
   const [id,a]=items[i]
   assert.ok(Number.isFinite(a.x)&&Number.isFinite(a.y))
   for(const [other,b] of items.slice(i+1)){
    assert.ok(Math.abs(a.x-b.x)>=NODE_WIDTH||Math.abs(a.y-b.y)>=NODE_HEIGHT,`${name}: ${id} overlaps ${other}`)
   }
  }
 }
})

test('disconnected draft nodes and direct device links have independent positions',()=>{
 const nodes=['first','second','third'].map(id=>({id,kind:'device'}))
 const links=[{a:{node:'first'},b:{node:'second'}}]
 const positions=topologyLayout(nodes,links)
 assert.equal(positions.size,3)
 assert.notDeepEqual(positions.get('first'),positions.get('second'))
 assert.notDeepEqual(positions.get('second'),positions.get('third'))
 assert.deepEqual(topologyLayout([],[]),new Map())
})
