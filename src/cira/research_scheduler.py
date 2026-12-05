"""Explainable experiment selection and one admission path for all entry points."""
import json
from typing import Literal
from pydantic import Field
from .models import Model
from .research_contracts import ExperimentDesign, Alternative, Rating

DEFAULT_WEIGHTS={'D':3.,'R':2.,'U':1.,'C':1.,'N':2.}


def rank_candidates(service,study_id,alternatives):
    """The analyst supplies hypotheses; runtime computes cost and feasible budget."""
    if not 2<=len(alternatives)<=4:
        raise ValueError('Exploration requires two to four competing candidate experiments')
    study=service.store.spec(study_id)
    budget=service.store.budget_snapshot(study_id)['remaining']
    from .provenance import read_contract
    weights={**DEFAULT_WEIGHTS,**read_contract(service.store,study_id).get('authorization',{}).get('selection_weights',{})}
    ranked=[]
    jobs={job['run_id']:job for job in service.store.jobs(study_id)}
    for raw in alternatives:
        item=Alternative.model_validate(raw)
        if set(item.ratings)!=set(DEFAULT_WEIGHTS):raise ValueError('Rate D, R, U, C and N with explicit reasons')
        from .models import RunProposal
        proposal=RunProposal.model_validate(item.proposal)
        reasons=[]
        parents=[jobs.get(identifier) for identifier in item.design.parent_run_ids]
        if any(parent is None for parent in parents):reasons.append('Parent run is not in this study')
        if item.design.fidelity in {'full','heldout'}:
            previous='pilot' if item.design.fidelity=='full' else 'full'
            if not any(parent and (json.loads(parent['spec']).get('design') or {}).get('fidelity')==previous
                       and json.loads(parent['result'] or '{}').get('evaluation_status')=='valid' for parent in parents):
                reasons.append('Promotion requires a valid '+previous+' parent')
        if proposal.seconds>study.policy.per_run_seconds or proposal.seconds>budget['seconds'] or budget['runs']<1:
            reasons.append('Insufficient approved compute budget')
        for name,value in proposal.parameters.items():
            if name not in study.policy.parameters:reasons.append('Unapproved parameter: '+name)
            else:
                try:study.policy.parameters[name].check(name,value)
                except ValueError as exc:reasons.append(str(exc))
        ratings={key:value.model_dump() for key,value in item.ratings.items()}
        ratings['C']={'level':min(1.,proposal.seconds/study.policy.per_run_seconds),
                      'reason':'Reserved walltime / approved per-run walltime; deterministic cost proxy'}
        score=sum(weights[k]*ratings[k]['level']*(1 if k in {'D','R','U'} else -1) for k in weights)
        ranked.append({**item.model_dump(mode='json'),'ratings':ratings,'score':score,
                       'weights':weights,'admissible':not reasons,'admission_notes':reasons})
    if len({r['id'] for r in ranked})!=len(ranked):raise ValueError('Candidate IDs must be distinct')
    return sorted(ranked,key=lambda r:(not r['admissible'],-r['score'],r['id']))


def prepare_decision(service,study_id,decision):
    """Normalize once, before recording the immutable analyst decision."""
    study=service.store.spec(study_id)
    if decision.action!='experiment' or not study.contract_id or study.research_intent!='explore':return decision
    ranked=rank_candidates(service,study_id,decision.alternatives)
    if not ranked[0]['admissible']:raise ValueError('No candidate fits the current authorization and budget; clarify or stop')
    selected=ranked[0]
    from .models import RunProposal
    return decision.model_copy(update={'proposal':RunProposal.model_validate(selected['proposal']),
        'design':ExperimentDesign.model_validate(selected['design']), 'alternatives':[Alternative.model_validate(v) for v in ranked],
        'selected_candidate_id':selected['id']})


