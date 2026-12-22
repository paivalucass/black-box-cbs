"""Persistent campaigns with deterministic ask/tell replay checkpoints."""
import argparse
import csv
import hashlib
import io
import json
import threading
import time
import uuid
from pathlib import Path
from typing import Literal
from pydantic import Field, model_validator
from .. import runner, storage
from ..schema import Model, Scenario
from ..compiler import COMPILER_VERSION
from .problem import SearchSpace, aggregate, POLICY_VERSION, IncompleteDropMeasurements
from .adapters import Adapter, ALGORITHMS, dependencies, INITIALIZATION_VERSION, INITIALIZATION_OPTIONS
from .trial import COMPUTE_STAGES, new_search, run_search

class CampaignOptions(Model):
    version: Literal[1]=1
    name: str=Field(min_length=1,max_length=100)
    algorithms: list[Literal['bo','ga','cmaes','pso','de','random']]=Field(default_factory=lambda:ALGORITHMS.copy(),min_length=1)
    retention: Literal['summary','full']='summary'
    budget: int=Field(100,ge=1,le=100000)
    repetitions: int=Field(5,ge=1,le=1000)
    optimizer_seed: int=Field(1000,ge=0,le=2000000000)
    search_seeds: list[int]=Field(default_factory=lambda:[1],min_length=1)
    validation_seeds: list[int]=Field(default_factory=lambda:[101,102,103],min_length=1)
    cap: float=Field(.95,gt=0,le=1)
    lower: float=Field(.001,gt=0,lt=1)
    upper: float=Field(.95,gt=0,le=1)
    algorithm_options: dict=Field(default_factory=dict)
    @model_validator(mode='after')
    def valid(self):
        if self.lower>self.upper:raise ValueError('Lower bound exceeds upper bound')
        for values in [self.algorithms,self.search_seeds,self.validation_seeds]:
            if len(set(values))!=len(values):raise ValueError('Duplicate algorithm or seed')
        if set(self.search_seeds)&set(self.validation_seeds):raise ValueError('Validation seeds must be held out')
        if any(not isinstance(s,int) or s<0 or s>2147483647 for s in self.search_seeds+self.validation_seeds):raise ValueError('Invalid simulator seed')
        if set(self.algorithm_options)-set(self.algorithms):raise ValueError('Options reference an unselected algorithm')
        for opts in self.algorithm_options.values():
            if not isinstance(opts,dict):raise ValueError('Algorithm options must be objects')
            if set(opts)&({'seed','random_state','termination','n_var','maxfevals','maxiter'}|INITIALIZATION_OPTIONS):raise ValueError('Seed, budget and shared starting configuration are controlled by the campaign')
        return self


class CampaignSpec(CampaignOptions):
    scenario_ids: list[str]=Field(min_length=1)

    @model_validator(mode='after')
    def unique_scenarios(self):
        if len(set(self.scenario_ids))!=len(self.scenario_ids):raise ValueError('Duplicate scenario')
        return self


def init(recover=False):
    with runner.connect() as db:
        db.execute('CREATE TABLE IF NOT EXISTS campaigns (id TEXT PRIMARY KEY, created REAL, status TEXT, error TEXT, body TEXT)')
        db.execute('CREATE TABLE IF NOT EXISTS campaign_evaluations (id INTEGER PRIMARY KEY, campaign TEXT, trial TEXT, phase TEXT, step INTEGER, seed INTEGER, job TEXT, body TEXT, UNIQUE(campaign,trial,phase,step,seed))')
        if recover:db.execute("UPDATE campaigns SET status='interrupted',error='Backend restarted; resume explicitly' WHERE status='running'")

def directory(id):return runner.DATA/'campaigns'/id

