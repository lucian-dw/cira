"""Critical behavior checks for the owned loop, durable boundaries and MCP."""
import asyncio
import json
import sys
from pathlib import Path

import pytest

from cira.agent.context import Artifacts, ContextBuilder, complete_groups
from cira.agent.engine import AgentEngine
from cira.agent.messages import Message, ModelReply, ToolCall, Usage
from cira.agent.provider import FakeProvider, OpenAICompatibleProvider
from cira.agent.registry import Empty, ToolRegistry, ToolSpec, research_registry
from cira.agent.session import SessionBusy, SessionStore
from cira.config import Settings
from cira.experiments.service import ExperimentService
from cira.host import FakeHost
from cira.models import RunProposal, StudySpec

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def service(tmp_path):
    path = tmp_path / 'config.json'
    path.write_text(json.dumps({'workspace': str(tmp_path / 'workspace'), 'data_root': str(tmp_path / 'data'), 'knowledge_root': str(ROOT / 'knowledge')}))
    service = ExperimentService(Settings.load(path))
    service.store.create_study(StudySpec.model_validate_json((ROOT / 'examples/fake-study.json').read_text()))
    return service


def test_fake_loop_order_errors_usage_and_real_provider_gate(service):
    host = FakeHost(service.settings)
    assert host.plan(service, 'fake-demo')['candidates'] == service.store.spec('fake-demo').candidates
    assert host.last_result.finish_reason == 'completed'
    assert host.last_result.provider == 'simulated'
    sessions = SessionStore(service.settings.workspace)
    snapshot = sessions.snapshot('research-fake-demo')
    messages = [r['message'] for r in snapshot['messages']]
    ids = [c['id'] for m in messages for c in m['tool_calls']]
    assert ids == [m['tool_call_id'] for m in messages if m['role'] == 'tool']
    assert snapshot['budget']['cost'] is None
    provider = FakeProvider(replies=[ModelReply(Message('assistant', tool_calls=[ToolCall('unknown-call', 'missing', {})]), Usage(1, 1), 'tool_calls'), ModelReply(Message('assistant', 'Tool failure is visible'), Usage(1, 1))])
    registry = research_registry(service, 'fake-demo', sessions, 'research-fake-demo')
    result = asyncio.run(AgentEngine(service.settings, sessions, registry, provider).run(service, 'fake-demo', 'Inspect'))
    assert result.finish_reason == 'completed'
    assert any('KeyError' in m.text for m in provider.requests[1][0] if m.role == 'tool')
    next_provider = FakeProvider(replies=[ModelReply(Message('assistant', 'Continue'), Usage(1, 1))])
    continued = asyncio.run(AgentEngine(service.settings, sessions, registry, next_provider).run(service, 'fake-demo', 'Inspect'))
    assert continued.finish_reason == 'completed' and continued.budget['requests'] > result.budget['requests']
    with pytest.raises(RuntimeError, match='disabled'):
        OpenAICompatibleProvider(service.settings)


def test_model_error_survives_engine_and_session_restart(service, monkeypatch):
    import httpx
    from cira.agent.provider import create_provider
    monkeypatch.setenv('ERROR_TEST_KEY', 'private-fixture-key')
    settings = service.settings.model_copy(update=dict(provider='openai', api_format='openai-responses',
        base_url='https://api.example.test/v1', api_enabled=True, api_key_env='ERROR_TEST_KEY'))
    def handler(request):
        return httpx.Response(400, headers={'x-request-id':'req-fixture'}, json={'error':{'message':"Field 'include' is not supported", 'type':'invalid_request_error'}})
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await AgentEngine(settings, SessionStore(settings.workspace), ToolRegistry(), create_provider(settings, client)).run(service, 'fake-demo', 'Inspect')
    result = asyncio.run(run())
    assert result.finish_reason == 'model_error' and result.error['request_id'] == 'req-fixture'
    snapshot = SessionStore(settings.workspace).snapshot('research-fake-demo')
    assert snapshot['turns'][0]['error'] == result.error
    assert len([e for e in snapshot['events'] if e['type'] == 'error']) == 1
    assert 'private-fixture-key' not in json.dumps(snapshot)


