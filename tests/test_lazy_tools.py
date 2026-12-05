"""Progressive disclosure changes provider context, never execution authority."""

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor

import pytest

from cira.agent.engine import AgentEngine
from cira.agent.messages import Message, ModelReply, StreamEvent, ToolCall, Usage
from cira.agent.provider import FakeProvider
from cira.agent.registry import Empty, ToolRegistry, ToolSpec
from cira.agent.session import SessionStore
from cira.config import Settings
from cira.experiments.service import ExperimentService
from cira.projects import Projects


def spec(name, *, deferred=False, schema=Empty.model_json_schema, **kwargs):
    return ToolSpec(name, 'Inspect ' + name, schema, lambda: name,
                    input_model=Empty, deferred=deferred, group='science', **kwargs)


@pytest.fixture
def sessions(tmp_path):
    store = SessionStore(tmp_path / 'state')
    store.ensure('first')
    store.ensure('second')
    return store


def test_schema_is_lazy_and_discovery_is_paged(sessions):
    materialized = []

    def schema():
        materialized.append(True)
        return Empty.model_json_schema()

    deferred = spec('detail', deferred=True, schema=schema)
    registry = ToolRegistry([spec('core'), deferred, spec('other', deferred=True)])
    visible = registry.provider_snapshot(sessions, 'first')
    assert list(visible) == ['core', 'discover_tools', 'load_tools']
    assert set(registry.snapshot()) == {'core', 'detail', 'other'}
    assert not materialized
    discover = visible['discover_tools']
    index = discover.handler(**discover.prepare({}))
    assert [(row['group'], row['count']) for row in index['groups']] == [('science', 3)]
    assert 'dataset' in index['groups'][0]['description']
    first = discover.handler(group='science', limit=2)
    assert [tool['name'] for tool in first['tools']] == ['core', 'detail']
    assert first['next_offset'] == 2
    assert discover.handler(group='science', offset=2)['next_offset'] is None
    assert not materialized and 'parameters' not in json.dumps(first)
    with pytest.raises(ValueError, match='Unknown tool group'):
        discover.handler(group='missing')
    visible['load_tools'].handler(names=['detail'])
    assert not materialized  # Loading records names, not giant duplicated outputs.
    loaded = registry.provider_snapshot(sessions, 'first')
    assert loaded['detail'].wire()['function']['parameters'] == deferred.schema
    assert loaded['detail'].wire() == deferred.wire()
    assert materialized == [True]


def test_load_is_atomic_idempotent_ordered_and_session_scoped(sessions):
    registry = ToolRegistry([spec('core'), spec('zeta', deferred=True), spec('alpha', deferred=True)])
    visible = registry.provider_snapshot(sessions, 'first')
    baseline = [tool.wire() for tool in visible.values()]
    load = visible['load_tools'].handler
    with pytest.raises(ValueError, match='unavailable'):
        load(names=['zeta', 'missing'])
    assert sessions.loaded_tools('first') == []
    load(names=['zeta', 'zeta'])
    first = [tool.wire() for tool in registry.provider_snapshot(sessions, 'first').values()]
    load(names=['core', 'alpha', 'zeta'])
    second = [tool.wire() for tool in registry.provider_snapshot(sessions, 'first').values()]
    assert second[:len(first)] == first and first[:len(baseline)] == baseline
    assert sessions.loaded_tools('first') == ['zeta', 'alpha']
    restarted = SessionStore(sessions.workspace)
    assert list(registry.provider_snapshot(restarted, 'first'))[-2:] == ['zeta', 'alpha']
    assert list(registry.provider_snapshot(restarted, 'second')) == list(visible)
    scoped = ToolRegistry([spec('core'), spec('alpha', deferred=True)])
    assert 'zeta' not in scoped.provider_snapshot(restarted, 'first')
    with pytest.raises(ValueError, match='unavailable'):
        scoped.provider_snapshot(restarted, 'first')['load_tools'].handler(names=['zeta'])


def test_concurrent_loading_keeps_unique_stable_names(sessions):
    registry = ToolRegistry([spec('one', deferred=True), spec('two', deferred=True)])
    loader = registry.provider_snapshot(sessions, 'first')['load_tools'].handler
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda _: loader(names=['two', 'one', 'one']), range(12)))
    assert sessions.loaded_tools('first') == ['one', 'two']
    assert list(registry.provider_snapshot(sessions, 'first')) == ['discover_tools', 'load_tools', 'one', 'two']


