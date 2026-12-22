"""Seeded ask/tell adapters; imports are lazy so manual simulations stay usable."""
import importlib.metadata
import random
import threading
from functools import wraps
import numpy as np

ALGORITHMS=['bo','ga','cmaes','pso','de','random']
INITIALIZATION_VERSION='shared-saved-idleslopes-v1'
INITIALIZATION_OPTIONS={'x0','sampling','initial','initialization','n_sample_points','eval_initial_x','starting_proposal'}

def dependencies(algorithms):
    names=['numpy']
    if 'bo' in algorithms:names+=['scikit-optimize']
    if set(algorithms)-{'bo','random'}:names+=['pymoo','cma']
    try:return {n:importlib.metadata.version(n) for n in names}
    except importlib.metadata.PackageNotFoundError as e:raise ValueError(f'Install requirements-optimization.txt before starting this campaign: {e}') from e

_rng_lock=threading.RLock()
def isolated_rng(method):
    @wraps(method)
    def call(self,*args,**kwargs):
        with _rng_lock:
            numpy_state=np.random.get_state();python_state=random.getstate()
            if hasattr(self,'_np_state'):
                np.random.set_state(self._np_state);random.setstate(self._py_state)
            else:
                seed=args[2] if len(args)>2 else kwargs['seed']
                np.random.seed(seed);random.seed(seed)
            try:return method(self,*args,**kwargs)
            finally:
                self._np_state=np.random.get_state();self._py_state=random.getstate()
                np.random.set_state(numpy_state);random.setstate(python_state)
    return call

class Adapter:
    @isolated_rng
    def __init__(self, name, dimension, seed, budget, options=None, *, starting_proposal):
        if set(options or {}) & INITIALIZATION_OPTIONS:raise ValueError('The campaign controls the shared starting configuration')
        self.name=name;self.rng=np.random.default_rng(seed);self.pending=None
        self.start_point = np.array(starting_proposal, dtype=float, copy=True)
        if (self.start_point.shape != (dimension,) or not np.isfinite(self.start_point).all()
                or (self.start_point < 0).any() or (self.start_point > 1).any()):
            raise ValueError('Invalid shared starting proposal')
        self.settings=dict(name=name,dimension=dimension,seed=seed,options=options or {},initialization=INITIALIZATION_VERSION,starting_proposal=self.start_point.tolist())
        self.dimension=dimension
        self.start_score=None
        self.initial_batch=True
        self.reuse_start=False
        if name=='bo':
            from skopt import Optimizer
            settings=dict(base_estimator='GP',n_initial_points=min(20,budget),acq_func='EI',acq_optimizer='sampling',acq_optimizer_kwargs={'n_points':2048},random_state=seed)
            settings.update(options or {});self.engine=Optimizer([(0.,1.)]*dimension,**settings);self.settings['effective']=settings
        elif name!='random':
            from pymoo.core.problem import Problem
            from pymoo.algorithms.soo.nonconvex.ga import GA
            from pymoo.algorithms.soo.nonconvex.de import DE
            from pymoo.algorithms.soo.nonconvex.pso import PSO
            from pymoo.algorithms.soo.nonconvex.cmaes import CMAES
            options=options or {}
            constructors={'ga':GA,'de':DE,'pso':PSO,'cmaes':CMAES}
            defaults={'pop_size':20} if name!='cmaes' else {'x0':self.start_point.copy(),'sigma':.25,'restarts':0}
            defaults.update(options)
            self.engine=constructors[name](**defaults)
            self.engine.setup(Problem(n_var=dimension,n_obj=1,xl=0.,xu=1.),seed=seed,termination=('n_eval',budget),verbose=False)
            self.settings['effective']={k:(v.tolist() if isinstance(v,np.ndarray) else v) for k,v in defaults.items()}
            self.settings['library_defaults']=repr(self.engine.__dict__)

    @isolated_rng
    def ask(self):
        if self.start_score is None:return [self.start_point.tolist()]
        if self.name=='random':return self.rng.random((1,self.dimension)).tolist()
        if self.name=='bo':return [self.engine.ask()]
        if not self.engine.has_next():return []
        self.pending=self.engine.ask()
        if self.pending is None:return []
        if self.initial_batch:
            # Keep the native initial population, replacing one member with the
            # common point whose score was already measured by this trial.
            self.pending[0].set('X',self.start_point.copy())
            self.reuse_start=True
            self.initial_batch=False
            if len(self.pending)==1:
                self._tell_population([self.start_score],0)
                self.reuse_start=False
                if not self.engine.has_next():return []
                self.pending=self.engine.ask()
                return [] if self.pending is None else self.pending.get('X').tolist()
            return self.pending.get('X')[1:].tolist()
        return self.pending.get('X').tolist()

    def _tell_population(self,scores,new_evaluations):
        self.pending.set('F',np.asarray(scores).reshape(-1,1))
        self.pending.set('G',np.empty((len(scores),0)))
        self.pending.set('H',np.empty((len(scores),0)))
        for individual in self.pending:individual.evaluated.update(['F','G','H'])
        self.engine.evaluator.n_eval+=new_evaluations
        self.engine.tell(infills=self.pending)
        self.pending=None

    @isolated_rng
    def tell(self, proposals, scores):
        if self.start_score is None:
            if proposals!=[self.start_point.tolist()] or len(scores)!=1:raise ValueError('First feedback must evaluate the common starting configuration')
            self.start_score=float(scores[0])
            if self.name=='bo':self.engine.tell(self.start_point.tolist(),self.start_score)
            elif self.name=='cmaes':
                # LocalSearch initializes CMA-ES by evaluating x0. Supply the
                # common evaluation rather than requesting a second simulation.
                self.pending=self.engine.ask()
                if len(self.pending)!=1 or not np.array_equal(self.pending[0].X,self.start_point):raise ValueError('CMA-ES initialization differs from the common point')
                self._tell_population([self.start_score],1)
                self.initial_batch=False
            elif self.name!='random':self.engine.evaluator.n_eval=1
            return
        if self.name=='bo':self.engine.tell(proposals[0],scores[0])
        elif self.name!='random':
            values=[self.start_score]+scores if self.reuse_start else scores
            self.reuse_start=False
            self._tell_population(values,len(scores))