def get(id):
    init()
    with runner.connect() as db:row=db.execute('SELECT * FROM campaigns WHERE id=?',(id,)).fetchone()
    if row is None:raise KeyError(id)
    r=dict(row);r['body']=json.loads(r['body'])
    with runner.connect() as db:
        r['progress']=[dict(x) for x in db.execute('SELECT phase, COUNT(*) AS attempts FROM campaign_evaluations WHERE campaign=? GROUP BY phase',(id,))]
    p=directory(id)/'trials.json';r['trials']=json.loads(p.read_text()) if p.exists() else {}
    # Read only the latest search candidate per trial, not its retained flow metrics.
    # This includes a candidate still running before trials.json has its result.
    with runner.connect() as db:
        rows=db.execute('''SELECT e.trial,e.step,e.seed,e.job,
            json_extract(e.body,'$.candidate') AS candidate,
            json_extract(e.body,'$.status') AS status
            FROM campaign_evaluations e JOIN
            (SELECT trial,MAX(step) AS step FROM campaign_evaluations
             WHERE campaign=? AND phase='search' GROUP BY trial) latest
            ON e.trial=latest.trial AND e.step=latest.step
            WHERE e.campaign=? AND e.phase='search' ORDER BY e.trial,e.seed''',(id,id)).fetchall()
    current={}
    for row in rows:
        item=current.setdefault(row['trial'],dict(evaluation=row['step']+1,candidate=json.loads(row['candidate']) if row['candidate'] else None,seeds=[]))
        item['seeds'].append(dict(seed=row['seed'],job=row['job'],status=row['status']))
    r['current_candidates']=current
    return r

def list_campaigns():
    init()
    with runner.connect() as db:return [dict(r) for r in db.execute("SELECT id,created,status,error,json_extract(body,'$.spec.name') AS name FROM campaigns ORDER BY created DESC")]

def freeze_scenario(scenario, spec):
    scenario = scenario.model_copy(deep=True)
    scenario.experiment.record_confirmed_drops = True
    if spec.retention == 'summary':
        scenario.experiment.record_link_occupancy = False
    space = SearchSpace(scenario, spec.cap, spec.lower, spec.upper)
    for flow in scenario.flows:
        if flow.start >= scenario.experiment.duration or max(scenario.experiment.warmup, flow.start) + flow.deadline > scenario.experiment.duration:
            raise ValueError(f'{scenario.name}/{flow.id}: extend simulation for matured deadline observations')
    proposal = space.starting_proposal()
    return dict(starting_configuration=dict(proposal=proposal, candidate=space.apply(proposal)),
                scenario=scenario.model_dump(), space=space.metadata, complexity=space.complexity,
                manifest=space.manifest, diagnostics=space.diagnostics)


def preview(spec):
    frozen=[]
    for id in spec.scenario_ids:
        scenario=Scenario.model_validate(storage.get_model(id)['scenario'])
        frozen.append(dict(model_id=id, **freeze_scenario(scenario, spec)))
    n=len(frozen);trials=n*len(spec.algorithms)*spec.repetitions
    return dict(spec=spec.model_dump(),objective=POLICY_VERSION,initialization=dict(version=INITIALIZATION_VERSION,kind='saved_idle_slopes',counts_toward_budget=True,reuse_across_trials=False),scenarios=frozen,estimates=dict(search_calls=trials*spec.budget*len(spec.search_seeds),validation_calls=trials*len(spec.validation_seeds),baseline_calls=n*(len(spec.search_seeds)+len(spec.validation_seeds))),seed_note='Fixed traffic, phases and clock drift are deterministic; simulator seeds may produce identical observations.')

def create(spec):
    init();body=preview(spec);id=uuid.uuid4().hex;p=directory(id);p.mkdir(parents=True)
    runner.write_json(p/'specification.json',body)
    with runner.connect() as db:db.execute('INSERT INTO campaigns VALUES (?,?,?,?,?)',(id,time.time(),'draft',None,json.dumps(body)))
    return id

def status(id,value,error=None):
    with runner.connect() as db:db.execute('UPDATE campaigns SET status=?,error=? WHERE id=?',(value,error,id))

def check(id):
    with runner.connect() as db:row=db.execute('SELECT status FROM campaigns WHERE id=?',(id,)).fetchone()
    if row is None or row['status']!='running':raise InterruptedError('Campaign stopped')