def test_provider_loads_next_step_but_policy_and_admission_still_apply(tmp_path):
    settings = Settings(workspace=tmp_path / 'state', data_root=tmp_path / 'data',
                        knowledge_root=tmp_path / 'knowledge', model_context_tokens=131072,
                        model_output_tokens=1024,
                        action_rules=[{'tool': 'blocked', 'decision': 'deny'}])
    service = ExperimentService(settings)
    projects = Projects(settings)
    root = tmp_path / 'project'
    root.mkdir()
    project = projects.open(str(root), trusted=True)
    sid = projects.create_session(project['id'])['id']
    calls = []

    def revoked(_):
        raise PermissionError('Approval was revoked')

    registry = ToolRegistry([
        ToolSpec('blocked', 'Mutation requiring authorization', Empty.model_json_schema,
                 lambda: calls.append('blocked'), read_only=False, input_model=Empty, deferred=True),
        ToolSpec('revoked', 'Live admission check', Empty.model_json_schema,
                 lambda: calls.append('revoked'), input_model=Empty, admission=revoked, deferred=True),
    ])
    provider = FakeProvider(replies=[
        ModelReply(Message('assistant', tool_calls=[ToolCall('load', 'load_tools', {'names': ['blocked', 'revoked']})]), Usage(1, 1), 'tool_calls'),
        ModelReply(Message('assistant', tool_calls=[ToolCall('blocked-call', 'blocked', {}), ToolCall('revoked-call', 'revoked', {})]), Usage(1, 1), 'tool_calls'),
        ModelReply(Message('assistant', 'Permissions were respected'), Usage(1, 1)),
    ])
    result = asyncio.run(AgentEngine(settings, projects.sessions, registry, provider).run(
        service, None, 'Inspect scope', session_id=sid))
    assert result.finish_reason == 'completed' and not calls
    names = lambda request: [tool['function']['name'] for tool in request[1]]
    assert names(provider.requests[0]) == ['discover_tools', 'load_tools']
    assert names(provider.requests[1]) == ['discover_tools', 'load_tools', 'blocked', 'revoked']
    errors = [json.loads(row['message']['text']).get('error', '')
              for row in projects.sessions.snapshot(sid)['messages'] if row['message']['role'] == 'tool']
    assert any('Permission denied' in error for error in errors)
    assert any('revoked' in error for error in errors)


def test_dictionary_contracts_and_direct_dispatch_remain_compatible(sessions):
    original = Empty.model_json_schema()
    tool = spec('legacy', schema=original, deferred=True)
    registry = ToolRegistry([tool])
    assert registry.snapshot()['legacy'].schema is original
    assert 'legacy' not in registry.provider_snapshot(sessions, 'first')
    assert asyncio.run(registry.snapshot()['legacy'].execute(tool.prepare({}))) == 'legacy'


def test_explicit_narrow_tool_packs_need_no_discovery(sessions):
    registry = ToolRegistry([spec('selected', deferred=True)], progressive=False)
    assert list(registry.provider_snapshot(sessions, 'first')) == ['selected']


@pytest.mark.parametrize('protocol', [
    'chat-completions', 'openai-responses', 'anthropic-messages', 'gemini-interactions',
])
def test_loading_resets_native_catalog_once_then_preserves_checkpoint(sessions, protocol):
    from types import SimpleNamespace
    from cira.agent.continuation import ContinuationContext

    settings = Settings(workspace=sessions.workspace, data_root=sessions.workspace / 'data',
                        knowledge_root=sessions.workspace / 'knowledge', model_context_tokens=131072)
    provider = SimpleNamespace(provider='fixture', model='fixture', api_format=protocol,
                               scope={'model': 'fixture', 'url': 'https://example.test'})
    registry = ToolRegistry([spec('detail', deferred=True)])
    initial = registry.provider_snapshot(sessions, 'first')
    initial_catalog = [tool.wire() for tool in initial.values()]
    fresh = [Message('system', 'Stable instructions'), Message('user', 'Inspect details')]
    sessions.append('first', None, 'user', fresh[-1])
    context = ContinuationContext(sessions, settings, provider)
    prepared = context.prepare('first', fresh, initial_catalog, 256)
    reply = Message('assistant', 'I will inspect the details.')
    sessions.append('first', None, 'first-reply', reply,
                    continuation=context.checkpoint(prepared, reply))
    initial['load_tools'].handler(names=['detail'])
    loaded_catalog = [tool.wire() for tool in registry.provider_snapshot(sessions, 'first').values()]
    next_context = ContinuationContext(SessionStore(sessions.workspace), settings, provider)
    next_messages = next_context.prepare('first', [*fresh, reply], loaded_catalog, 256)
    assert next_context.reset_reason == 'tools_changed'
    completed = Message('assistant', 'Details loaded.')
    sessions.append('first', None, 'second-reply', completed,
                    continuation=next_context.checkpoint(next_messages, completed))
    initial['load_tools'].handler(names=['detail'])
    final_catalog = [tool.wire() for tool in registry.provider_snapshot(sessions, 'first').values()]
    restarted = ContinuationContext(SessionStore(sessions.workspace), settings, provider)
    restarted.prepare('first', [*fresh, reply, completed], final_catalog, 256)
    assert restarted.reset_reason is None and final_catalog == loaded_catalog


