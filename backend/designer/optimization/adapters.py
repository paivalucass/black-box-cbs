"""Seeded ask/tell adapters; imports are lazy so manual simulations stay usable."""
import importlib.metadata
import random
import threading
from functools import wraps
import numpy as np

ALGORITHMS=['bo','ga','cmaes','pso','de','random']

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
    def __init__(self, name, dimension, seed, budget, options=None):
        self.name=name;self.rng=np.random.default_rng(seed);self.pending=None
        self.settings=dict(name=name,dimension=dimension,seed=seed,options=options or {})
        self.dimension=dimension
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
            defaults={'pop_size':20} if name!='cmaes' else {'x0':np.full(dimension,.5),'sigma':.25,'restarts':0}
            defaults.update(options)
            self.engine=constructors[name](**defaults)
            self.engine.setup(Problem(n_var=dimension,n_obj=1,xl=0.,xu=1.),seed=seed,termination=('n_eval',budget),verbose=False)
            self.settings['effective']={k:(v.tolist() if isinstance(v,np.ndarray) else v) for k,v in defaults.items()}
            self.settings['library_defaults']=repr(self.engine.__dict__)

    @isolated_rng
    def ask(self):
        if self.name=='random':return self.rng.random((1,self.dimension)).tolist()
        if self.name=='bo':return [self.engine.ask()]
        if not self.engine.has_next():return []
        self.pending=self.engine.ask()
        if self.pending is None:return []
        return self.pending.get('X').tolist()

    @isolated_rng
    def tell(self, proposals, scores):
        if self.name=='bo':self.engine.tell(proposals[0],scores[0])
        elif self.name!='random':
            self.pending.set('F',np.asarray(scores).reshape(-1,1));self.pending.set('G',np.empty((len(scores),0)));self.pending.set('H',np.empty((len(scores),0)))
            for individual in self.pending:individual.evaluated.update(['F','G','H'])
            self.engine.tell(infills=self.pending);self.pending=None