def evaluations(id, offset=0, limit=100, summary=False):
    fields = """id, trial, phase, step, seed, job,
                json_extract(body, '$.status') AS status,
                json_extract(body, '$.objective') AS objective""" if summary else '*'
    with runner.connect() as db:
        if not db.execute('SELECT 1 FROM campaigns WHERE id=?', (id,)).fetchone():
            raise KeyError(id)
        rows = db.execute(f'SELECT {fields} FROM campaign_evaluations WHERE campaign=? ORDER BY id LIMIT ? OFFSET ?',
                          (id, min(max(1, limit), 1000), max(0, offset))).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        if summary:
            objective = item.pop('objective')
            item['body'] = dict(status=item.pop('status'), objective=json.loads(objective) if objective else None)
        else:
            item['body'] = json.loads(item['body'])
        result.append(item)
    return result

_active=set();_guard=threading.Lock()

def start(id):
    row=get(id)
    if row['body'].get('objective')!=POLICY_VERSION:raise ValueError('This campaign uses an older objective policy. Create a new campaign to score bursts using explicit member identities; historical results are preserved.')
    if any(s['manifest'].get('compiler_version')!=COMPILER_VERSION for s in row['body']['scenarios']):raise ValueError('Campaign recording/compiler settings are outdated. Create a new campaign to use the corrected buffer recording and drop observer; historical artifacts are preserved.')
    if row['body'].get('initialization',{}).get('version')!=INITIALIZATION_VERSION:raise ValueError('This campaign uses an older initialization protocol. Create a new campaign for the shared evaluated starting configuration; historical results are preserved.')
    spec=CampaignSpec.model_validate(row['body']['spec'])
    versions=dependencies(spec.algorithms)
    from ..drops import ensure_observer
    ensure_observer()
    with _guard:
        if id in _active:raise ValueError('Campaign is already running')
        if row['status'] not in ['draft','interrupted','paused']:raise ValueError('Campaign cannot start from '+row['status'])
    environment=dict(optimizer_libraries=versions,objective=POLICY_VERSION,initialization=INITIALIZATION_VERSION,compiler=row['body']['scenarios'][0]['manifest']['compiler_version'],dependencies=row['body']['scenarios'][0]['manifest']['dependencies'])
    environment['library_hashes']={str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in [runner.ROOT/'src/libblack_box_cbs.so',runner.WORKSPACE/'inet-4.7.0/src/libINET.so'] if p.exists()}
    old=directory(id)/'environment.json'
    if old.exists() and json.loads(old.read_text())!=environment:raise ValueError('Environment differs from checkpoint; create a new campaign instead')
    runner.write_json(old,environment)
    with _guard:
        if id in _active:raise ValueError('Campaign is already running')
        _active.add(id);status(id,'running')
    threading.Thread(target=work,args=(id,),daemon=True).start()

def cancel(id):
    if get(id)['status']=='completed':raise ValueError('Completed campaigns cannot be cancelled')
    status(id,'cancelled')
    for r in evaluations_all(id):
        if r['job'] and r['body'].get('status')!='completed':runner.cancel(r['job'])

def evaluations_all(id):
    with runner.connect() as db:rows=db.execute('SELECT * FROM campaign_evaluations WHERE campaign=? ORDER BY id',(id,)).fetchall()
    return [dict(dict(r),body=json.loads(r['body'])) for r in rows]

def save_evaluation(row):
    with runner.connect() as db:db.execute('UPDATE campaign_evaluations SET job=?,body=? WHERE id=?',(row['job'],json.dumps(row['body']),row['id']))

def retention_policy(id):
    # Read the one needed option, not every trial's growing history.
    with runner.connect() as db:row=db.execute("SELECT json_extract(body,'$.spec.retention') AS policy FROM campaigns WHERE id=?",(id,)).fetchone()
    if row is None:raise KeyError(id)
    return row['policy'] or 'summary'