def test_existing_workspace_gets_additive_tool_load_table(sessions):
    from cira.schema import initialize

    sessions.append('first', None, 'existing', Message('user', 'Keep this evidence'))
    with sessions.connect() as db:
        db.execute('DROP TABLE agent_tool_loads')
        db.execute('DELETE FROM schema_migrations WHERE version>=7')
        db.execute('INSERT OR IGNORE INTO schema_migrations VALUES(6,1)')
    with sessions.connect() as db:
        initialize(db, sessions.path)
    assert sessions.loaded_tools('first') == []
    assert sessions.view('first')[1][0]['message'].text == 'Keep this evidence'
    sessions.load_tools('first', ['selected'])
    assert sessions.loaded_tools('first') == ['selected']


@pytest.mark.parametrize('protocol,provider_name,cache_ttl', [
    ('chat-completions', 'openai', '5m'),
    ('openai-responses', 'openai', '5m'),
    ('anthropic-messages', 'anthropic', '5m'),
    ('anthropic-messages', 'anthropic', 'off'),
    ('gemini-interactions', 'google', '5m'),
])
def test_actual_http_payload_preserves_loaded_prefix_and_meter_order(
    sessions, monkeypatch, protocol, provider_name, cache_ttl,
):
    from copy import deepcopy
    import httpx
    from cira.agent.provider import create_provider
    from cira.agent.token_meter import measurement_payload

    monkeypatch.setenv('ORDER_TEST_KEY', 'fixture-no-network')
    settings = Settings(
        workspace=sessions.workspace, data_root=sessions.workspace / 'data',
        knowledge_root=sessions.workspace / 'knowledge', provider=provider_name,
        api_format=protocol, api_enabled=True, api_key_env='ORDER_TEST_KEY',
        prompt_cache_ttl=cache_ttl,
    )
    terminal_events = {
        'chat-completions': [
            {'choices': [{'delta': {}, 'finish_reason': 'stop'}]},
        ],
        'openai-responses': [
            {'type': 'response.completed', 'response': {'id': 'r', 'status': 'completed', 'output': []}},
        ],
        'anthropic-messages': [
            {'type': 'message_start', 'message': {'content': []}},
            {'type': 'message_delta', 'delta': {'stop_reason': 'end_turn'}},
            {'type': 'message_stop'},
        ],
        'gemini-interactions': [
            {'event_type': 'interaction.completed', 'interaction': {'id': 'i', 'status': 'completed'}},
        ],
    }

    class Stream(httpx.AsyncByteStream):
        async def __aiter__(self):
            for event in terminal_events[protocol]:
                yield ('data: ' + json.dumps(event) + '\n\n').encode()

    payloads = []

    def handler(request):
        payloads.append(json.loads(request.content))
        return httpx.Response(200, stream=Stream())

    registry = ToolRegistry([
        spec('zeta'), spec('alpha', deferred=True), spec('aardvark', deferred=True),
    ])
    messages = [Message('system', 'Stable rules'), Message('user', 'Inspect')]

    async def run():
        definitions = []
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            provider = create_provider(settings, client)
            provider.session_id = 'first'
            for name in (None, 'alpha', 'aardvark', 'alpha'):
                if name:
                    registry.provider_snapshot(sessions, 'first')['load_tools'].handler(names=[name])
                catalog = [tool.wire() for tool in registry.provider_snapshot(sessions, 'first').values()]
                # Exercise optional native fields as well as ordinary registry defaults.
                del catalog[0]['function']['description']
                catalog[0]['function']['strict'] = True
                before = deepcopy(catalog)
                _, measured_tools, _ = measurement_payload(messages, catalog, protocol)
                assert (await provider.complete(messages, catalog, max_tokens=128)).finish_reason == 'stop'
                transmitted = payloads[-1]['tools']
                if protocol == 'anthropic-messages' and cache_ttl != 'off':
                    assert transmitted[-1]['cache_control'] == {'type': 'ephemeral', 'ttl': cache_ttl}
                    assert all('cache_control' not in tool for tool in transmitted[:-1])
                # Anthropic moves its cache breakpoint to the new tail. Tool
                # definitions and their prefix must stay intact beneath metadata.
                content = [{key: value for key, value in tool.items() if key != 'cache_control'}
                           for tool in transmitted]
                assert content == measured_tools and catalog == before
                if protocol == 'openai-responses':
                    assert content[0]['strict'] is True
                    assert all(tool['strict'] is False for tool in content[1:])
                if protocol != 'chat-completions':
                    assert content[0]['description'] == ''
                if protocol in {'anthropic-messages', 'gemini-interactions'}:
                    assert all('strict' not in tool for tool in content)
                definitions.append(content)
        return definitions

    definitions = asyncio.run(run())
    for old, new in zip(definitions[:2], definitions[1:3]):
        assert new[:len(old)] == old
    assert definitions[2] == definitions[3] and payloads[2] == payloads[3]
    names = [tool.get('name', tool.get('function', {}).get('name')) for tool in definitions[2]]
    assert names == ['zeta', 'discover_tools', 'load_tools', 'alpha', 'aardvark']