def test_cancel_and_single_session_gate(service):
    class Waiting(FakeProvider):
        async def complete(self, *args, **kwargs):
            await asyncio.sleep(10)
    sessions = SessionStore(service.settings.workspace)
    registry = research_registry(service, 'fake-demo', sessions, 'research-fake-demo')
    async def run():
        engine = AgentEngine(service.settings, sessions, registry, Waiting())
        pending = asyncio.create_task(engine.run(service, 'fake-demo', 'Wait'))
        await asyncio.sleep(.03)
        with pytest.raises(SessionBusy):
            with sessions.turn_gate('research-fake-demo'):
                pass
        sessions.request_stop('research-fake-demo')
        return await pending
    assert asyncio.run(run()).finish_reason == 'cancelled'
    assert sessions.snapshot('research-fake-demo')['simulated_budget']['usage_known'] is False


def test_long_turn_ignores_demo_caps_and_compacts_history(service):
    settings = Settings.model_validate({**service.settings.model_dump(),
        'turn_max_steps': 2, 'turn_timeout_seconds': .001, 'analysis_max_turns': 1,
        'model_context_tokens': 18000, 'model_output_tokens': 512, 'context_tool_reserve': 512})
    service.settings = settings
    sessions = SessionStore(settings.workspace)
    seen = []
    def inspect():
        seen.append(len(seen))
        return {'observation': 'bounded evidence ' * 220}
    registry = ToolRegistry([ToolSpec('inspect', 'Read observation', Empty.model_json_schema(), inspect, input_model=Empty)])
    replies = [ModelReply(Message('assistant', 'Review evidence. ' * 120,
        tool_calls=[ToolCall(f'call-{i}', 'inspect', {})]), Usage(1, 1), 'tool_calls') for i in range(24)]
    provider = FakeProvider(replies=[*replies, ModelReply(Message('assistant', 'Research complete'), Usage(1, 1))])
    result = asyncio.run(AgentEngine(settings, sessions, registry, provider).run(service, 'fake-demo', 'Compare observations'))
    assert result.finish_reason == 'completed' and result.steps == 25
    assert len(seen) == 24
    snapshot = SessionStore(settings.workspace).snapshot('research-fake-demo')
    assert snapshot['session']['compacted_through'] > 0
    with sessions.connect() as db:
        assert db.execute("SELECT COUNT(*) FROM agent_messages WHERE json_extract(message,'$.role')='tool'").fetchone()[0] == 24
    assert settings.model_request_timeout_seconds == 120
    assert not {'turn_max_steps', 'turn_timeout_seconds', 'analysis_max_turns'} & settings.model_dump().keys()


def test_restart_reconciles_side_effect_without_replay(service):
    sessions = SessionStore(service.settings.workspace)
    sid = 'research-fake-demo'
    sessions.ensure(sid, 'fake-demo')
    tid = sessions.start_turn(sid, 'test', 'test')
    call = ToolCall('stable-call', 'submit_experiment', {'proposal': {'run_id': 'already-submitted', 'seconds': 1}})
    sessions.append(sid, tid, 'interrupted-group', Message('assistant', tool_calls=[call]))
    intent = sessions.intent(sid, tid, 'interrupted-group', call, call.arguments)
    sessions.intent_status(intent, 'dispatched')
    state = service.store.state('fake-demo')
    state.goal_authorized = True
    service.store.save_state(state)
    service.submit('fake-demo', RunProposal(run_id='already-submitted', seconds=1))
    restarted = SessionStore(service.settings.workspace)
    with restarted.turn_gate(sid):
        restarted.recover(sid, service)
        restarted.recover(sid, service)
    snapshot = restarted.snapshot(sid)
    assert len(service.store.jobs()) == 1
    assert snapshot['intents'][0]['status'] == 'reconciled'
    assert len([r for r in snapshot['messages'] if r['message']['role'] == 'tool']) == 1
    assert restarted.append_external(sid, 'fake-demo', 'receipt-1', {'run_id': 'already-submitted'})
    assert not restarted.append_external(sid, 'fake-demo', 'receipt-1', {'run_id': 'already-submitted'})


