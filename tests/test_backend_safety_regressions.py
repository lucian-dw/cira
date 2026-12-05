"""Deterministic regressions for audited workflow authorization/race defects."""
import asyncio
import copy
import json
import time

import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

from cira.config import Settings, write_json
from cira.experiments.service import ExperimentService
from cira.projects import Projects
from cira.domain_flows.service import DomainFlows
from cira.domain_flows.models import WorkflowDraft
from cira.scientific_api import routes
from cira.scientific_store import StaleRevision


@pytest.fixture
def harness(tmp_path):
    write_json(tmp_path / 'config.json', {'workspace':'state', 'data_root':'data',
        'knowledge_root':'knowledge', 'execution':'local-trusted', 'model_context_tokens':131072,
        'project_roots':[str(tmp_path)]})
    settings = Settings.load(tmp_path / 'config.json')
    settings.knowledge_root.mkdir()
    service = ExperimentService(settings)
    projects = Projects(settings)
    project = projects.open(str(tmp_path), trusted=True)
    sid = projects.create_session(project['id'])['id']
    task = projects.start_task(sid, 'Safety fixture')
    flows = DomainFlows(service)
    flows.records.put('workflow', 'flow-fixture', {
        'status':'ready', 'paused':False, 'nodes':{}, 'study_ids':[], 'run_ids':[],
        'project_id':project['id'], 'session_id':sid, 'task_id':task,
        'plan':{'objective':'fixture','preparation_seconds':10}, 'started':time.time()})
    return settings, projects, sid, flows


@pytest.mark.parametrize('method', ['GET','HEAD'])
@pytest.mark.parametrize('action', ['cancel','pause','resume'])
def test_safe_methods_never_control_workflow(harness, method, action):
    settings, projects, sid, flows = harness
    before = flows.read('flow-fixture')
    with TestClient(Starlette(routes=routes(flows.service)), base_url='http://localhost') as client:
        assert client.request(method, '/api/workflows/flow-fixture/'+action,
            headers={'Origin':'https://untrusted.example'}).status_code == 405
        assert client.post('/api/workflows/flow-fixture/'+action, json={}).status_code == 403
        assert client.post('/api/workflows/flow-fixture/'+action, json={},
            headers={'x-research-client':'desktop', 'Origin':'https://untrusted.example'}).status_code == 403
        assert flows.read('flow-fixture') == before
        assert client.post('/api/workflows/flow-fixture/'+action, json={},
            headers={'x-research-client':'desktop', 'Origin':'http://localhost'}).status_code == 200


@pytest.mark.parametrize('action', ['cancel','pause'])
def test_stale_worker_cannot_overwrite_control(harness, action):
    _, _, _, flows = harness
    stale = flows.read('flow-fixture')
    controlled = flows.control('flow-fixture', action)
    with pytest.raises(StaleRevision):
        flows.node(stale, 'data', 'running', job_id='no-process')
    assert flows.read('flow-fixture') == controlled
    assert not flows.records.events('flow-fixture')[-1]['kind'].startswith('stage.')


def test_confirmation_validates_snapshot_then_atomically_rechecks(harness, monkeypatch):
    _, _, sid, flows = harness
    draft = flows.draft({'session_id':sid,'objective':'Approved one'})
    original = flows.validate
    def validation(*args, **kwargs):
        result = original(*args, **kwargs)
        result.update(valid=True, field_errors=[])  # No external backend needed.
        fields = {key:draft[key] for key in WorkflowDraft.model_fields}
        flows.draft({**fields,'objective':'Unapproved two'}, draft['id'], draft['revision'])
        return result
    monkeypatch.setattr(flows, 'validate', validation)
    with pytest.raises(StaleRevision):
        flows.confirm(draft['id'], draft['revision'])
    assert not [r for r in flows.records.list('workflow') if r.get('draft_id') == draft['id']]


