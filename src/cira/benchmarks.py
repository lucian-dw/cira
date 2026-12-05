"""Explicit benchmark matrices; failures remain in denominators and protocols stay separate."""
import itertools
import json
import statistics
import time
from typing import Literal
from pydantic import Field
from .config import write_json
from .models import Model, RunProposal, StudySpec, ParameterRule, TERMINAL


class BenchmarkMethod(Model):
    id: str
    algorithm: str
    physics_variant: str | None = None
    parameters: dict = Field(default_factory=dict)
    candidate_revision: str | None = None
    parent_run_ids: list[str] = Field(default_factory=list)


class BenchmarkSuite(Model):
    suite_id: str = Field(pattern=r'^[A-Za-z0-9][A-Za-z0-9_-]{0,35}$')
    template_study_id: str
    cases: list[str] = Field(min_length=1)
    methods: list[BenchmarkMethod] = Field(min_length=1)
    seeds: list[int] = Field(min_length=1)
    budgets_seconds: list[float] = Field(min_length=1)
    approved_by: str = Field(min_length=1)
    rationale: str = Field(min_length=1)
    comparison_factors: list[str] = Field(default_factory=lambda:['algorithm'])
    fidelity: Literal['unit','pilot','full','heldout'] = 'pilot'


def study_contract(study,settings,owner,intent):
    from .scientific_contracts import ResearchContract
    case=settings.cases.get(study.case_id,{})
    problem=case.get('problem',{})
    return ResearchContract(contract_id='contract-'+study.study_id,study_id=study.study_id,owner=owner,research_intent=intent,
        modality=study.backend,observation_domain=problem.get('observation',{}).get('domain','synthetic'),
        unknown_quantity=problem.get('unknown',{}).get('quantity','image'),
        forward_model_id=problem.get('forward_model',{}).get('model_id','fake-phantom'),
        conventions={'units':study.evaluation.units,'grid':study.evaluation.grid,'device':case.get('device','cpu')},
        dataset={'case_id':study.case_id,'partition':study.evaluation.partition},algorithm={'id':study.algorithm_id or study.algorithm},
        evaluation=study.evaluation.model_dump(mode='json'),authorization={'approved_by':owner},
        data_class=case.get('data_class','synthetic_public'))


