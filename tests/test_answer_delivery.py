"""User-visible completion is a delivery contract, not a provider stop token."""
import asyncio
import json

import pytest

from cira.agent.engine import AgentEngine
from cira.agent.messages import Message, ModelReply, ToolCall
from cira.agent.provider import FakeProvider
from cira.agent.registry import Empty, ToolRegistry, ToolSpec
from cira.config import Settings
from cira.experiments.service import ExperimentService
from cira.projects import Projects
from cira.session_runtime import SessionRuntime


@pytest.fixture
def runtime_setup(tmp_path):
    settings = Settings(workspace=tmp_path/'state', data_root=tmp_path,
                        knowledge_root=tmp_path/'knowledge', model_context_tokens=131072)
    service, projects = ExperimentService(settings), Projects(settings)
    project = projects.open(str(tmp_path), trusted=True)
    sid = projects.create_session(project['id'])['id']
    task_id = projects.start_task(sid, 'Inspect the saved result')
    return service, projects, sid, task_id


@pytest.mark.parametrize('blank', ['', ' \n\t'])
def test_empty_final_gets_one_text_only_delivery_request(runtime_setup, blank):
    service, projects, sid, _ = runtime_setup
    calls = []
    registry = ToolRegistry([ToolSpec('probe', 'Inspect result', Empty.model_json_schema(),
                                     lambda: calls.append('ran') or {'answer': 42}, input_model=Empty)])
    provider = FakeProvider(replies=[
        ModelReply(Message('assistant', tool_calls=[ToolCall('one', 'probe', {})]), finish_reason='tool_calls'),
        ModelReply(Message('assistant', blank)),
        ModelReply(Message('assistant', 'The saved result is 42.')),
    ])
    result = asyncio.run(AgentEngine(service.settings, projects.sessions, registry, provider).run(
        service, None, 'Inspect the result', session_id=sid))
    assert result.finish_reason == 'completed' and result.text == 'The saved result is 42.'
    assert calls == ['ran'] and len(provider.requests) == 3
    assert provider.requests[-1][1] == []
    assert any('Do not call tools' in message.text for message in provider.requests[-1][0])
    snapshot = projects.sessions.snapshot(sid)
    assert snapshot['turns'][0]['partial_text'] == result.text
    assert sum(event['type'] == 'answer.finalizing' for event in snapshot['events']) == 1


@pytest.mark.parametrize('reply', [
    ModelReply(Message('assistant', '  ')),
    ModelReply(Message('assistant', tool_calls=[ToolCall('retry', 'probe', {})]), finish_reason='tool_calls'),
    ValueError('provider unavailable'),
])
def test_delivery_failure_is_visible_and_never_executes_retry_tools(runtime_setup, reply):
    service, projects, sid, _ = runtime_setup
    calls = []
    registry = ToolRegistry([ToolSpec('probe', 'Probe', Empty.model_json_schema(),
                                     lambda: calls.append('ran'), input_model=Empty)])
    provider = FakeProvider(replies=[ModelReply(Message('assistant', '')), reply])
    result = asyncio.run(AgentEngine(service.settings, projects.sessions, registry, provider).run(
        service, None, 'Inspect the result', session_id=sid))
    assert result.finish_reason == 'model_error' and result.text.strip()
    assert len(provider.requests) == 2 and not calls
    assert not any(intent['status'] == 'dispatched' for intent in projects.sessions.snapshot(sid)['intents'])


@pytest.mark.parametrize('reason', ['waiting_approval', 'needs_input', 'waiting_for_configuration',
                                   'waiting_for_command', 'waiting_for_ssh', 'waiting_for_experiment', 'context_limit'])
def test_boundary_without_provider_prose_persists_a_local_notice(runtime_setup, monkeypatch, reason):
    service, projects, sid, _ = runtime_setup
    async def boundary(*args, **kwargs):
        return reason
    monkeypatch.setattr(AgentEngine, '_loop', boundary)
    result = asyncio.run(AgentEngine(service.settings, projects.sessions, ToolRegistry(), FakeProvider()).run(
        service, None, 'Inspect the result', session_id=sid))
    assert result.finish_reason == reason and result.text.strip()
    assert projects.sessions.snapshot(sid)['turns'][0]['partial_text'] == result.text


def test_private_workflow_notice_is_local_and_idempotent(runtime_setup):
    service, projects, sid, task_id = runtime_setup
    runtime = SessionRuntime(service)
    entry = {'session_id': sid, 'task_id': task_id, 'id': 'private-result',
             'body': json.dumps({'workflow_id': 'workflow-one', 'status': 'completed', 'results': {'secret': 123}})}
    runtime._note_analysis_blocked(entry, 'local_sensitive')
    runtime._note_analysis_blocked(entry, 'local_sensitive')
    events = [event for event in projects.sessions.snapshot(sid)['events']
              if event['type'] == 'workflow.analysis_blocked']
    assert len(events) == 1 and '计算已完成' in events[0]['text']
    assert 'secret' not in json.dumps(events) and not runtime.running
    assert 'local_sensitive' not in service.settings.model_external_classes


def test_partial_failure_notice_does_not_claim_success(runtime_setup):
    service, projects, sid, task_id = runtime_setup
    runtime = SessionRuntime(service)
    runtime._note_analysis_blocked({'session_id':sid, 'task_id':task_id, 'id':'partial',
        'body':json.dumps({'workflow_id':'partial-flow','status':'completed_with_failures'})}, 'local_sensitive')
    event = projects.sessions.snapshot(sid)['events'][-1]
    assert '部分步骤未成功' in event['text'] and '计算已完成' not in event['text']