def test_cancellation_waits_for_terminal_receipts_and_survives_restart(harness, monkeypatch):
    _, _, _, flows = harness
    row = flows.read('flow-fixture')
    flows.node(row, 'data', 'running', job_id='existing-job')
    flows.node(row, 'acquisition', 'running')
    receipt = {'status':'running','cancel_requested':True}
    monkeypatch.setattr('cira.domain_flows.service.HostJobs.cancel', lambda *_: receipt.copy())
    assert flows.control(row['id'], 'cancel')['status'] == 'cancelling'
    resumed = DomainFlows(flows.service)
    assert resumed.advance(row['id'])['status'] == 'cancelling'
    receipt.update(status='cancelled', cancel_requested=False)
    cancelled = resumed.advance(row['id'])
    assert cancelled['status'] == 'cancelled'
    assert cancelled['nodes']['acquisition']['state'] == 'cancelled'


def test_cancelled_workflow_cannot_dispatch_stale_command(harness, monkeypatch, tmp_path):
    _, _, _, flows = harness
    row = flows.read('flow-fixture')
    flows.control(row['id'], 'cancel')
    calls=[]
    monkeypatch.setattr('cira.domain_flows.service.HostJobs.run', lambda *a, **k:calls.append(k))
    with pytest.raises(StaleRevision):
        flows._command(row, 'data', ['do-not-execute'], output=tmp_path)
    assert calls == []


def test_model_scientific_tools_obey_current_visibility(harness):
    from cira.agent.workspace_tools import workspace_registry
    _, _, sid, flows = harness
    flows.records.put('dataset', 'secret', {'visibility':'local_sensitive','source_path':'secret/path'})
    flows.settings.model_external_classes = ['synthetic_public']
    registry = workspace_registry(flows.service, sid).snapshot()
    assert registry['list_datasets'].handler() == []
    row = flows.read('flow-fixture')
    row['visibility'] = 'local_sensitive'
    flows.save(row)
    with pytest.raises(PermissionError):
        registry['read_workflow'].handler(workflow_id=row['id'])


def test_explicit_empty_evidence_audience_stays_empty(harness):
    from cira.evidence import EvidenceResolver
    *_, flows = harness
    assert EvidenceResolver(flows.service, allowed_classes=[]).allowed_classes == set()


def test_mutation_spills_large_result_once(harness):
    from cira.agent.engine import AgentEngine
    from cira.agent.messages import Message, ModelReply, ToolCall
    from cira.agent.registry import ToolRegistry, ToolSpec, Empty
    from cira.agent.provider import FakeProvider
    settings, projects, sid, flows = harness
    projects.set_permission(sid, 'full_access', confirmed=True)
    provider = FakeProvider(replies=[ModelReply(Message('assistant', tool_calls=[ToolCall('big','fixture',{})])),
                                    ModelReply(Message('assistant','done'))])
    registry = ToolRegistry([ToolSpec('fixture','Test',Empty.model_json_schema(),
        lambda:{'payload':'x'*10000},False,input_model=Empty)])
    result = asyncio.run(AgentEngine(settings,projects.sessions,registry,provider).run(
        flows.service,None,'Fixture',session_id=sid))
    assert result.finish_reason == 'completed'
    assert len(list((settings.workspace/'agent-artifacts').glob('*'))) == 1


def test_monitor_survives_collect_fault_and_archived_head_of_line(harness, monkeypatch):
    from cira.session_runtime import SessionRuntime
    _, projects, sid, flows = harness
    project_id = projects.session(sid)['project_id']
    archived = projects.create_session(project_id)['id']
    projects.update_session(archived, {'archived':True})
    task = projects.session(sid)['active_task_id']
    with projects.sessions.connect() as db:
        for i in range(21):
            db.execute('INSERT INTO session_inbox VALUES(?,?,?,?,?,?,0)',
                (f'entry-{i}', archived if i<20 else sid,task,'workflow.completed',
                 json.dumps({'workflow_id':'flow-fixture'}),float(i)))
    runtime = SessionRuntime(flows.service)
    delivered=[]
    monkeypatch.setattr('cira.command_jobs.collect', lambda *_: (_ for _ in ()).throw(OSError('fixture disk error')))
    monkeypatch.setattr(runtime,'submit',lambda *a,**kw:delivered.append(kw))
    asyncio.run(runtime._monitor_cycle())
    assert len(delivered)==1 and delivered[0]['inbox_id']=='entry-20'
    assert runtime.monitor_health['last_collect_error']=='OSError'