def test_spill_compact_sources_and_stale_revision(service):
    sessions, sid = SessionStore(service.settings.workspace), 'research-fake-demo'
    sessions.ensure(sid, 'fake-demo')
    artifacts = Artifacts(sessions, sid, 'fake-demo')
    spilled = artifacts.spill({'log': 'x' * 9000})
    assert artifacts.read(spilled['artifact_id'], 100, 30)['text'] == 'x' * 30
    for i in range(4):
        sessions.append(sid, 'old', f'g-{i}', Message('user', f'Observed evidence {i}: ' + 'a' * 1500))
    sessions.append(sid, 'current', 'current', Message('user', 'What follows from evidence?'))
    service.settings.model_context_tokens = 12000  # Current persona prefix plus output/tool reserves.
    builder = ContextBuilder(sessions, service.settings)
    built = builder.build(sid, service, 'fake-demo', [])
    assert any('Current authoritative' in m.text for m in built)
    assert any('through_seq' in m.text for m in built)
    session, rows = sessions.view(sid)
    assert complete_groups(rows)
    assert not sessions.compact(sid, session['revision']-1, 100, {'bad': True})
    assert len(sessions.snapshot(sid)['messages']) == 5  # Raw transcript survives.


def test_parallel_reads_ordered_writes_and_latest_admission(service):
    service.settings.action_rules = [{"tool": "write", "decision": "allow"}]
    sessions = SessionStore(service.settings.workspace)
    seen = []
    async def read():
        seen.append('read-start')
        await asyncio.sleep(.01)
        seen.append('read-end')
        return 1
    async def write():
        seen.append('write')
        return 2
    registry = ToolRegistry([ToolSpec('read', 'read', Empty.model_json_schema(), read, input_model=Empty), ToolSpec('write', 'write', Empty.model_json_schema(), write, read_only=False, input_model=Empty)])
    provider = FakeProvider(replies=[ModelReply(Message('assistant', tool_calls=[ToolCall('a', 'read', {}), ToolCall('b', 'read', {}), ToolCall('c', 'write', {})]), Usage(1, 1), 'tool_calls'), ModelReply(Message('assistant', 'done'), Usage(1, 1))])
    result = asyncio.run(AgentEngine(service.settings, sessions, registry, provider).run(service, 'fake-demo', 'run'))
    assert result.finish_reason == 'completed'
    assert seen == ['read-start', 'read-start', 'read-end', 'read-end', 'write']
    tools = research_registry(service, 'fake-demo', sessions, 'research-fake-demo', read_only=False).snapshot()
    with pytest.raises(ValueError, match='authorized'):
        asyncio.run(tools['submit_experiment'].execute({'proposal': {'run_id': 'blocked', 'seconds': 1}}))
    assert not service.store.jobs()


def test_mcp_stdio_discovery_call_and_close(service):
    from cira.agent.mcp_client import MCPClient
    async def run():
        code = 'from cira.config import Settings; from cira.tools import server; import sys; server(Settings.load(sys.argv[1]), "fake-demo", read_only=True).run()'
        client = MCPClient(sys.executable, ['-c', code, str(service.settings.config_path)])
        async with client:
            assert 'inspect_case' in client.catalog
            assert 'submit_experiment' not in client.catalog
            result = await client.call('inspect_case', {})
            assert 'fake-demo' in json.dumps(result) or 'simulated' in json.dumps(result)
        assert client.valid is False and client.session is None
    asyncio.run(run())


def test_cancelled_sync_mutation_blocks_until_durable_outcome(service):
    service.settings.action_rules = [{"tool": "mutation", "decision": "allow"}]
    import threading
    entered, release = threading.Event(), threading.Event()
    def mutation():
        entered.set()
        release.wait(2)
        return {'committed': True}
    sessions, sid = SessionStore(service.settings.workspace), 'research-fake-demo'
    registry = ToolRegistry([ToolSpec('mutation', 'write', Empty.model_json_schema(), mutation, read_only=False, input_model=Empty)])
    provider = FakeProvider(replies=[ModelReply(Message('assistant', tool_calls=[ToolCall('mutate-call', 'mutation', {})]), Usage(1, 1), 'tool_calls')])
    async def run():
        pending = asyncio.create_task(AgentEngine(service.settings, sessions, registry, provider).run(service, 'fake-demo', 'write'))
        while not entered.is_set():
            await asyncio.sleep(.01)
        sessions.request_stop(sid)
        result = await pending
        assert result.finish_reason == 'cancelled'
        assert sessions.snapshot(sid)['session']['status'] == 'stopping'
        try:
            with pytest.raises(SessionBusy):
                with sessions.turn_gate(sid):
                    pass
        finally:
            release.set()
        for _ in range(100):
            if sessions.snapshot(sid)['intents'][0]['status'] == 'completed':
                break
            await asyncio.sleep(.01)
        with sessions.turn_gate(sid):
            pass
        snapshot = sessions.snapshot(sid)
        assert snapshot['session']['status'] == 'cancelled'
        assert snapshot['intents'][0]['result']['value']['committed']
        assert any(r['external_id'] and r['external_id'].startswith('late-') for r in snapshot['messages'])
    asyncio.run(run())


