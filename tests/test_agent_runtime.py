"""Context, permission, transport and memory runtime boundaries."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from types import SimpleNamespace
import shlex
import sys
import httpx
import pytest

from cira.agent.context import ContextBuilder
from cira.agent.continuation import ContinuationContext
from cira.agent.engine import AgentEngine
from cira.agent.messages import Message, ModelReply, ToolCall, Usage
from cira.agent.provider import FakeProvider, create_provider
from cira.agent.session import SessionStore, encode
from cira.agent.token_meter import TokenMeter
from cira.agent.window_policy import WindowPolicy, for_settings
from cira.agent.wire import record_wire
from cira.agent.workspace_tools import workspace_registry
from cira.config import Settings
from cira.experiments.service import ExperimentService
from cira.knowledge.providers import MemoryQuery, recall
from cira.models import ExperienceCard, RunProposal, RunResult, StudySpec
from cira.projects import Projects


@pytest.fixture
def setup(tmp_path):
    settings = Settings(workspace=tmp_path/'state', data_root=tmp_path,
        knowledge_root=tmp_path/'knowledge', model_context_tokens=131072, model_output_tokens=1024)
    service, projects = ExperimentService(settings), Projects(settings)
    root = tmp_path/'project'
    root.mkdir()
    project = projects.open(str(root), trusted=True)
    session = projects.create_session(project['id'])
    projects.start_task(session['id'], 'Check the operator using project evidence')
    return service, projects, project, session['id'], root


def test_permission_switch_preserves_prefix(setup):
    service, projects, project, sid, root = setup
    (root/'AGENTS.md').write_text('Use float64 for the supplied operator.')
    store = projects.sessions
    store.append(sid, None, 'request', Message('user','Inspect the current operator'))
    provider = SimpleNamespace(provider='google', model='fixture', api_format='gemini-interactions',
        scope={'model':'fixture','url':'https://example.invalid/interactions'})
    builder = ContextBuilder(store, service.settings)
    fresh = builder.build(sid, service, None, [])
    context = ContinuationContext(store, service.settings, provider)
    first = context.prepare(sid, fresh, [], 1024)
    reply = Message('assistant','Ready',provider_data={'format':'gemini-interactions','items':[{'type':'thought','signature':'opaque'}]})
    store.append(sid,None,'reply',reply,continuation=context.checkpoint(first,reply))
    baseline = encode(builder.build(sid,service,None,[])[0].as_dict())
    expected = [*first, reply]
    for mode in ('auto_review','full_access','ask_me'):
        projects.set_permission(sid,mode,confirmed=True)
        projects.set_settings(sid,{'work_mode':'plan','mode':'act','working_window_tokens':65536})
        fresh = builder.build(sid,service,None,[])
        assert encode(fresh[0].as_dict()) == baseline
        resumed = ContinuationContext(store,service.settings,provider)
        assert resumed.prepare(sid,fresh,[],1024) == expected
        assert resumed.reset_reason is None
    assert 'work_mode' not in projects.session(sid)['settings']
    assert 'permission_mode' not in encode([m.as_dict() for m in fresh])
    projects.update(project['id'], {'trusted':False})
    before = builder.build(sid,service,None,[])[0].text
    projects.set_permission(sid,'full_access',confirmed=True)
    assert not projects.project(project['id']).trusted
    assert builder.build(sid,service,None,[])[0].text == before


def test_path_rules_cover_real_targets_with_deny_and_ask_precedence(setup):
    from cira.action_policy import ActionPolicy
    from cira.project_models import ActionEnvelope
    service, projects, project, sid, _ = setup
    projects.set_permission(sid, 'full_access', confirmed=True)
    action = ActionEnvelope(intent_id='intent', call_id='call', tool='run_command',
        args={'command':'python protected.py'}, project_id=project['id'], session_id=sid,
        cwd='.', executor_id='local', effect='command', risk='R2', targets=['.', 'protected.py'],
        data_class=project['data_class'], policy_revision=1)
    policy = ActionPolicy(service, sid)
    for decision in ('deny', 'ask'):
        service.settings.action_rules = [{'decision':decision, 'path':'protected.py'}]
        assert policy.deterministic(action)[0] == decision
    projects.set_permission(sid, 'ask_me')
    action.targets.append('other.py')
    service.settings.action_rules = [{'decision':'allow', 'path':'protected.py'}]
    assert policy.deterministic(action)[0] == 'ask'
    service.settings.action_rules.append({'decision':'allow', 'path':'other.py'})
    assert policy.deterministic(action)[0] == 'allow'


def test_remote_recall_failure_refreshes_invalidated_local_cards(setup):
    from cira.knowledge.cards import Knowledge
    service, _, project, sid, _ = setup
    knowledge = Knowledge(service.store, service.settings)
    knowledge.retain(ExperienceCard(card_id='old-operator-rule', topic='Operator gradient',
        conditions={'project_id':project['id']}, action='Check gradient', observation='An old observation',
        interpretation='Provisional', hypothesis='Needs rechecking', evidence=['Original user observation']))
    calls = []
    class Remote:
        def scoped(self, *args):
            return self
        async def recall(self, query):
            calls.append(query)
            await asyncio.sleep(0)
            knowledge.revise('old-operator-rule', {'status':'invalidated'}, 'User corrected the evidence')
            raise httpx.ReadTimeout('Remote query timed out')
    service.settings.memory_provider = 'hindsight'
    service._memory_provider = Remote()
    query = MemoryQuery(project_id=project['id'], session_id=sid, query='operator gradient')
    from cira.knowledge.providers import LocalProvider
    assert [c['card_id'] for c in LocalProvider(service).recall_now(query)['cards']] == ['old-operator-rule']
    async def run():
        result = await recall(service, query)
        cached = await recall(service, query)
        assert result['external_status'] == 'degraded' and result['cards'] == []
        assert cached == result and len(calls) == 1
        assert result['source_revision'] == service.store.memory_revision()
    asyncio.run(run())


def test_stream_payload_is_linear_and_partial_text_recovers(setup):
    from starlette.applications import Starlette
    from starlette.testclient import TestClient
    from cira.agent.messages import StreamEvent
    from cira.session_runtime import SessionRuntime
    from cira.sessions_api import routes
    service, projects, _, sid, _ = setup
    runtime = SessionRuntime(service)
    store = projects.sessions
    tid = store.start_turn(sid, 'simulated', 'linear-stream')
    engine = AgentEngine(service.settings, store, workspace_registry(service, sid), FakeProvider())
    piece = 'research result '
    async def run():
        emit = engine._emitter(sid, tid, tid+'-step-0', runtime.publish)
        queue = runtime.subscribe(sid)
        for _ in range(500):
            emit(StreamEvent('text_delta', delta=piece))
        emit.flush()
        assert SessionStore(store.workspace).snapshot(sid)['turns'][0]['partial_text'] == piece*500
        for _ in range(500):
            emit(StreamEvent('text_delta', delta=piece))
        # A reconnect sees both committed and not-yet-flushed text, exactly once.
        with TestClient(Starlette(routes=routes(service, runtime))) as client:
            restored = client.get('/api/sessions/'+sid).json()
        assert restored['turns'][0]['partial_text'] == piece*1000
        events = [queue.get_nowait() for _ in range(1000)]
        assert all('text' not in e for e in events)
        assert [e['seq'] for e in events] == list(range(1, 1001))
        emit(StreamEvent('response_complete', reply=ModelReply(Message('assistant', piece*1000))))
        with store.connect() as db:
            bodies = [r[0] for r in db.execute('SELECT event FROM agent_events WHERE turn_id=?', (tid,))]
        assert sum(len(b.encode()) for b in bodies) < 300_000
        assert SessionStore(store.workspace).snapshot(sid)['turns'][0]['partial_text'] == piece*1000
        # A new model step starts a new text block, even after tool arguments.
        emit = engine._emitter(sid, tid, tid+'-step-1', runtime.publish)
        emit(StreamEvent('tool_arguments_delta', index=0, delta='{}'))
        emit(StreamEvent('text_delta', delta='next step'))
        emit.flush()
        assert runtime.live_snapshot(sid)['partial_text'] == 'next step'
        assert store.snapshot(sid)['turns'][0]['partial_text'] == 'next step'
        runtime.unsubscribe(sid, queue)
    asyncio.run(run())


def test_wire_isolation_between_main_and_title(setup):
    service, projects, _, sid, _ = setup
    store = projects.sessions
    tid = store.start_turn(sid,'openai','fixture')
    def request(role, payload):
        rid = store.reserve_request(sid,tid,100,service.settings,role=role)
        record_wire(store,sid,rid,payload,{'url':'https://example.invalid'},role=role)
        return rid
    request('main',{'input':[{'content':'base'}]})
    request('title',{'input':[{'content':'short title'}]})
    main = request('main',{'input':[{'content':'base'},{'content':'next'}]})
    with store.connect() as db:
        wire = json.loads(db.execute('SELECT body FROM agent_request_details WHERE request_id=?',(main,)).fetchone()[0])['wire']
    assert wire['segments'][0]['common_items'] == 1
    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(lambda role: request(role,{'input':[]}), ('review','title','main')))
    folder = store.workspace/'provider-state'
    assert len(list(folder.glob('*.json'))) == 3 and not list(folder.glob('*.tmp'))
    assert all(json.loads(p.read_text())['payload'] == {'input':[]} for p in folder.glob('*.json'))


def test_token_meter_role_isolation(setup):
    _, projects, _, _, _ = setup
    store = projects.sessions
    main = TokenMeter(sessions=store,provider='openai',model='fixture',role='main')
    messages = [Message('user','A relevant long research observation. '*100)]
    measured = main.measure(messages,[])
    for index in range(2):
        store.record_context('main-'+str(index),'s',measured,main.calibration(measured,Usage(measured['total']//4,10)))
    for index in range(20):
        auxiliary = TokenMeter(provider='openai',model='fixture',role='title')
        value = auxiliary.measure([Message('user','title')],[])
        store.record_context('title-'+str(index),'s',value,auxiliary.calibration(value,Usage(value['total'],1)))
    restored = TokenMeter(sessions=SessionStore(store.workspace),provider='openai',model='fixture',role='main').measure(messages,[])
    assert .25 < restored['calibration_factor'] < .30
    assert restored['total'] < measured['total']/2


def test_unified_window_policy_no_dead_zone(setup,monkeypatch):
    service, projects, _, sid, _ = setup
    settings = service.settings.model_copy(update={'model_output_tokens':8192,'context_tool_reserve':4096})
    fresh = [Message('system','rules'),Message('user','continue')]
    provider = SimpleNamespace(provider='openai',model='fixture',api_format='openai-responses',scope={})
    context = ContinuationContext(projects.sessions,settings,provider)
    initial = context.prepare(sid,fresh,[],8192)
    reply = Message('assistant','ready')
    projects.sessions.append(sid,None,'previous',reply,continuation=context.checkpoint(initial,reply))
    builder = ContextBuilder(projects.sessions,settings)
    builder.window = for_settings(settings)
    for current in (104858,106000,107315):
        decision = WindowPolicy.evaluate(current,131072,8192,4096)
        assert decision['input_limit'] == 118784 and decision['target_input_tokens'] == 59392
        assert builder._should_compact([],current) == decision['should_compact'] is True
        monkeypatch.setattr(TokenMeter,'measure',lambda *a,**k: {'total':current})
        resumed = ContinuationContext(projects.sessions,settings,provider)
        resumed.prepare(sid,fresh,[],8192)
        assert resumed.reset_reason == 'context_window_or_history_change'


def test_two_stage_compaction_and_single_pass_summary(setup,monkeypatch):
    service, projects, _, sid, _ = setup
    settings = service.settings
    settings.model_context_tokens = 24000
    settings.model_output_tokens, settings.context_tool_reserve = 512,512
    store = projects.sessions
    tid = store.start_turn(sid,'simulated','fixture')
    for index in range(2):
        call = ToolCall('read-'+str(index),'read_file',{})
        store.append(sid,tid,'old-'+str(index),Message('assistant',tool_calls=[call]))
        store.append(sid,tid,'old-'+str(index),Message('tool',encode({'ok':True,'value':{'output':'x'*14000}}),tool_call_id=call.id))
    store.append(sid,tid,'latest',Message('user','Continue from the evidence'))
    builder = ContextBuilder(store,settings)
    built = builder.build(sid,service,None,[])
    assert sum('archived_tool_output' in m.text for m in built) == 2
    assert sum(len(m.tool_calls) for m in built) == 2
    with store.connect() as db:
        assert 'x'*14000 in db.execute("SELECT message FROM agent_messages WHERE json_extract(message,'$.role')='tool' LIMIT 1").fetchone()[0]
        assert db.execute('SELECT COUNT(*) FROM agent_requests').fetchone()[0] == 0
    assert ContextBuilder(SessionStore(store.workspace),settings).build(sid,service,None,[]) == built

    calls = []
    class Summary:
        provider,model = 'fixture-api','fixture-summary'
        async def complete(self,messages,tools,*,max_tokens,on_text=None):
            data = json.loads(messages[-1].text)
            calls.append(data)
            checkpoint = data['checkpoint']
            checkpoint['active_plan'] = ['Compare the operator evidence, then summarize']
            checkpoint['important_refs'] = [data['source_records'][0]['reference']]
            checkpoint['research_understanding']['findings'] = [{'text':'The retained observation is provisional.',
                'references':[data['source_records'][0]['reference']]}]
            return ModelReply(Message('assistant',encode(checkpoint)),Usage(100,50))
    monkeypatch.setattr('cira.agent.roles.create_provider',lambda settings: Summary())
    settings.api_enabled,settings.summary_context_tokens = True,131072
    for index in range(4):
        store.append(sid,tid,'prose-'+str(index),Message('assistant','Observation: '+'a'*8000))
    store.append(sid,tid,'newest',Message('user','Preserve observations and uncertainties'))
    asyncio.run(builder.abuild(sid,service,None,[],provider=Summary(),turn_id=tid,output_reserve=512))
    assert len(calls) == 1
    assert any(len(r['text'])>1000 for r in calls[0]['source_records'])
    current,_ = store.view(sid)
    assert json.loads(current['summary'])['kind'] == 'validated_semantic_summary'
    saved = json.loads(current['summary'])['task_checkpoint']
    assert {'kind': 'project', 'id': projects.session(sid)['project_id']} in saved['important_refs']
    assert calls[0]['source_records'][0]['reference'] in saved['important_refs']
    # If the next summary service is unavailable, the last semantic plan survives.
    class Unavailable(Summary):
        async def complete(self, *args, **kwargs):
            raise ValueError('Summary service unavailable')
    monkeypatch.setattr('cira.agent.roles.create_provider', lambda _: Unavailable())
    for index in range(4):
        store.append(sid, tid, 'later-'+str(index), Message('assistant', 'Further observation: '+'b'*8000))
    asyncio.run(builder.abuild(sid, service, None, [], provider=Summary(), turn_id=tid, output_reserve=512))
    current, _ = store.view(sid)
    fallback = json.loads(current['summary'])['task_checkpoint']
    assert fallback['active_plan'] == saved['active_plan']
    assert fallback['important_refs'] == saved['important_refs']


def test_snapshot_revision_invalidation_and_short_wait(setup):
    service,projects,_,sid,root = setup
    spec = StudySpec.model_validate_json((Path(__file__).parents[1]/'examples/fake-study.json').read_text())
    service.store.create_study(spec)
    run = service.resolve(spec,RunProposal(run_id='same-length',seconds=1))
    original = RunResult(run_id=run.run_id,status='completed',metrics={'image.rmse':1}).model_dump_json()
    changed = original.replace('"image.rmse":1','"image.rmse":2')
    assert len(original) == len(changed) and original != changed
    with service.store.connect() as db:
        db.execute('INSERT INTO jobs(job_id,run_id,study_id,spec,status,created,result) VALUES(?,?,?,?,?,?,?)',
            ('job-same-length',run.run_id,spec.study_id,run.model_dump_json(),'completed',0,original))
    query = MemoryQuery(study_id=spec.study_id,query='current evidence')
    first = asyncio.run(recall(service,query))
    with service.store.connect() as db:
        db.execute('UPDATE jobs SET result=? WHERE run_id=?',(changed,run.run_id))
    fresh = asyncio.run(recall(service,query))
    assert first['snapshot_id'] != fresh['snapshot_id'] and fresh['source_revision'] > first['source_revision']

    projects.set_permission(sid,'full_access',confirmed=True)
    command = shlex.join([sys.executable,'-c','import time; time.sleep(3); print("short probe complete")'])
    provider = FakeProvider(replies=[
        ModelReply(Message('assistant',tool_calls=[ToolCall('probe','run_command',{'job_id':'short-probe','command':command})]),Usage(1,1),'tool_calls'),
        ModelReply(Message('assistant','Probe complete'),Usage(1,1)),
    ])
    engine = AgentEngine(service.settings,projects.sessions,workspace_registry(service,sid),provider)
    result = asyncio.run(engine.run(service,None,'Run the probe',session_id=sid))
    assert result.finish_reason == 'completed' and result.steps == 2
    with projects.sessions.connect() as db:
        assert db.execute('SELECT COUNT(*) FROM session_inbox WHERE session_id=?',(sid,)).fetchone()[0] == 0
    row = json.loads((service.settings.workspace/'command-jobs'/sid/'short-probe.json').read_text())
    assert row['delivered'] and row['status'] == 'completed'
    assert 'short probe complete' in row['result']['output']
    from cira.command_jobs import ProjectCommands, collect
    jobs = ProjectCommands(service.settings,sid)
    jobs._update('short-probe',delivered=False,next_check=0)
    assert jobs.read_status('short-probe')['status'] == 'completed'
    collect(service)
    with projects.sessions.connect() as db:
        assert db.execute('SELECT COUNT(*) FROM session_inbox WHERE session_id=? AND consumed=0',(sid,)).fetchone()[0] == 0


def test_transport_pool_reuse_and_provider_cache_boundaries(setup,monkeypatch):
    from cira.agent.client_pool import ClientPool
    from cira.agent import client_pool
    from test_provider_formats import HISTORY, TOOLS, EventStream, anthropic_events
    service,_,_,_,_ = setup
    settings = service.settings.model_copy(update={'provider':'openai','model':'fixture','api_format':'openai-responses',
        'base_url':'https://api.openai.com/v1','api_enabled':True,'api_profile_id':'connection-one'})
    monkeypatch.setenv(settings.api_key_env,'fixture-key')
    original_client, clients, requests = httpx.AsyncClient, [], []
    def handler(request):
        payload = json.loads(request.content)
        requests.append((request,payload))
        if request.url.path.endswith('/messages'):
            return httpx.Response(200,stream=EventStream(anthropic_events()))
        final = {'status':'completed','model':'fixture','output':[{'type':'message','role':'assistant',
            'content':[{'type':'output_text','text':'OK'}]}],'usage':{'input_tokens':16,'output_tokens':2}}
        body = 'data: '+json.dumps({'type':'response.output_text.delta','delta':'OK'})+'\n\n'
        body += 'data: '+json.dumps({'type':'response.completed','response':final})+'\n\n'
        return httpx.Response(200,text=body)
    def factory(**options):
        client = original_client(transport=httpx.MockTransport(handler),**options)
        clients.append(client)
        return client
    monkeypatch.setattr(client_pool.httpx,'AsyncClient',factory)
    async def run():
        for role in ('main','title','main'):
            provider = create_provider(settings,api_key='fixture-key')
            provider.session_id,provider.request_role = 'session-one',role
            assert (await provider.complete([Message('user','Reply OK')],[],max_tokens=32)).message.text == 'OK'
        assert len(clients) == 1
        assert [b['prompt_cache_key'] for _,b in requests] == ['inv_session-one_main','inv_session-one_title','inv_session-one_main']
        await ClientPool.current().retire('connection-one')
        assert clients[0].is_closed
        settings.provider,settings.api_format,settings.base_url = 'anthropic','anthropic-messages','https://api.anthropic.com/v1'
        await create_provider(settings,api_key='fixture-key').complete(HISTORY,TOOLS,max_tokens=256)
        body = requests[-1][1]
        assert body['tools'][-1]['cache_control']['type'] == 'ephemeral'
        assert body['system'][0]['text'] == 'Research rules'
        assert body['messages'][-1]['content'][-1]['cache_control']['type'] == 'ephemeral'
        settings.provider,settings.api_format,settings.base_url = 'deepseek-official','openai-responses','https://api.deepseek.com'
        provider = create_provider(settings,api_key='fixture-key')
        provider.session_id,provider.request_role = 'session-one','main'
        await provider.complete([Message('user','Reply OK')],[],max_tokens=32)
        assert 'prompt_cache_key' not in requests[-1][1]
        assert requests[-1][0].headers['X-Session-ID'] == 'session-one_main'
        await ClientPool.close()
        assert all(client.is_closed for client in clients)
    asyncio.run(run())



def test_project_recall_singleflight_and_evidence_reads(setup):
    from cira.knowledge.cards import Knowledge
    from cira.knowledge.playbooks import Playbooks
    service,projects,project,sid,_ = setup
    service.settings.knowledge_root.mkdir()
    (service.settings.knowledge_root/'method.md').write_text('Check the adjoint and finite-difference gradient before inversion.')
    Knowledge(service.store,service.settings).retain(ExperienceCard(
        card_id='project-method',topic='Operator gradient check',conditions={'project_id':project['id'],'modality':'usct'},
        action='Check the gradient',observation='Central difference agreed for the recorded operator',
        interpretation='Applicable only to the supplied operator',hypothesis='Verify before inversion',
        references=[{'kind':'source','id':'method.md'}],evidence=['source:method.md'],data_class='approved_external'))
    Playbooks(service).save({'id':'gradient-check','title':'Operator gradient check','scope':{'project_id':project['id']},
        'preconditions':{},'steps':[],'expected_observations':['The adjoint identity holds'],
        'stop_rules':['Stop if the gradient disagrees'],'cost_profile':{},'evidence_refs':[{'kind':'source','id':'method.md'}]})
    calls = []
    class Memory:
        def scoped(self,project_id,data_class):
            assert project_id == project['id'] and data_class == 'approved_external'
            return self
        async def recall(self,query):
            calls.append(query)
            await asyncio.sleep(.01)
            return {'facts':[]}
    service.settings.memory_provider = 'hindsight'
    service._memory_provider = Memory()
    query = MemoryQuery(project_id=project['id'],session_id=sid,query='operator gradient',max_tokens=4096)
    async def run():
        first,second = await asyncio.gather(recall(service,query),recall(service,query))
        assert first['snapshot_id'] == second['snapshot_id'] and len(calls) == 1
        assert first['cards'][0]['conditions']['modality'] == 'usct'
        assert first['playbooks'][0]['id'] == 'gradient-check'
        tools = workspace_registry(service,sid).snapshot()
        assert (await tools['read_memory'].execute({'card_id':'project-method','version':1}))['version'] == 1
        source = await tools['read_source'].execute({'source_id':'method.md','offset':0,'limit':80})
        assert source['content'].startswith('Check the adjoint')
        assert (await tools['read_playbook'].execute({'playbook_id':'gradient-check'}))['title'] == 'Operator gradient check'
    asyncio.run(run())

    from starlette.testclient import TestClient
    from cira.desktop import create_app
    with TestClient(create_app(service.settings),base_url='http://localhost') as client:
        result=client.get(f'/api/sessions/{sid}/evidence',params={'kind':'source','id':'method.md'}).json()
        assert result['status'] == 'resolved' and result['value']['content'].startswith('Check the adjoint')


def test_file_read_shortcut_preserves_ranges_and_observes_edits(setup):
    service,projects,_,sid,root = setup
    (root/'operator.py').write_text('x = 1\n')
    projects.set_permission(sid,'full_access',confirmed=True)
    calls = [ToolCall('read-'+str(n),'read_file',{'path':'operator.py'}) for n in range(3)]
    calls += [ToolCall('edit','edit_file',{'path':'operator.py','old_text':'x = 1','new_text':'x = 2'}),
              ToolCall('read-new','read_file',{'path':'operator.py'})]
    provider = FakeProvider(replies=[
        *[ModelReply(Message('assistant',tool_calls=[call]),Usage(1,1),'tool_calls') for call in calls],
        ModelReply(Message('assistant','Done'),Usage(1,1)),
    ])
    engine = AgentEngine(service.settings,projects.sessions,workspace_registry(service,sid),provider)
    result = asyncio.run(engine.run(service,None,'Read, edit, and re-read the operator',session_id=sid))
    assert result.finish_reason == 'completed'
    values = [json.loads(r['message']['text'])['value'] for r in projects.sessions.snapshot(sid)['messages'] if r['message']['role']=='tool']
    assert values[0]['text'] == 'x = 1\n'
    assert values[1]['unchanged'] and values[2]['unchanged']
    assert values[-1]['text'] == 'x = 2\n'


def test_current_presentation_rules_apply_to_existing_persona_snapshot(setup):
    service, projects, _, sid, _ = setup
    with projects.sessions.connect() as db:
        metadata = json.loads(db.execute("SELECT settings FROM sessions WHERE id=?", (sid,)).fetchone()[0])
        metadata["persona_prompt"] = "Historical persona: show reproducible configurations."
        db.execute("UPDATE sessions SET settings=? WHERE id=?", (json.dumps(metadata), sid))
    builder = ContextBuilder(projects.sessions, service.settings)
    messages = builder.build(sid, service, None, [])
    assert "Historical persona" in messages[0].text
    assert "本次回答的表达与呈现" in messages[0].text and "数值分析读取原始精度" in messages[0].text


def test_existing_persona_uses_current_display_name_without_rewriting_history(setup, monkeypatch):
    service, projects, _, sid, _ = setup
    from cira import branding

    legacy = "你是 Inverse，面向科学计算、反问题与成像研究的协作伙伴。\n已保存的角色规则。"
    with projects.sessions.connect() as db:
        metadata = json.loads(db.execute("SELECT settings FROM sessions WHERE id=?", (sid,)).fetchone()[0])
        metadata["persona_prompt"] = legacy
        db.execute("UPDATE sessions SET settings=? WHERE id=?", (json.dumps(metadata), sid))
    monkeypatch.setattr(branding, "DISPLAY_NAME", "Test Brand")
    messages = ContextBuilder(projects.sessions, service.settings).build(sid, service, None, [])
    assert messages[0].text.startswith("你是 Test Brand，")
    assert "已保存的角色规则。" in messages[0].text
    assert projects.session(sid)["settings"]["persona_prompt"] == legacy