def test_missing_profile_is_visible_error_not_silent_task_crash(harness, monkeypatch):
    from cira.session_runtime import SessionRuntime
    _, projects, sid, flows = harness
    runtime=SessionRuntime(flows.service)
    def broken(*_): raise ValueError('Profile no longer exists')
    monkeypatch.setattr('cira.session_runtime.session_settings',broken)
    task=projects.session(sid)['active_task_id']
    asyncio.run(runtime._run(sid,'test',task,False,'user'))
    assert projects.task(task)['status']=='error'


def test_native_validation_does_not_hold_reservation_transaction(harness, monkeypatch):
    from pathlib import Path
    from cira.models import StudySpec, RunProposal
    _, _, _, flows=harness
    service=flows.service
    spec=StudySpec.model_validate_json((Path(__file__).parents[1]/'examples/fake-study.json').read_text())
    service.store.create_study(spec)
    original=service.resolve
    def resolve(*args, **kwargs):
        run=original(*args, **kwargs)
        run.backend='ct'
        return run
    monkeypatch.setattr(service,'resolve',resolve)
    checked=[]
    def preflight(*_):
        with service.store.connect() as db:
            db.execute('PRAGMA busy_timeout=0')
            db.execute('BEGIN IMMEDIATE')
            checked.append(True)
        raise ValueError('fixture stops after unlocked preflight')
    monkeypatch.setattr('cira.experiments.native.preflight',preflight)
    with pytest.raises(ValueError,match='fixture stops'):
        service.submit(spec.study_id,RunProposal(run_id='check',seconds=1))
    assert checked == [True] and not service.store.jobs()


def test_prepared_submission_rechecks_study_authority(harness):
    from pathlib import Path
    from cira.models import StudySpec, RunProposal
    *_,flows=harness
    service=flows.service
    spec=StudySpec.model_validate_json((Path(__file__).parents[1]/'examples/fake-study.json').read_text())
    service.store.create_study(spec)
    proposal=RunProposal(run_id='must-not-start',seconds=1)
    prepared=service._prepare_batch(spec.study_id,[proposal])
    policy=service.store.spec(spec.study_id).policy
    policy.enabled=False
    service.store.set_policy(spec.study_id,policy)
    with pytest.raises(ValueError,match='changed'):
        service.submit(spec.study_id,proposal,_prepared=prepared)
    assert not service.store.jobs()


def test_content_identity_detects_timestamp_preserving_edit_and_ignores_touch(tmp_path):
    import os
    from types import SimpleNamespace
    from cira.agent.workspace_io import operate
    from cira.agent.prompt_registry import project_instructions
    file=tmp_path/'AGENTS.md'
    file.write_text('Rule one',encoding='utf-8')
    project=SimpleNamespace(trusted=True,executor_id='local',root_uri=str(tmp_path))
    stable=project_instructions(project)
    stat=file.stat()
    os.utime(file,ns=(stat.st_atime_ns,stat.st_mtime_ns+1000000000))
    assert project_instructions(project)==stable
    before=operate(tmp_path,'versions',{'paths':['AGENTS.md']})
    stat=file.stat()
    file.write_text('Rule two',encoding='utf-8')
    os.utime(file,ns=(stat.st_atime_ns,stat.st_mtime_ns))
    assert operate(tmp_path,'versions',{'paths':['AGENTS.md']}) != before
    assert project_instructions(project) != stable


def test_openai_cache_write_bucket_never_guesses_lifetime_or_undercharges():
    from cira.agent.usage import usage_from,cost
    raw={'input_tokens':15000,'output_tokens':100,
         'input_tokens_details':{'cached_tokens':12000,'cache_write_tokens':3000}}
    rates={'input_per_million':'1','output_per_million':'1','cache_read_per_million':'.1',
           'cache_write_30m_per_million':'1.25'}
    unknown=usage_from(raw,'openai-responses')
    assert unknown.input_uncached==0 and unknown.cache_write_by_lifetime=={'default':3000}
    assert cost(unknown,rates) is None
    known=usage_from(raw,'openai-responses',cache_lifetime='30m')
    assert cost(known,rates)=='0.00505'
    partial=usage_from({'input_tokens':15000,'output_tokens':100,
        'input_tokens_details':{'cache_write_tokens':3000}},'openai-responses',cache_lifetime='30m')
    assert cost(partial,rates) is None  # Missing read/uncached usage is not zero.