@pytest.mark.parametrize('completion', ['valid', 'removed', 'changed', 'length', 'truncated', 'cancelled'])
def test_loading_waits_for_authoritative_stream_completion(tmp_path, completion):
    settings = Settings(workspace=tmp_path / 'state', data_root=tmp_path / 'data',
                        knowledge_root=tmp_path / 'knowledge', model_context_tokens=131072)
    service = ExperimentService(settings)
    projects = Projects(settings)
    project = projects.open(str(tmp_path), trusted=True)
    sid = projects.create_session(project['id'])['id']
    registry = ToolRegistry([spec('detail', deferred=True), spec('other', deferred=True)])
    load = registry.provider_snapshot(projects.sessions, sid)['load_tools']
    assert load.effect == 'state' and load.action({}) == {'risk': 'R0'}
    dispatch_attempts = []
    authoritative = False

    class ObservedEngine(AgentEngine):
        async def _execute(self, item, *args, **kwargs):
            dispatch_attempts.append((item['call'].name, authoritative))
            return await super()._execute(item, *args, **kwargs)

    class Streaming:
        provider, model = 'simulated', 'load-stream'
        requests = 0

        async def stream(self, messages, tools, *, max_tokens):
            nonlocal authoritative
            self.requests += 1
            if self.requests > 1:
                yield StreamEvent('response_complete', reply=ModelReply(Message('assistant', 'Loaded')))
                return
            call = ToolCall('load', 'load_tools', {'names': ['detail']})
            yield StreamEvent('tool_call_complete', index=0, tool_call=call)
            # The engine yields after completed calls so early-read tasks would
            # already have entered _execute. Loading must remain behind a barrier.
            assert dispatch_attempts == [] and projects.sessions.loaded_tools(sid) == []
            if completion == 'cancelled':
                projects.sessions.request_stop(sid)
                await asyncio.Event().wait()
            if completion == 'truncated':
                return
            calls = [call]
            if completion == 'removed':
                calls = []
            elif completion == 'changed':
                calls = [ToolCall('load', 'load_tools', {'names': ['other']})]
            authoritative = True
            finish = 'length' if completion == 'length' else 'tool_calls' if calls else 'stop'
            yield StreamEvent('response_complete', reply=ModelReply(
                Message('assistant', tool_calls=calls), Usage(1, 1), finish))

    result = asyncio.run(ObservedEngine(settings, projects.sessions, registry, Streaming()).run(
        service, None, 'Load the detail schema', session_id=sid))
    if completion == 'valid':
        assert result.finish_reason == 'completed'
        assert dispatch_attempts == [('load_tools', True)]
        assert projects.sessions.loaded_tools(sid) == ['detail']
    else:
        assert result.finish_reason == ('cancelled' if completion == 'cancelled' else 'model_error')
        assert dispatch_attempts == [] and projects.sessions.loaded_tools(sid) == []
    with projects.sessions.connect() as db:
        assert db.execute('SELECT COUNT(*) FROM action_approvals WHERE session_id=?', (sid,)).fetchone()[0] == 0