class Benchmarks:
    def __init__(self,service):self.service,self.store=service,service.store

    def create(self,value):
        suite=BenchmarkSuite.model_validate(value)
        template=self.store.spec(suite.template_study_id)
        entries=[]
        for index,(case_id,method,seed,seconds) in enumerate(itertools.product(suite.cases,suite.methods,suite.seeds,suite.budgets_seconds)):
            if seconds<=0 or seconds>template.policy.per_run_seconds:raise ValueError('Suite exceeds approved per-run ceiling')
            sid=f'{suite.suite_id}-{index+1:03d}'
            parents = [self.store.job(identifier) for identifier in method.parent_run_ids]
            if suite.fidelity in {'full','heldout'}:
                previous = 'pilot' if suite.fidelity=='full' else 'full'
                if not any(json.loads(p['result'] or '{}').get('evaluation_status')=='valid'
                           and (json.loads(p['spec']).get('design') or {}).get('fidelity')==previous for p in parents):
                    raise ValueError('Benchmark promotion requires a valid '+previous+' parent')
            design = {'hypothesis_id':suite.suite_id, 'parent_run_ids':method.parent_run_ids,
                      'intent':'verify', 'fidelity':suite.fidelity,
                      'expected_observations':['Compare frozen methods under the declared common protocol'],
                      'comparison_plan':suite.rationale}
            entries.append({'entry_id':str(index+1),'study_id':sid,'case_id':case_id,'method':method.model_dump(mode='json'),'seed':seed,
                'proposal':RunProposal(run_id=sid+'-run',parameters=method.parameters,seconds=seconds,seed=seed,
                    candidate_revision=method.candidate_revision,suite_id=suite.suite_id,suite_entry=str(index+1),design=design).model_dump(mode='json')})
        if len(entries)>100:raise ValueError('Split a suite larger than 100 jobs into explicit batches')
        body={**suite.model_dump(mode='json'),'entries':entries,'reserved_walltime_ceiling':sum(e['proposal']['seconds'] for e in entries)}
        with self.store.connect() as db:
            old=db.execute('SELECT body FROM benchmark_suites WHERE suite_id=?',(suite.suite_id,)).fetchone()
            if old and json.loads(old[0])!=body:raise ValueError('Suite identity is immutable')
            db.execute('INSERT OR IGNORE INTO benchmark_suites VALUES(?,?,?)',(suite.suite_id,json.dumps(body),time.time()))
        from .provenance import save_contract
        from .policy import approve, current_approval
        from .domain_flows.research import ResearchController
        for entry in entries:
            method=entry['method']; case=self.service.settings.cases.get(entry['case_id'],{})
            policy=template.policy.model_copy(deep=True)
            policy.parameters={**policy.parameters,**{name:ParameterRule(kind='choice',choices=[v],permission='advanced') for name,v in method['parameters'].items()}}
            policy.max_runs=1; policy.total_seconds=entry['proposal']['seconds']; policy.final_test_reserved=False
            policy.approved_by=suite.approved_by; policy.ledger_version='elapsed-v2'
            study=template.model_copy(update={'study_id':entry['study_id'],'case_id':entry['case_id'],'algorithm':method['algorithm'],
                'algorithm_id':method['algorithm'],'physics_variant':method['physics_variant'],'seed':entry['seed'],
                'policy':policy,'candidates':[],'baseline_parameters':method['parameters'],'contract_id':None,'contract_revision':None,
                'research_intent':'benchmark','research_mode':'sequential',
                'evaluation':template.evaluation.model_validate(case['evaluation']) if case else template.evaluation})
            try:existing=self.store.spec(study.study_id)
            except KeyError:self.store.create_study(study)
            contract=save_contract(self.store,study_contract(study,self.service.settings,suite.approved_by,'benchmark'))
            if current_approval(self.store,study.study_id) is None:
                approve(self.store,study.study_id,{'actor':suite.approved_by,'contract_revision':1,'datasets':[study.case_id],
                    'data_classes':[contract.data_class],'compute_budget':{'per_run_seconds':study.policy.per_run_seconds},
                    'candidate_revisions':[method['candidate_revision']] if method['candidate_revision'] else []})
            ResearchController(self.service).authorize_goal(study.study_id)
        return body

    def read(self,suite_id):
        with self.store.connect() as db:row=db.execute('SELECT body FROM benchmark_suites WHERE suite_id=?',(suite_id,)).fetchone()
        if row is None:raise KeyError(suite_id)
        return json.loads(row[0])

    def admit(self,study,proposal):
        if not proposal.suite_id:raise ValueError('Benchmark request needs an approved suite identity')
        suite=self.read(proposal.suite_id)
        entry=next((e for e in suite['entries'] if e['entry_id']==proposal.suite_entry),None)
        if not entry or entry['study_id']!=study.study_id or RunProposal.model_validate(entry['proposal'])!=proposal:
            raise ValueError('Benchmark request differs from its approved matrix entry')

    def submit(self,suite_id):
        suite=self.read(suite_id)
        receipts=[]
        for entry in suite['entries']:
            receipt=self.service.submit(entry['study_id'],RunProposal.model_validate(entry['proposal']))
            state=self.store.state(entry['study_id'])
            if state.stage=='INTAKE':
                # A fixed suite has already selected its single experiment.
                # Completion goes directly to verification/reporting, never a
                # second generic baseline or a new model-selected search.
                state.baseline_run_id=entry['proposal']['run_id']
                state.stage='VERIFY'
                self.store.save_state(state)
            if receipt['status'] in TERMINAL:
                from .domain_flows.research import ResearchController
                ResearchController(self.service).advance(entry['study_id'])
            receipts.append(receipt)
        return receipts

    def report(self,suite_id):
        suite=self.read(suite_id); rows=[]; groups={}
        for entry in suite['entries']:
            try:job=self.service.get(entry['proposal']['run_id'])
            except KeyError:job={'status':'not_submitted','result':None}
            result=job.get('result') or {}; study=self.store.spec(entry['study_id'])
            row={'entry_id':entry['entry_id'],'run_id':entry['proposal']['run_id'],'case_id':entry['case_id'],
                'method':entry['method']['id'],'seed':entry['seed'],'seconds':entry['proposal']['seconds'],
                'protocol':study.evaluation.model_dump(mode='json'),'status':job['status'],
                'evaluation_status':result.get('evaluation_status'),'metric':result.get('metrics',{}).get(study.evaluation.metric),
                'elapsed_seconds':result.get('elapsed_seconds'),'stop_reason':result.get('stop_reason'),'simulated':study.backend=='fake'}
            rows.append(row)
            key=json.dumps([row['case_id'],row['seconds'],row['protocol']],sort_keys=True)
            groups.setdefault(key,[]).append(row)
        summaries=[]
        for key,group in groups.items():
            methods={}
            for method in {r['method'] for r in group}:
                subset=[r for r in group if r['method']==method]
                values=[r['metric'] for r in subset if r['status']=='completed' and r['evaluation_status']=='valid' and isinstance(r['metric'],(int,float))]
                methods[method]={'requested':len(subset),'valid':len(values),'mean':statistics.mean(values) if values else None,
                    'stdev':statistics.stdev(values) if len(values)>1 else None,
                    'statuses':{s:sum(r['status']==s for r in subset) for s in {r['status'] for r in subset}}}
            summaries.append({'comparison_scope':json.loads(key),'methods':methods})
        report={'suite_id':suite_id,'comparison_factors':suite['comparison_factors'],'rows':rows,'groups':summaries,
            'complete':all(r['status'] in TERMINAL for r in rows),'total_elapsed_seconds':sum(r['elapsed_seconds'] or 0 for r in rows),
            'interpretation':'Seeds are reported explicitly; deterministic repeats do not establish independent scientific generality.'}
        write_json(self.store.workspace/'benchmarks'/suite_id/'report.json',report)
        return report
