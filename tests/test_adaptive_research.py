import asyncio
import json
import time
from pathlib import Path

import pytest

from cira.analysis import AnalysisQueue
from cira.config import Settings
from cira.experiments.service import ExperimentService
from cira.experiments.worker import Worker
from cira.knowledge.cards import Knowledge, conditions_for_study
from cira.models import ExperienceCard, StudySpec
from cira.domain_flows.research import ResearchController


@pytest.fixture
def service(tmp_path):
    config = tmp_path/'config.json'
    config.write_text(json.dumps({'workspace':str(tmp_path/'workspace'), 'data_root':str(tmp_path/'data'),
                                 'knowledge_root':str(tmp_path/'knowledge'), 'watch_interval_seconds':.1}))
    service = ExperimentService(Settings.load(config))
    study = StudySpec.model_validate_json((Path(__file__).parents[1]/'examples/fake-study.json').read_text())
    study.research_mode = 'adaptive'
    study.policy.ledger_version = 'elapsed-v2'
    service.store.create_study(study)
    Knowledge(service.store, service.settings).retain(ExperienceCard(card_id='prior', topic='noise control',
        conditions=conditions_for_study(study, service.settings), action='compare one noise setting',
        observation='simulated fixture only', interpretation='not physical evidence', hypothesis='lower fixture noise lowers error', evidence=['fixture']))
    return service


def decision(action, ref, **extra):
    return {'action':action, 'rationale':'Inspect evidence under the approved fixed protocol.',
            'hypothesis':'A single parameter control distinguishes the simulated noise effect.',
            'evidence':[ref], **extra}


def finish(worker, service, count):
    deadline = time.monotonic()+8
    while time.monotonic()<deadline:
        worker.tick()
        if len([j for j in service.store.jobs() if j['status']=='completed']) == count:
            return
        time.sleep(.03)
    raise AssertionError('bounded fake job did not complete')


def test_external_research_loop_restart_pause_and_reuse(service):
    flow = ResearchController(service)
    flow.authorize_goal('fake-demo')
    initial = flow.advance('fake-demo')['analysis']
    queue = AnalysisQueue(service)
    read = asyncio.run(queue.read_tool(initial['analysis_id'], 'search_experience', {'query':'noise'}))
    assert read['ok'] and 'prior' in json.dumps(read)
    first = decision('experiment', {'kind':'memory','id':'prior'}, proposal={'run_id':'proposal','parameters':{'noise':.2},'seconds':10})
    queue.receive(initial['analysis_id'], first)
    assert flow.apply_decision(initial['analysis_id'])['status']=='applied'
    flow.apply_decision(initial['analysis_id'])
    assert len(service.store.jobs())==1
    worker = Worker(service.settings)
    finish(worker,service,1)
    baseline = service.store.state('fake-demo').baseline_run_id
    pending = queue.list('fake-demo')[-1]
    assert pending['status']=='waiting_external'
    assert len(queue.list('fake-demo'))==2
    second = decision('experiment', {'kind':'run','id':baseline}, proposal={'run_id':'proposal-2','parameters':{'noise':.08},'seconds':10},
        understanding={'findings':[{'text':'Baseline is valid simulated evidence.', 'references':[{'kind':'run','id':baseline}]}], 'comparison_run_ids':[baseline]})
    queue.receive(pending['analysis_id'], second)
    flow.pause('fake-demo')
    assert flow.apply_decision(pending['analysis_id'])['status']=='waiting_authorization'
    assert len(service.store.jobs())==1
    restarted = ExperimentService(Settings.load(service.settings.config_path))
    flow = ResearchController(restarted)
    flow.pause('fake-demo',False)
    flow.apply_decision(pending['analysis_id'])
    finish(Worker(restarted.settings),restarted,2)
    queue = AnalysisQueue(restarted)
    last = queue.list('fake-demo')[-1]
    second_run = restarted.store.state('fake-demo').candidate_run_ids[0]
    queue.receive(last['analysis_id'],decision('stop',{'kind':'run','id':second_run},understanding={
        'findings':[{'text':'The approved single-variable comparison is complete.', 'references':[{'kind':'run','id':baseline},{'kind':'run','id':second_run}]}]}))
    flow.apply_decision(last['analysis_id'])
    assert restarted.store.state('fake-demo').stage=='REPORT'
    assert (restarted.settings.workspace/'studies/fake-demo/trajectory.json').is_file()
    Worker(restarted.settings).tick()
    assert len(restarted.store.jobs())==2 and len(queue.list('fake-demo'))==3
    cards=Knowledge(restarted.store,restarted.settings).recall(conditions=conditions_for_study(restarted.store.spec('fake-demo'),restarted.settings),limit=10)
    assert any(c['references'] and c['source_event'] for c in cards)