def test_provider_stream_contract_and_mcp_cancellation(service, monkeypatch, tmp_path):
    import httpx
    from cira.agent.mcp_client import MCPClient
    monkeypatch.setenv(service.settings.api_key_env, 'mock-only-never-sent-to-network')
    service.settings.api_enabled = True
    chunks = [
        {'model': 'actual-model', 'choices': [{'delta': {'content': 'Inspect', 'tool_calls': [{'index': 0, 'id': 'stream-call', 'function': {'name': 'inspect_case', 'arguments': '{'}}]}, 'finish_reason': None}]},
        {'choices': [{'delta': {'tool_calls': [{'index': 0, 'function': {'arguments': '}'}}]}, 'finish_reason': None}]},
        {'choices': [{'delta': {}, 'finish_reason': 'tool_calls'}], 'usage': {'prompt_tokens': 12, 'completion_tokens': 8}},
    ]
    async def handler(request):
        payload = json.loads(request.content)
        assert request.url.path.endswith('/chat/completions')
        assert payload['model'] == service.settings.model
        assert payload['thinking'] == {'type': 'disabled'}
        return httpx.Response(200, text=''.join('data: '+json.dumps(c)+'\n\n' for c in chunks)+'data: [DONE]\n\n')
    marker = tmp_path / 'cancelled.txt'
    script = tmp_path / 'mcp_test_server.py'
    script.write_text('from mcp.server.fastmcp import FastMCP\nimport asyncio, pathlib\nmcp=FastMCP("cancel-test")\n@mcp.tool()\nasync def wait() -> str:\n    try:\n        await asyncio.sleep(10)\n    finally:\n        pathlib.Path('+repr(str(marker))+').write_text("cancelled")\n    return "done"\nmcp.run()\n')
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            reply = await OpenAICompatibleProvider(service.settings, client=client).complete([Message('user', 'inspect')], [], max_tokens=30)
        assert reply.actual_model == 'actual-model'
        assert reply.message.tool_calls[0].arguments == '{}'
        assert reply.usage.total == 20
        async with MCPClient(sys.executable, [str(script)]) as client:
            pending = asyncio.create_task(client.call('wait', {}))
            await asyncio.sleep(.1)
            pending.cancel()
            with pytest.raises(asyncio.CancelledError):
                await pending
            for _ in range(100):
                if marker.exists():
                    break
                await asyncio.sleep(.01)
            assert marker.exists()
            assert 'wait' in await client.discover()
    asyncio.run(run())


def test_submit_ends_turn_and_simulated_budget_does_not_charge_api(service):
    sessions = SessionStore(service.settings.workspace)
    state = service.store.state('fake-demo')
    state.goal_authorized = True
    service.store.save_state(state)
    registry = research_registry(service, 'fake-demo', sessions, 'research-fake-demo', read_only=False)
    provider = FakeProvider(replies=[ModelReply(Message('assistant', tool_calls=[ToolCall('submit-call', 'submit_experiment', {'proposal': {'run_id': 'watched-run', 'seconds': 1}})]), Usage(15, 10), 'tool_calls')])
    result = asyncio.run(AgentEngine(service.settings, sessions, registry, provider).run(service, 'fake-demo', 'Submit approved run'))
    assert result.finish_reason == 'waiting_for_experiment'
    assert len(provider.requests) == 1
    assert service.get('watched-run')['status'] == 'queued'
    snapshot = sessions.snapshot('research-fake-demo')
    assert snapshot['budget']['requests'] == 0
    assert snapshot['simulated_budget']['requests'] == 1
    assert result.budget['simulated']
    with service.store.connect() as db:
        watch = db.execute('SELECT session_id,turn_id FROM watches WHERE run_id=?', ('watched-run',)).fetchone()
    assert watch['session_id'] == 'research-fake-demo' and watch['turn_id'] == result.turn_id