def evaluate(id,trial,phase,step,scenario,candidate,seeds,proposal=None):
    results=[]
    for seed in seeds:
        check(id)
        with runner.connect() as db:old=db.execute('SELECT * FROM campaign_evaluations WHERE campaign=? AND trial=? AND phase=? AND step=? AND seed=?',(id,trial,phase,step,seed)).fetchone()
        if old:row=dict(old);row['body']=json.loads(row['body'])
        else:
            row=dict(campaign=id,trial=trial,phase=phase,step=step,seed=seed,job='',body=dict(proposal=proposal,candidate=candidate,status='pending',attempts=[]))
            with runner.connect() as db:
                cur=db.execute('INSERT INTO campaign_evaluations(campaign,trial,phase,step,seed,job,body) VALUES (?,?,?,?,?,?,?)',(id,trial,phase,step,seed,'',json.dumps(row['body'])));row['id']=cur.lastrowid
        if row['body']['status']=='completed':results.append(row['body']['metrics']);continue
        if row['job']:
            previous=runner.job(row['job'])
            if (previous['status']=='failed'
                    and (previous['error'] or '').endswith(': database is locked')
                    and runner.can_extract(row['job'])):
                runner.retry_extraction(row['job'])
            elif previous['status'] in ['failed','interrupted','cancelled'] or row['body']['status']=='measurement_incomplete':
                row['body']['attempts'].append(dict(job=row['job'],status='measurement_incomplete' if row['body']['status']=='measurement_incomplete' else previous['status'],error=previous.get('error') or row['body'].get('objective',{}).get('reason')));row['job']=''
        if not row['job']:
            s=scenario.model_copy(deep=True);s.experiment.seed=seed;s.experiment.record_confirmed_drops=True
            row['job']=runner.submit(s,candidate,retention=retention_policy(id)); row['body']['started']=time.time();row['body']['status']='pending';save_evaluation(row)
        while runner.job(row['job'])['status'] in ['queued','validating','running','exporting','extracting']:
            check(id);time.sleep(.2)
        state=runner.job(row['job']);check(id)
        if state['status']!='completed':
            status_file=runner.DATA/'runs'/row['job']/'objective-status.json'
            if status_file.exists():
                row['body'].update(status='measurement_incomplete',objective=json.loads(status_file.read_text()));save_evaluation(row)
            raise RuntimeError(f"Simulation {row['job']} {state['status']}: {state['error']}")
        metrics=json.loads((runner.DATA/'runs'/row['job']/'metrics.json').read_text())
        try:summary=aggregate([metrics])
        except IncompleteDropMeasurements as exc:
            row['body'].update(status='measurement_incomplete',objective=dict(policy=POLICY_VERSION,feasible=None,loss_feasibility='unknown',reason=str(exc)));save_evaluation(row)
            raise
        row['body'].update(status='completed',metrics={**metrics,'traces':[]},objective=summary,finished=time.time())
        # Per-packet traces never enter the campaign database; run retention is applied by the runner.
        for flow in row['body']['metrics']['flows'].values():flow.pop('latency_trace',None)
        row['body']['metrics'].pop('scalars',None)
        save_evaluation(row);results.append(row['body']['metrics'])
    return aggregate(results)

def checkpoint(path,state):
    runner.write_json(path,{k:v for k,v in state.items() if k!='adapter'})

