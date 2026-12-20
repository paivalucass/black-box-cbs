"""Scheduler-independent, replayable optimizer search."""
import time


COMPUTE_STAGES = ('simulation_seconds', 'export_seconds', 'extraction_seconds')


def new_search():
    return dict(replay=[], cost_seconds=0., optimizer_seconds=0., n=0,
                best=None, batch=[], scores=[], history=[])


def run_search(adapter, space, budget, state, starting_proposal, evaluate, save, check):
    """Evaluate in ask/tell order with the current batch in the checkpoint.

    The evaluator must commit each observation before returning, and must
    return the same observation if replay asks for a completed candidate.
    """
    for generation in state['replay']:
        if adapter.ask() != generation['proposals']:
            raise RuntimeError('Optimizer replay differs from its checkpoint')
        adapter.tell(generation['proposals'], generation['scores'])
    if state['batch'] and adapter.ask() != state['batch']:
        raise RuntimeError('Pending optimizer batch differs from checkpoint')

    while state['n'] < budget:
        check()
        if not state['batch']:
            before = time.monotonic()
            state['batch'] = adapter.ask()
            state['ask_seconds'] = time.monotonic() - before
            state['optimizer_seconds'] += state['ask_seconds']
            state['scores'] = []
            save(state)
            if not state['batch']:
                break

        batch = state['batch']
        available = min(len(batch), budget - state['n'])
        while len(state['scores']) < available:
            proposal = batch[len(state['scores'])]
            step = state['n'] + len(state['scores'])
            if step == 0 and proposal != starting_proposal:
                raise ValueError('Optimizer did not propose the shared starting configuration first')
            candidate = space.apply(proposal)
            result, elapsed = evaluate(step, proposal, candidate)
            state['scores'].append(result['score'])
            if state['best'] is None or result['score'] < state['best']['objective']['score']:
                state['best'] = dict(candidate=candidate, objective=result, evaluation=step + 1)
            state['cost_seconds'] += elapsed
            state['history'].append(dict(evaluation=step + 1, objective=result, incumbent=state['best']['objective'],
                                         elapsed_seconds=state['cost_seconds'] + state['optimizer_seconds']))
            save(state)
        if available == len(batch):
            before = time.monotonic()
            adapter.tell(batch, state['scores'])
            elapsed = time.monotonic() - before
            state['replay'].append(dict(proposals=batch, scores=state['scores']))
            state['optimizer_seconds'] += elapsed
            state['tell_seconds'] = state.get('tell_seconds', 0.) + elapsed
        state['n'] += available
        state['batch'] = []
        state['scores'] = []
        save(state)

    if state['best'] is None:
        raise RuntimeError('Optimizer terminated without any candidate')
