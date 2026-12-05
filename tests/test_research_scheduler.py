"""One controlled branch and one portable benchmark exercise the shared path."""
import json
from pathlib import Path

from cira.analysis import AnalysisQueue
from cira.benchmarks import Benchmarks, study_contract
from cira.bundle import export_bundle, prepare_replay, verify_replay
from cira.config import Settings, write_json
from cira.experiments.service import ExperimentService
from cira.experiments.worker import Worker
from cira.knowledge.cards import Knowledge
from cira.models import ExperienceCard, StudySpec
from cira.policy import approve
from cira.provenance import save_contract
from cira.domain_flows.research import ResearchController


def setup_service(path):
    config=path/'config.json'
    write_json(config,{'workspace':str(path/'work'),'data_root':str(path/'data'),'knowledge_root':str(path/'knowledge'),'watch_interval_seconds':.1})
    service=ExperimentService(Settings.load(config))
    study=StudySpec.model_validate_json((Path(__file__).parents[1]/'examples/fake-study.json').read_text())
    study.research_mode='adaptive'
    service.store.create_study(study)
    return service,study


def test_competing_design_is_selected_and_bound_to_run(tmp_path):
    service,study=setup_service(tmp_path)
    save_contract(service.store,study_contract(study,service.settings,'fixture reviewer','explore'))
    approve(service.store,study.study_id,{'actor':'fixture reviewer','contract_revision':1,'datasets':[study.case_id]})
    Knowledge(service.store).retain(ExperienceCard(card_id='prior',topic='Fixture',conditions={},action='control noise',observation='fixture',interpretation='simulated',hypothesis='noise',evidence=['fixture']))
    flow=ResearchController(service); flow.authorize_goal(study.study_id)
    analysis=flow.advance(study.study_id)['analysis']
    def option(identifier,discrimination,noise):
        return {'id':identifier,'proposal':{'run_id':'proposal-'+identifier,'parameters':{'noise':noise},'seconds':10},
            'design':{'hypothesis_id':'noise-vs-stopping','intent':'diagnose','expected_observations':['Compare noise under a fixed budget'],'comparison_plan':'fixed seed','fidelity':'pilot'},
            'predictions':{'noise':'lower error','stopping':'unchanged error'},
            'ratings':{key:{'level':discrimination if key=='D' else .5,'reason':'fixture rationale'} for key in 'DRUCN'},'risks':[]}
    options=[option('clear',.9,.08),option('redundant',.1,.2)]
    queue=AnalysisQueue(service)
    value=queue.receive(analysis['analysis_id'],{'action':'experiment','rationale':'Discriminate explanations',
        'evidence':[{'kind':'memory','id':'prior'}],'proposal':options[0]['proposal'],'alternatives':options})
    assert value['decision']['selected_candidate_id']=='clear'
    assert flow.apply_decision(analysis['analysis_id'])['status']=='applied'
    Worker(service.settings).run(until_idle=True)
    job=service.store.jobs(study.study_id)[0]
    assert job['status']=='completed',job['result']
    run=json.loads(job['spec'])
    assert run['design']['hypothesis_id']=='noise-vs-stopping' and run['decision_id']==analysis['analysis_id']
    flow.apply_decision(analysis['analysis_id'])
    assert len(service.store.jobs(study.study_id))==1


def test_benchmark_and_bundle_replay(tmp_path):
    service,study=setup_service(tmp_path)
    bench=Benchmarks(service)
    suite=bench.create({'suite_id':'fixture-suite','template_study_id':study.study_id,'cases':[study.case_id],
        'methods':[{'id':'high','algorithm':study.algorithm,'parameters':{'noise':.2}},
                   {'id':'low','algorithm':study.algorithm,'parameters':{'noise':.05}}],
        'seeds':[0],'budgets_seconds':[2],'approved_by':'fixture reviewer','rationale':'Controlled simulated replay',
        'comparison_factors':['noise']})
    bench.submit('fixture-suite'); Worker(service.settings).run(until_idle=True)
    report=bench.report('fixture-suite')
    assert report['complete'] and all(r['evaluation_status']=='valid' for r in report['rows'])
    assert all(service.store.state(e['study_id']).stage=='REPORT' for e in suite['entries'])
    from cira.evidence import EvidenceResolver
    reference={'kind':'run','id':report['rows'][0]['run_id']}
    assert EvidenceResolver(service,study.study_id).resolve(reference)['status']=='resolved'
    assert EvidenceResolver(service,'unrelated').resolve(reference)['status']=='restricted'
    path=tmp_path/'bundle'
    export_bundle(service,[e['study_id'] for e in suite['entries']],path)
    prepared=prepare_replay(path,tmp_path/'replay')
    replay=ExperimentService(Settings.load(prepared['config']))
    Worker(replay.settings).run(until_idle=True)
    assert verify_replay(replay,path)['all_reproduced']
