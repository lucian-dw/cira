"""Usage accounting, evidence reading and numerical profiles."""
import asyncio
from decimal import Decimal
import json
from pathlib import Path
import pytest
from cira.agent.messages import Usage
from cira.agent.usage import usage_from, cost
from cira.config import Settings
from cira.experiments.service import ExperimentService
from cira.models import StudySpec


def test_usage_buckets_do_not_double_charge_cache_or_reasoning():
    rates={'input_per_million':'1','output_per_million':'4','cache_read_per_million':'.1','cache_write_5m_per_million':'1.25','cache_write_1h_per_million':'2'}
    usage=usage_from({'input_tokens':100,'cache_read_input_tokens':200,'cache_creation_input_tokens':30,'cache_creation':{'ephemeral_5m_input_tokens':20,'ephemeral_1h_input_tokens':10},'output_tokens':50},'anthropic-messages')
    assert usage.input_tokens==330 and usage.total==380
    assert Decimal(cost(usage,rates))==Decimal('0.000365')
    for protocol,raw in [('openai-responses',{'input_tokens':300,'input_tokens_details':{'cached_tokens':200},'output_tokens':50,'output_tokens_details':{'reasoning_tokens':20}}),('chat-completions',{'prompt_tokens':300,'prompt_cache_hit_tokens':200,'completion_tokens':50})]:
        value=usage_from(raw,protocol)
        assert Decimal(cost(value,rates))==Decimal('0.00032')
    assert cost(Usage(),rates) is None


@pytest.fixture
def service(tmp_path):
    root=Path(__file__).resolve().parents[1]
    config=tmp_path/'config.json'; config.write_text(json.dumps({'workspace':str(tmp_path/'state'),'data_root':str(tmp_path),'knowledge_root':str(root/'knowledge')}))
    service=ExperimentService(Settings.load(config))
    service.store.create_study(StudySpec.model_validate_json((root/'examples/fake-study.json').read_text()))
    return service


def test_ledger_keeps_price_version_without_spending_caps(service):
    from cira.agent.session import SessionStore
    from cira.agent.usage import report
    s=service.settings;s.model_prices={'input_per_million':'1','output_per_million':'4'};s.price_version='fixture-v1'
    sessions=SessionStore(s.workspace);sessions.ensure('research-fake-demo','fake-demo');turn=sessions.start_turn('research-fake-demo','openai','fixture')
    rid=sessions.reserve_request('research-fake-demo',turn,100,s,role='analysis')
    s.price_version='fixture-v2';s.model_prices['input_per_million']='99'
    sessions.settle_request(rid,Usage(50,10),s.model_prices)
    view=report(sessions,'research-fake-demo')
    assert view['requests'][0]['price']['version']=='fixture-v1'
    assert view['estimated_cost']=='0.00009'
    second=sessions.reserve_request('research-fake-demo',turn,1000000,s)
    sessions.settle_request(second,Usage(100000,10000),s.model_prices)
    assert sessions.budget('research-fake-demo')['requests']==2


def test_recall_snapshot_refreshes_after_local_revision(service):
    from cira.knowledge.cards import Knowledge
    from cira.knowledge.providers import MemoryQuery, recall
    from cira.models import ExperienceCard
    knowledge=Knowledge(service.store,service.settings)
    refs=[{'kind':'source','id':'researcher-note'}]
    knowledge.retain(ExperienceCard(card_id='rc2-prior',topic='local correction',conditions={},action='check evidence',observation='initial observation '*200,interpretation='single observation',hypothesis='needs verification',evidence=['fixture:researcher-note'],references=refs))
    query=MemoryQuery(study_id='fake-demo',query='local correction',max_tokens=2400)
    first=asyncio.run(recall(service,query)); again=asyncio.run(recall(service,query))
    assert first['snapshot_id']==again['snapshot_id']
    assert first['cards'][0]['preview']
    assert first['source_versions'][0]['source_refs']==refs
    knowledge.revise('rc2-prior',{'observation':'corrected observation'},'researcher correction',1)
    fresh=asyncio.run(recall(service,query))
    assert first['snapshot_id']!=fresh['snapshot_id']
    assert next(c for c in fresh['cards'] if c['card_id']=='rc2-prior')['version']==2


def test_bounded_reads_materialize_and_unexecuted_runs_can_retry(service):
    from cira.agent.context import Artifacts
    from cira.agent.session import SessionStore
    from cira.models import RunProposal, RunResult, RunSpec
    from cira.repeats import assess
    sessions=SessionStore(service.settings.workspace);sessions.ensure('rc2-read','fake-demo')
    artifacts=Artifacts(sessions,'rc2-read','fake-demo')
    reference=artifacts.spill({'payload':'x'*8000})
    read=artifacts.read(reference['artifact_id'],limit=6000)
    assert artifacts.spill(read)==read and len(read['text'])==6000
    service.submit('fake-demo',RunProposal(run_id='not-started',seconds=1))
    service.store.finish_job('not-started',RunResult(run_id='not-started',status='failed',stop_reason='admission_revoked'))
    run=RunSpec.model_validate_json(service.store.job('not-started')['spec'])
    assessment=assess(service.store,'fake-demo',run)
    assert assessment['exact']==[] and assessment['unexecuted']==['not-started']


def test_physical_profile_uses_arrays_and_shared_visibility(service,tmp_path):
    from cira.diagnostics.panels import panels
    from cira.diagnostics.views import ViewSpec,view
    from cira.models import RunProposal,RunResult
    import numpy as np
    from cira.domain_flows.research import ResearchController
    from cira.host import FakeHost
    flow=ResearchController(service);flow.plan('fake-demo',FakeHost());flow.authorize_goal('fake-demo')
    service.submit('fake-demo',RunProposal(run_id='profile-run',parameters={'noise':.2},seconds=1))
    run=service.store.job('profile-run');spec=json.loads(run['spec']);output=Path(spec['output_dir'])/'diagnostics'
    artifacts=panels(np.tile(np.arange(5),(4,1)),spacing=(.002,.003),output=output)
    service.store.finish_job('profile-run',RunResult(run_id='profile-run',status='completed',simulated=True,evaluation_status='valid',artifacts=artifacts))
    result=view(service,'fake-demo',ViewSpec(run_id='profile-run',start=[.0015,.003],end=[.0135,.003],samples=9))
    np.testing.assert_allclose(result['values'],np.linspace(0,4,9),atol=1e-12)
    assert view(service,'fake-demo',ViewSpec(run_id='profile-run',field='error'))['reason']=='reference_unavailable'
    with service.store.connect() as db:
        spec['evaluation']['partition']='private_test';db.execute('UPDATE jobs SET spec=? WHERE run_id=?',(json.dumps(spec),'profile-run'))
    with pytest.raises((ValueError,PermissionError)):view(service,'fake-demo',ViewSpec(run_id='profile-run'))