def test_anthropic_cache_boundary_includes_latest_tool_result(harness):
    import httpx
    from cira.agent.messages import Message,ToolCall
    from cira.agent.provider import create_provider
    settings,*_=harness
    settings=settings.model_copy(update={'api_enabled':True,'provider':'anthropic',
        'api_format':'anthropic-messages','model':'fixture','prompt_cache_ttl':'5m'})
    messages=[Message('system','Stable rules'),Message('user','Read'),
              Message('assistant',tool_calls=[ToolCall('read','fixture',{})]),
              Message('tool','Large result '*1000,tool_call_id='read')]
    captured=[]
    def handler(request):
        captured.append(json.loads(request.content))
        return httpx.Response(500,json={'error':'intentional offline fixture'})
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            provider=create_provider(settings,client,api_key='fixture-not-a-key')
            return [event async for event in provider.stream(messages,[],max_tokens=64)]
    asyncio.run(run())
    last=captured[0]['messages'][-1]['content'][-1]
    assert last['type']=='tool_result' and last['cache_control']['ttl']=='5m'


def test_dataset_registration_is_project_scoped_and_local_by_default(harness,tmp_path):
    from cira.data_assets import DataAssets
    from cira.agent.workspace_tools import workspace_registry
    settings,projects,sid,flows=harness
    settings.model_external_classes=['synthetic_public']
    settings.data_root.mkdir(exist_ok=True)
    source=settings.data_root/'private.npy'
    source.write_bytes(b'fixture')
    project_id=projects.session(sid)['project_id']
    asset=DataAssets(settings).register(source_path=str(source),project_id=project_id)
    assert asset['visibility']=='local_sensitive' and asset['project_id']==project_id
    assert workspace_registry(flows.service,sid).snapshot()['list_datasets'].handler()==[]
    asset=DataAssets(settings).register(source_path=str(source),project_id=project_id,visibility='synthetic_public')
    listed=workspace_registry(flows.service,sid).snapshot()['list_datasets'].handler()
    assert [item['id'] for item in listed]==[asset['id']]
    (tmp_path/'other').mkdir()
    other=projects.open(str(tmp_path/'other'),trusted=True)
    # Parent/root existence verified by Projects; scoped data never crosses projects.
    other_sid=projects.create_session(other['id'])['id']
    assert workspace_registry(flows.service,other_sid).snapshot()['list_datasets'].handler()==[]


def test_restricted_workflow_inbox_never_becomes_model_context(harness,monkeypatch):
    from cira.session_runtime import SessionRuntime
    from cira.agent.task_context import facts
    settings,projects,sid,flows=harness
    row=flows.read('flow-fixture')
    row['visibility']='local_sensitive'
    flows.save(row)
    settings.model_external_classes=['synthetic_public']
    with projects.sessions.connect() as db:
        db.execute('INSERT INTO session_inbox VALUES(?,?,?,?,?,?,0)',
            ('private-result',sid,row['task_id'],'workflow.completed',
             json.dumps({'workflow_id':row['id'],'results':[{'secret':'metric'}]}),time.time()))
    runtime=SessionRuntime(flows.service)
    delivered=[]
    monkeypatch.setattr('cira.command_jobs.collect',lambda *_:None)
    monkeypatch.setattr(runtime,'submit',lambda *a,**kw:delivered.append(kw))
    asyncio.run(runtime._monitor_cycle())
    assert not delivered
    context=facts(settings,sid)
    assert context['inbox']==[] and context['scientific_workflows']==[]


def test_derived_memory_keeps_source_visibility_on_retain_and_revision(harness):
    from cira.knowledge.cards import Knowledge
    from cira.models import ExperienceCard
    settings,_,_,flows=harness
    settings.cases['private-case']={'data_class':'local_sensitive'}
    knowledge=Knowledge(flows.service.store,settings)
    card=knowledge.retain(ExperienceCard(card_id='source-class',topic='fixture',
        conditions={'case_id':'private-case'},action='inspect',observation='private',
        interpretation='limited',hypothesis='fixture',evidence=['run:unavailable']))
    assert card['data_class']=='local_sensitive'
    with pytest.raises(PermissionError,match='visibility'):
        knowledge.revise(card['card_id'],{'conditions':{},'data_class':'synthetic_public'},'try remove sources')
    assert knowledge.read(card['card_id'])['version']==1