def test_out_of_scope_decision_needs_new_authorization(service):
    flow=ResearchController(service)
    flow.authorize_goal('fake-demo')
    item=flow.advance('fake-demo')['analysis']
    queue=AnalysisQueue(service)
    queue.receive(item['analysis_id'],decision('experiment',{'kind':'memory','id':'prior'},proposal={'run_id':'bad','parameters':{'noise':2},'seconds':10}))
    assert flow.apply_decision(item['analysis_id'])['status']=='needs_input'
    state=service.store.state('fake-demo')
    assert not state.goal_authorized and state.clarifications
    assert not service.store.jobs()
    flow.answer('fake-demo',{state.clarifications[0].question_id:'Keep original scope; use noise 0.2.'})
    flow.authorize_goal('fake-demo')
    assert flow.advance('fake-demo')['analysis']['analysis_id'] != item['analysis_id']
    for index in range(13):
        pending = queue.request('fake-demo', f'review-{index}')
        assert pending['status'] == 'waiting_external'
    # Old paused analyses can continue without changing an obsolete demo limit.
    queue.update(pending['analysis_id'], status='budget_exhausted')
    queue.resume(pending['analysis_id'])
    assert queue.get(pending['analysis_id'])['status'] == 'waiting_external'


def test_analysis_model_path_and_interrupted_request_resume(service):
    from cira.agent.messages import Message, ModelReply, Usage
    from cira.agent.provider import FakeProvider
    from cira.host import OwnedHost
    flow=ResearchController(service)
    flow.authorize_goal('fake-demo')
    item=flow.advance('fake-demo')['analysis']
    queue=AnalysisQueue(service)
    queue.update(item['analysis_id'],status='interrupted',error='simulated process interruption')
    queue.resume(item['analysis_id'])
    reply=decision('stop',{'kind':'memory','id':'prior'},rationale='No numerical evidence yet; stop this simulated model-path check.')
    host=OwnedHost(service.settings,provider=FakeProvider(replies=[ModelReply(Message('assistant',json.dumps(reply)),Usage(100,100))]))
    result=queue.run(item['analysis_id'],host=host)
    assert result['status']=='applied' and result['source']=='simulated-model'
    assert service.store.state('fake-demo').stage=='REPORT'
    assert not service.store.jobs()


def test_recorded_stop_finishes_after_process_failure(service, monkeypatch):
    from cira.knowledge import cards
    flow = ResearchController(service)
    flow.authorize_goal('fake-demo')
    item = flow.advance('fake-demo')['analysis']
    queue = AnalysisQueue(service)
    queue.update(item['analysis_id'], status='model_error')
    assert queue.resume(item['analysis_id'])['analysis_id'] == item['analysis_id']
    queue.receive(item['analysis_id'], decision('stop', {'kind':'memory','id':'prior'}))
    original = cards.retain_decision
    def interrupted(*args, **kwargs):
        raise RuntimeError('simulated control process failure after decision commit')
    monkeypatch.setattr(cards, 'retain_decision', interrupted)
    with pytest.raises(RuntimeError, match='process failure'):
        flow.apply_decision(item['analysis_id'])
    assert service.store.state('fake-demo').stage == 'REPORT'
    assert queue.get(item['analysis_id'])['status'] == 'finalizing'
    monkeypatch.setattr(cards, 'retain_decision', original)
    AnalysisQueue(ExperimentService(Settings.load(service.settings.config_path))).dispatch()
    assert queue.get(item['analysis_id'])['status'] == 'applied'
    assert (service.settings.workspace/'studies/fake-demo/report.md').exists()
    assert len(service.store.state('fake-demo').decisions) == 1


def test_evidence_repair_preserves_the_decision_and_rewrites_only_references(service):
    from cira.agent.messages import Message,ModelReply
    from cira.agent.provider import FakeProvider
    from cira.host import OwnedHost
    from cira.agent.session import SessionStore
    sessions=SessionStore(service.settings.workspace)
    sessions.append_external('research-fake-demo','fake-demo','old-analysis-noise',{'note':'older analysis payload stays archived'})
    ResearchController(service).authorize_goal('fake-demo')
    analysis=ResearchController(service).advance('fake-demo')['analysis']
    original=decision('stop',{'kind':'source','id':'not-a-record'})
    provider=FakeProvider(replies=[ModelReply(Message('assistant',json.dumps(original))),
        ModelReply(Message('assistant',json.dumps({'evidence':[{'kind':'memory','id':'prior'}]})))])
    host=OwnedHost(service.settings,provider=provider)
    result=AnalysisQueue(service).run(analysis['analysis_id'],host=host)
    assert result['status']=='applied' and result['decision']['rationale']==original['rationale']
    assert result['decision']['evidence'][0]['id']=='prior'
    assert set(provider.output_schema['properties'])=={'evidence'}
    assert 'older analysis payload stays archived' not in json.dumps([m.as_dict() for m in provider.requests[0][0]])
    assert 'older analysis payload stays archived' in json.dumps(sessions.snapshot('research-fake-demo'))