def work(id):
    try:
        body=get(id)['body']
        if body.get('objective')!=POLICY_VERSION:raise ValueError('Objective policy changed; create a new campaign. Historical results are preserved.')
        if body.get('initialization',{}).get('version')!=INITIALIZATION_VERSION:raise ValueError('Initialization protocol changed; create a new campaign. Historical results are preserved.')
        spec=CampaignSpec.model_validate(body['spec']);trials=get(id)['trials']
        for si,frozen in enumerate(body['scenarios']):
            s=Scenario.model_validate(frozen['scenario']);space=SearchSpace(s,spec.cap,spec.lower,spec.upper)
            evaluate(id,f's{si}/baseline','baseline',0,s,None,spec.search_seeds+spec.validation_seeds)
            for algorithm in spec.algorithms:
                for repeat in range(spec.repetitions):
                    check(id);key=f's{si}/{algorithm}/r{repeat}';path=directory(id)/(key.replace('/','-')+'.checkpoint.json')
                    state=json.loads(path.read_text()) if path.exists() else new_search()
                    adapter=Adapter(algorithm,space.dimension,spec.optimizer_seed+repeat,spec.budget,spec.algorithm_options.get(algorithm),
                                    starting_proposal=frozen['starting_configuration']['proposal'])

                    def search_candidate(step, proposal, candidate):
                        result=evaluate(id,key,'search',step,s,candidate,spec.search_seeds,proposal)
                        with runner.connect() as db:
                            rows=db.execute("SELECT json_extract(body,'$.metrics.cost') FROM campaign_evaluations WHERE campaign=? AND trial=? AND phase='search' AND step=?", (id,key,step)).fetchall()
                        costs=[json.loads(row[0]) for row in rows if row[0]]
                        return result,sum(cost.get(stage,0) for cost in costs for stage in COMPUTE_STAGES)

                    def publish_search(state):
                        checkpoint(path,state)
                        if state['history']:
                            trials[key]=dict(scenario=s.name,algorithm=algorithm,repeat=repeat,dimension=space.dimension,
                                             evaluations=len(state['history']),best=state['best'],history=state['history'],
                                             settings=adapter.settings,optimizer_seconds=state['optimizer_seconds'],
                                             ask_seconds=state.get('ask_seconds',0),tell_seconds=state.get('tell_seconds',0),status='searching')
                            runner.write_json(directory(id)/'trials.json',trials)

                    run_search(adapter,space,spec.budget,state,frozen['starting_configuration']['proposal'],
                               search_candidate,publish_search,lambda:check(id))
                    if key not in trials or trials[key].get('status')!='completed':
                        publish_search(state)
                    validation=evaluate(id,key,'validation',0,s,state['best']['candidate'],spec.validation_seeds)
                    trials[key].update(status='completed',validation=validation,actual_evaluations=state['n'],optimizer_seconds=state['optimizer_seconds']);runner.write_json(directory(id)/'trials.json',trials)
        check(id);status(id,'completed')
    except InterruptedError:
        for row in evaluations_all(id):
            if row['job'] and row['body']['status']!='completed':runner.cancel(row['job'])
    except Exception as e:
        if get(id)['status']=='running':status(id,'paused',str(e))
    finally:
        with _guard:_active.discard(id)