def test_legacy_report_spill_obeys_current_source_audience(harness):
    from cira.agent.context import Artifacts
    from cira.agent.workspace_tools import workspace_registry
    settings,projects,sid,flows=harness
    spill=Artifacts(projects.sessions,sid,None).spill({'private':'x'*10000})
    row=flows.read('flow-fixture')
    row.update(visibility='local_sensitive',report_ref={'kind':'artifact','id':spill['artifact_id']})
    flows.save(row)
    settings.model_external_classes=['synthetic_public']
    with pytest.raises(PermissionError,match='audience'):
        workspace_registry(flows.service,sid).snapshot()['read_context_artifact'].handler(artifact_id=spill['artifact_id'])


def test_slow_stream_subscriber_is_bounded_and_requests_resnapshot(harness):
    from cira.session_runtime import SessionRuntime
    *_,sid,flows=harness
    runtime=SessionRuntime(flows.service)
    queue=runtime.subscribe(sid)
    for n in range(10000):
        runtime.publish({'type':'text_delta','session_id':sid,'turn_id':'turn',
            'block_id':'block','delta':'x','created':0,'ephemeral':True})
    assert 0<queue.qsize()<=queue.maxsize==2048
    pending=[queue.get_nowait() for _ in range(queue.qsize())]
    assert any(event['type']=='stream_resync' for event in pending)
    assert len(runtime.live_snapshot(sid)['partial_text'])==10000


def test_debug_wire_failure_is_nonfatal(harness,monkeypatch):
    from cira.agent.wire import record_wire
    _,projects,sid,_=harness
    monkeypatch.setattr('cira.agent.wire._record_wire',lambda *a,**kw:(_ for _ in ()).throw(OSError('fixture')))
    assert record_wire(projects.sessions,sid,'req',{'secret':'not logged'}, {})=={
        'status':'unavailable','error_type':'OSError'}


def test_ct_registration_normalizes_catalog_and_rejects_invalid_paths(harness,tmp_path):
    from cira.data_assets import DataAssets
    settings,projects,sid,_=harness
    root=tmp_path/'ct-data'
    root.mkdir()
    assets=DataAssets(settings)
    with pytest.raises(ValueError,match='catalog.json'):
        assets.register(source_path=str(root),kind='ct_case',library_id='ct')
    (root/'case-a').mkdir()
    (root/'catalog.json').write_text(json.dumps({'cases':[{'case_id':'a','path':'case-a'}]}))
    row=assets.register(source_path=str(root),kind='ct_case',library_id='ct')
    assert row['source_path']==str(root/'catalog.json')
    (root/'catalog.json').write_text(json.dumps({'cases':[{'case_id':'bad','path':'../'}]}))
    with pytest.raises(ValueError,match='escapes'):
        assets.register(source_path=str(root),kind='ct_case',library_id='ct')


def test_immutable_export_is_accepted_by_native_mount_contract(harness,tmp_path):
    from cira.library_installer import export_source
    from cira.experiments.native import validate_source_export
    settings,*_=harness
    source=tmp_path/'checkout'
    (source/'src').mkdir(parents=True)
    (source/'src'/'solver.py').write_text('pass')
    (source/'pyproject.toml').write_text('[project]\nname="fixture"')
    (source/'README.md').write_text('BenchLab fixture')
    (source/'scripts').mkdir()
    (source/'scripts'/'simulate.py').write_text('pass')
    export,revision,manifest=export_source(source,tmp_path/'exports','usct')
    assert (export/'README.md').is_file()
    configured=settings.model_copy(update={'backend_roots':{'usct':export},'source_layout':'export'})
    assert validate_source_export(configured,'usct')=='sha256-'+manifest['sha256']
    (export/'src'/'solver.py').write_text('changed')
    with pytest.raises(ValueError,match='integrity'):
        validate_source_export(configured,'usct')