class ExperimentAdmission:
    def __init__(self,service):
        self.service,self.store=service,service.store

    def check(self,study,proposal,run):
        if not study.contract_id:return  # Original sequential records retain their original policy.
        state=self.store.state(study.study_id)
        if not state.goal_authorized:raise ValueError('Contract study requires explicit goal authorization')
        if run.purpose=='test':return  # Frozen configuration and one-time test gate live in submit_batch.
        if study.research_intent=='benchmark':
            from .benchmarks import Benchmarks
            Benchmarks(self.service).admit(study,proposal)
            run.design = proposal.design
            return
        if not proposal.design:raise ValueError('A contract experiment requires a discriminating design')
        design=ExperimentDesign.model_validate(proposal.design)
        if study.research_intent=='explore':
            if not proposal.decision_id:raise ValueError('Exploration requires a persisted decision_id')
            from .analysis import AnalysisQueue
            item=AnalysisQueue(self.service).get(proposal.decision_id)
            if item['study_id']!=study.study_id or not item['decision']:raise ValueError('Decision does not belong to this study')
            selected=item['decision']
            expected=dict(selected['proposal']); expected.update(run_id=proposal.run_id,decision_id=proposal.decision_id,design=selected['design'])
            from .models import RunProposal
            if RunProposal.model_validate(expected)!=proposal:raise ValueError('Run differs from its persisted selected decision')
        elif design.intent!='reproduce':raise ValueError('Reproduction must declare its reproduction design')
        parents=[]
        for identifier in design.parent_run_ids:
            row=self.store.job(identifier)
            if row['study_id']!=study.study_id:raise ValueError('Experiment parent belongs to another study')
            if row['status'] not in {'completed','failed','cancelled'}:raise ValueError('Parent experiment is not terminal')
            parents.append(row)
        if design.intent=='replicate' and (not design.replicate_group or not parents):
            raise ValueError('Replicates require a group and a source run')
        if design.fidelity in {'full','heldout'}:
            previous='pilot' if design.fidelity=='full' else 'full'
            if not any((json.loads(p['spec']).get('design') or {}).get('fidelity')==previous and
                       json.loads(p['result'] or '{}').get('evaluation_status')=='valid' for p in parents):
                raise ValueError('Promotion requires a valid '+previous+' parent')
        if parents:
            original=json.loads(parents[0]['spec'])
            actual_changes={name for name in set(original['parameters'])|set(run.parameters) if original['parameters'].get(name)!=run.parameters.get(name)}
            actual_changes.update(name for name in ('candidate_code_revision','seed','case_id','seconds') if original.get(name)!=getattr(run,name))
            declared={factor.name.removeprefix('parameters.') for factor in design.changed_factors}
            if actual_changes-declared:raise ValueError('Undeclared experimental factors: '+str(sorted(actual_changes-declared)))
            for factor in design.changed_factors:
                name=factor.name.removeprefix('parameters.')
                if name in run.parameters and (original['parameters'].get(name)!=factor.old or run.parameters[name]!=factor.new):
                    raise ValueError('Declared factor values disagree with immutable configurations: '+name)
                if name in {'candidate_code_revision','seed','case_id','seconds'} and (original.get(name)!=factor.old or getattr(run,name)!=factor.new):
                    raise ValueError('Declared factor values disagree with the run: '+name)
        run.design=design.model_dump(mode='json')


def experiment_tree(store,study_id,*,jobs=None):
    nodes=[]; edges=[]
    for row in store.jobs(study_id) if jobs is None else jobs:
        run=json.loads(row['spec']); design=run.get('design') or {}
        nodes.append({'run_id':row['run_id'],'status':row['status'],'decision_id':run.get('decision_id'),
                      'algorithm_id':run.get('algorithm_id') or run['algorithm'],'variant':run.get('physics_variant'),'backend':run['backend'],'created':row['created'],
                      'design':design,'evaluation':run['evaluation'],'data_class':run.get('inputs',{}).get('data_class','synthetic_public'),'parameters':run['parameters'],'result':json.loads(row['result']) if row['result'] else None})
        edges.extend({'from':parent,'to':row['run_id'],'hypothesis_id':design.get('hypothesis_id')} for parent in design.get('parent_run_ids',[]))
    return {'nodes':nodes,'edges':edges}
