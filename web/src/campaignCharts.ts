/** Keep evaluated candidates visible even when the incumbent never improves. */
type Objective = Record<string, any>
const palette=['#3b82f6','#e98424','#22a66f','#ab70d1','#db526b','#29aaba']
function value(objective:Objective|undefined,metric:string,best:boolean):number|null {
 if(!objective)return null
 if(metric==='latency_seconds')return best&&!objective.feasible?null:objective.latency_seconds==null?null:objective.latency_seconds*1000
 return objective[metric]??null
}
export function campaignConvergence(trials:any[],names:Record<string,string>,metric:string,axis:string,theme:string){
 const color=theme==='dark'?'#ddd':'#222'
 const labels:Record<string,string>={score:'Objective score (lower is better)',latency_seconds:'Observed mean latency (ms)',loss_violation:'Confirmed-drop ratio',constraint_violation:'Combined constraint violation',violation:'Deadline violation ratio'}
 return {backgroundColor:'transparent',textStyle:{color},tooltip:{trigger:'axis'},
  legend:{type:'scroll',bottom:48,textStyle:{color}},
  grid:{left:85,right:30,top:65,bottom:120},
  xAxis:{type:'value',name:axis==='evaluation'?'Candidate evaluations':'Computation seconds (excludes queue wait)',nameLocation:'middle',nameGap:35},
  yAxis:{type:'value',name:labels[metric]||metric,scale:true},
  dataZoom:[{type:'inside'},{type:'slider',bottom:8,height:24}],
  series:trials.flatMap((t,i)=>{
   const name=(names[t.algorithm]||t.algorithm)+' · trial '+(t.repeat+1),color=palette[i%palette.length]
   return [
    {name:name+' · best so far',type:'line',showSymbol:false,connectNulls:false,itemStyle:{color},lineStyle:{color,width:2},data:(t.history||[]).map((h:any)=>[axis==='evaluation'?h.evaluation:h.elapsed_seconds,value(h.incumbent,metric,true)])},
    {name:name+' · candidate',type:'scatter',symbolSize:8,itemStyle:{color},data:(t.history||[]).map((h:any)=>({value:[axis==='evaluation'?h.evaluation:h.elapsed_seconds,value(h.objective,metric,false)],symbol:h.objective?.feasible?'circle':'emptyCircle'}))},
   ]
  })}
}