def test_approval_resume_boundary_keeps_visible_status(runtime_setup, monkeypatch):
    service, projects, sid, _ = runtime_setup
    async def paused(*args, **kwargs):
        return 'waiting_approval'
    async def resumed(*args, **kwargs):
        return 'waiting_for_command'
    monkeypatch.setattr(AgentEngine, '_loop', paused)
    monkeypatch.setattr(AgentEngine, '_resume_tools', resumed)
    engine = AgentEngine(service.settings, projects.sessions, ToolRegistry(), FakeProvider())
    first = asyncio.run(engine.run(service, None, 'Run the approved command', session_id=sid))
    result = asyncio.run(engine.run(service, None, '', session_id=sid, resume=True))
    assert first.turn_id == result.turn_id and result.finish_reason == 'waiting_for_command'
    assert '命令正在执行' in result.text
    assert projects.sessions.snapshot(sid)['turns'][0]['partial_text'] == result.text


def test_private_completion_monitor_notifies_without_starting_model(runtime_setup, monkeypatch):
    import time
    from cira.scientific_store import Records
    service, projects, sid, task_id = runtime_setup
    Records(service.settings).put('workflow', 'private-flow', {'visibility':'local_sensitive', 'status':'completed'})
    with projects.sessions.connect() as db:
        db.execute('INSERT INTO session_inbox(id,session_id,task_id,kind,body,created) VALUES(?,?,?,?,?,?)',
                   ('private-inbox',sid,task_id,'workflow.completed',json.dumps({'workflow_id':'private-flow'}),time.time()))
    runtime = SessionRuntime(service)
    monkeypatch.setattr(runtime, 'submit', lambda *args, **kwargs: pytest.fail('Private results must not start a model'))
    asyncio.run(runtime._monitor_cycle())
    runtime._inbox_retry.clear()
    asyncio.run(runtime._monitor_cycle())
    events = [event for event in projects.sessions.snapshot(sid)['events'] if event['type']=='workflow.analysis_blocked']
    assert len(events) == 1
    with projects.sessions.connect() as db:
        assert db.execute('SELECT consumed FROM session_inbox WHERE id=?',('private-inbox',)).fetchone()[0] == 0
    from starlette.testclient import TestClient
    from cira.desktop import create_app
    with TestClient(create_app(service.settings), base_url='http://localhost') as client:
        snapshot = client.get(f'/api/sessions/{sid}').json()
        assert len(snapshot['delivery_notices']) == 1
        assert snapshot['delivery_notices'][0]['workflow_id'] == 'private-flow'
        with projects.sessions.connect() as db:
            db.execute('UPDATE session_inbox SET consumed=1 WHERE id=?',('private-inbox',))
        assert client.get(f'/api/sessions/{sid}').json()['delivery_notices'] == []


def test_cancelled_private_task_stays_quiet(runtime_setup):
    import time
    service, projects, sid, task_id = runtime_setup
    with projects.sessions.connect() as db:
        db.execute("UPDATE tasks SET status='cancelled' WHERE id=?",(task_id,))
        db.execute('INSERT INTO session_inbox(id,session_id,task_id,kind,body,created) VALUES(?,?,?,?,?,?)',
                   ('cancelled-inbox',sid,task_id,'workflow.completed',json.dumps({'workflow_id':'private-flow','results':{}}),time.time()))
    runtime = SessionRuntime(service)
    asyncio.run(runtime._monitor_cycle())
    assert not [event for event in projects.sessions.snapshot(sid)['events'] if event['type']=='workflow.analysis_blocked']
    with projects.sessions.connect() as db:
        assert db.execute('SELECT consumed FROM session_inbox WHERE id=?',('cancelled-inbox',)).fetchone()[0] == 2


def test_length_exhausted_before_prose_gets_one_text_only_retry(runtime_setup):
    service, projects, sid, _ = runtime_setup
    provider = FakeProvider(replies=[
        ModelReply(Message('assistant'), finish_reason='length'),
        ModelReply(Message('assistant', 'The signal is not identifiable.')),
    ])
    result = asyncio.run(AgentEngine(service.settings, projects.sessions, ToolRegistry(), provider).run(
        service, None, 'Is the signal identifiable?', session_id=sid))
    assert result.finish_reason == 'completed' and result.text == 'The signal is not identifiable.'
    assert len(provider.requests) == 2 and provider.requests[-1][1] == []
    assert any(e.get('reason') == 'output_limit' for e in projects.sessions.snapshot(sid)['events'])


def test_project_protocol_quotes_survive_new_session_and_respect_scope(runtime_setup):
    from cira.agent.workspace_tools import Workspace
    from cira.agent.project_memory import search_history, save_protocol
    from cira.knowledge.providers import LocalProvider, MemoryQuery
    service, projects, sid, task = runtime_setup
    sessions = projects.sessions
    workspace = Workspace(service.settings, sid, task)
    tid = sessions.start_turn(sid, 'simulated', 'test')
    sessions.append(sid, tid, 'user', Message('user', '使用金雀门槛 0.17。'))
    seq = search_history(sessions, sid, '金雀')[0]['seq']
    card = save_protocol(service, workspace, '径向采集规则', ['金雀门槛 0.17'])
    assert card['references'] == [{'kind':'history', 'id':f'{sid}:{seq}'}]
    with pytest.raises(ValueError, match='Quote missing'):
        save_protocol(service, workspace, 'test', ['虚构 0.24'])
    other_session = projects.create_session(workspace.project.id)['id']
    query = MemoryQuery(query='径向采集规则', project_id=workspace.project.id, session_id=other_session,
                        allowed_classes=['approved_external'])
    assert LocalProvider(service).recall_now(query)['cards'][0]['observation'] == '金雀门槛 0.17'
    assert not LocalProvider(service).recall_now(query.model_copy(update={'project_id':'other'}))['cards']
    assert not search_history(sessions, other_session, '金雀')