def export(id):
    row=get(id);rows=evaluations_all(id)
    def csv_text(fields,items):
        stream=io.StringIO();w=csv.DictWriter(stream,fields);w.writeheader();w.writerows(items);return stream.getvalue()
    ev=[];flows=[]
    for r in rows:
        b=r['body'];o=b.get('objective',{});base={k:r[k] for k in ['trial','phase','step','seed','job']}
        ev.append(dict(base,status=b['status'],policy=o.get('policy'),score=o.get('score'),feasible=o.get('feasible'),loss_feasibility=o.get('loss_feasibility'),deadline_violation=o.get('violation'),loss_violation=o.get('loss_violation'),constraint_violation=o.get('constraint_violation'),latency_seconds=o.get('latency_seconds'),attempts=len(b['attempts'])+bool(r['job']),**{k:b.get('metrics',{}).get('cost',{}).get(k) for k in ['simulation_seconds','export_seconds','extraction_seconds','queue_wait_seconds']}))
        for flow,m in b.get('metrics',{}).get('flows',{}).items():
            flows.append(dict(base,flow=flow,measurement_unit=m.get('measurement_unit','packet'),packets_per_unit=m.get('packets_per_unit',1),scored_received=m.get('scored_received'),scored_missing=m.get('scored_missing_at_horizon'),excluded_units=m.get('deadline_unmatured'),packet_generated=m.get('packet_diagnostics',{}).get('generated'),packet_received=m.get('packet_diagnostics',{}).get('received'),packet_confirmed_drops=m.get('packet_diagnostics',{}).get('confirmed_drops'),generated=m['generated'],received=m['received'],missing=m['missing_at_horizon'],confirmed_drops=m.get('confirmed_drops'),drop_attribution_complete=m.get('confirmed_drop_attribution_complete'),deadline_misses=m['deadline_misses'],deadline_denominator=m['deadline_denominator'],latency_min=m['latency_seconds']['min'],latency_max=m['latency_seconds']['max'],latency_mean=m['latency_seconds']['mean'],latency_p95=m['latency_seconds']['p95'],jitter_mean_abs=m.get('mean_absolute_ipdv_seconds')))
    trial_rows=[dict(trial=k,initialization=row['body'].get('initialization',{}).get('version'),scenario=t['scenario'],algorithm=t['algorithm'],repeat=t['repeat'],dimension=t['dimension'],evaluations=t['evaluations'],status=t['status'],first_feasible=next((h['evaluation'] for h in t['history'] if h['objective']['feasible']),None),first_feasible_seconds=next((h['elapsed_seconds'] for h in t['history'] if h['objective']['feasible']),None),optimizer_seconds=t.get('optimizer_seconds',t.get('tell_seconds',0)+t.get('ask_seconds',0)),best_evaluation=t['best']['evaluation'],validation_feasible=t.get('validation',{}).get('feasible'),validation_latency=t.get('validation',{}).get('latency_seconds')) for k,t in row['trials'].items()]
    files={'campaign.json':json.dumps(dict(campaign=row,evaluations=rows),indent=2),'campaign.csv':csv_text(['id','name','status'],[dict(id=id,name=row['body']['spec']['name'],status=row['status'])])}
    for name,data,fields in [('evaluations',ev,['trial','phase','step','seed','job','status','policy','score','feasible','loss_feasibility','deadline_violation','loss_violation','constraint_violation','latency_seconds','attempts','simulation_seconds','export_seconds','extraction_seconds','queue_wait_seconds']),('flows',flows,['trial','phase','step','seed','job','flow','measurement_unit','packets_per_unit','scored_received','scored_missing','excluded_units','packet_generated','packet_received','packet_confirmed_drops','generated','received','missing','confirmed_drops','drop_attribution_complete','deadline_misses','deadline_denominator','latency_min','latency_max','latency_mean','latency_p95','jitter_mean_abs']),('trials',trial_rows,['trial','initialization','scenario','algorithm','repeat','dimension','evaluations','status','first_feasible','first_feasible_seconds','optimizer_seconds','best_evaluation','validation_feasible','validation_latency'])]:files[name+'.csv']=csv_text(fields,data)
    for name in ['specification.json','environment.json']:
        path=directory(id)/name
        if path.exists():files[name]=path.read_text()
    return files

def main():
    parser=argparse.ArgumentParser(description='Persistent CBS optimization campaigns')
    parser.add_argument('action',choices=['preview','create','start','resume','cancel','status','list','export'])
    parser.add_argument('target',nargs='?');parser.add_argument('--output',type=Path,default=Path('var/campaign-export'))
    a=parser.parse_args();runner.init();init()
    if a.action in ['preview','create']:
        spec=CampaignSpec.model_validate_json(Path(a.target).read_text());print(json.dumps(preview(spec) if a.action=='preview' else {'id':create(spec)},indent=2))
    elif a.action in ['start','resume']:
        start(a.target)
        while get(a.target)['status']=='running':time.sleep(.5)
        print(json.dumps(get(a.target),indent=2))
        if get(a.target)['status']!='completed':raise SystemExit(1)
    elif a.action=='cancel':cancel(a.target)
    elif a.action=='export':
        a.output.mkdir(parents=True,exist_ok=True)
        for name,value in export(a.target).items():(a.output/name).write_text(value)
    else:print(json.dumps(list_campaigns() if a.action=='list' else get(a.target),indent=2))

if __name__=='__main__':main()
