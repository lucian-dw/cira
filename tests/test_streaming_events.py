"""Separate evidence for visible text, tool progress, and early read dispatch."""
import asyncio
import json
from pathlib import Path

import httpx
import pytest

from cira.agent.engine import AgentEngine
from cira.agent.messages import Message, ModelReply, StreamEvent, ToolCall, Usage
from cira.agent.provider import FakeProvider, OpenAICompatibleProvider
from cira.agent.registry import Empty, ToolRegistry, ToolSpec
from cira.agent.session import SessionStore
from cira.config import Settings
from cira.experiments.service import ExperimentService
from cira.models import StudySpec

ROOT = Path(__file__).resolve().parents[1]
SID = 'research-fake-demo'


@pytest.fixture
def service(tmp_path):
    config = tmp_path / 'config.json'
    config.write_text(json.dumps({'workspace': str(tmp_path / 'workspace'), 'data_root': str(tmp_path / 'data'), 'knowledge_root': str(ROOT / 'knowledge')}))
    service = ExperimentService(Settings.load(config))
    service.store.create_study(StudySpec.model_validate_json((ROOT / 'examples/fake-study.json').read_text()))
    return service


def test_text_deltas_arrive_before_response_completion_and_survive_restart(service):
    observed = []
    class Streaming:
        provider, model = 'simulated', 'text-stream-test'
        async def stream(self, messages, tools, *, max_tokens):
            yield StreamEvent('text_delta', delta='first ')
            assert observed == ['first ']
            assert callbacks[0]['ephemeral']
            with sessions.connect() as db:
                assert db.execute('SELECT COUNT(*) FROM agent_events').fetchone()[0] == 0
            yield StreamEvent('text_delta', delta='second')
            assert observed == ['first ', 'first second']
            yield StreamEvent('response_complete', reply=ModelReply(Message('assistant', 'first second'), Usage(2, 2)))
    sessions = SessionStore(service.settings.workspace)
    callbacks = []
    result = asyncio.run(AgentEngine(service.settings, sessions, ToolRegistry(), Streaming()).run(service, 'fake-demo', 'read', on_text=observed.append, on_event=callbacks.append))
    assert result.finish_reason == 'completed'
    snapshot = SessionStore(service.settings.workspace).snapshot(SID)
    assert [e['type'] for e in snapshot['events']] == ['text_delta', 'text_delta', 'response_complete']
    assert [e['stream_id'] for e in callbacks if e.get('ephemeral')] == [e['stream_id'] for e in snapshot['events'] if e['type']=='text_delta']
    assert callbacks[-1]['seq'] == snapshot['events'][-1]['seq']
    assert len(sessions.snapshot(SID, limit=2)['events']) == 2


def test_tool_progress_is_durable_and_original_call_order_is_preserved(service):
    sessions = SessionStore(service.settings.workspace)
    async def read():
        await asyncio.sleep(.005)
        return {'answer': 42}
    registry = ToolRegistry([ToolSpec('read', 'read', Empty.model_json_schema(), read, input_model=Empty)])
    provider = FakeProvider(replies=[ModelReply(Message('assistant', tool_calls=[ToolCall('b', 'read', {}), ToolCall('a', 'read', {})]), Usage(2, 2), 'tool_calls'), ModelReply(Message('assistant', 'done'), Usage(2, 2))])
    callbacks = []
    result = asyncio.run(AgentEngine(service.settings, sessions, registry, provider).run(service, 'fake-demo', 'read', on_event=callbacks.append))
    assert result.finish_reason == 'completed'
    snapshot = sessions.snapshot(SID)
    for call_id in ('b', 'a'):
        assert [e['stage'] for e in callbacks if e['type'] == 'tool_progress' and e['call_id'] == call_id] == ['prepared', 'dispatched', 'completed']
    assert [r['message']['tool_call_id'] for r in snapshot['messages'] if r['message']['role'] == 'tool'] == ['b', 'a']
    assert all(i['status'] == 'completed' and i['result']['ok'] for i in snapshot['intents'])


def test_true_per_call_signal_runs_four_reads_early_but_writes_and_later_reads_wait(service):
    sessions = SessionStore(service.settings.workspace)
    active, maximum, started = 0, 0, []
    release, four_started, all_early_done = asyncio.Event(), asyncio.Event(), asyncio.Event()
    complete = False
    finished = 0
    async def read(number):
        nonlocal active, maximum, finished
        if number == 6:
            assert complete and 'write' in started
        else:
            assert not complete
        started.append(number)
        active += 1
        maximum = max(maximum, active)
        if active == 4:
            four_started.set()
        await release.wait()
        await asyncio.sleep(.001 * (6-number))
        active -= 1
        finished += 1
        if finished == 6:
            all_early_done.set()
        return number
    async def write():
        assert complete and finished == 6
        started.append('write')
        return 'saved'
    schema = {'type': 'object', 'properties': {'number': {'type': 'integer'}}, 'required': ['number'], 'additionalProperties': False}
    service.settings.action_rules = [{"tool": "write", "decision": "allow"}]
    registry = ToolRegistry([ToolSpec('read', 'read', schema, read), ToolSpec('write', 'write', Empty.model_json_schema(), write, read_only=False, input_model=Empty)])
    calls = [ToolCall(f'c-{i}', 'read', {'number': i}) for i in range(6)] + [ToolCall('mutate', 'write', {}), ToolCall('last-read', 'read', {'number': 6})]
    class Streaming:
        provider, model = 'simulated', 'true-per-call-test'
        requests = 0
        async def stream(self, messages, tools, *, max_tokens):
            nonlocal complete
            self.requests += 1
            if self.requests == 2:
                yield StreamEvent('response_complete', reply=ModelReply(Message('assistant', 'done'), Usage(2, 2)))
                return
            for i, call in enumerate(calls):
                yield StreamEvent('tool_call_complete', index=i, tool_call=call)
            await asyncio.wait_for(four_started.wait(), 1)
            assert len(started) == 4 and 'write' not in started and 6 not in started
            release.set()
            await asyncio.wait_for(all_early_done.wait(), 1)
            assert 'write' not in started and 6 not in started
            complete = True
            yield StreamEvent('response_complete', reply=ModelReply(Message('assistant', tool_calls=calls), Usage(2, 2), 'tool_calls'))
    result = asyncio.run(AgentEngine(service.settings, sessions, registry, Streaming()).run(service, 'fake-demo', 'read and write'))
    assert result.finish_reason == 'completed' and maximum == 4
    snapshot = sessions.snapshot(SID, limit=100)
    assert [r['message']['tool_call_id'] for r in snapshot['messages'] if r['message']['role'] == 'tool'] == [c.id for c in calls]
    response_seq = next(e['seq'] for e in snapshot['events'] if e['type'] == 'response_complete')
    dispatch = {e['call_id']: e['seq'] for e in snapshot['events'] if e['type'] == 'tool_progress' and e['stage'] == 'dispatched'}
    assert dispatch['c-0'] < response_seq < dispatch['mutate'] < dispatch['last-read']


def test_chat_completions_parseable_arguments_do_not_complete_calls(service, monkeypatch):
    monkeypatch.setenv(service.settings.api_key_env, 'mock-only')
    service.settings.api_enabled = True
    dispatched = []
    async def read():
        dispatched.append(True)
        return 'ok'
    registry = ToolRegistry([ToolSpec('read', 'read', Empty.model_json_schema(), read, input_model=Empty)])
    requests = 0
    class Body(httpx.AsyncByteStream):
        async def __aiter__(self):
            def data(value):
                return ('data: ' + json.dumps(value) + '\n\n').encode()
            yield data({'choices': [{'delta': {'tool_calls': [{'index': 0, 'id': 'read-call', 'function': {'name': 'read', 'arguments': '{}'}}]}, 'finish_reason': None}]})
            await asyncio.sleep(.01)
            assert not dispatched
            yield data({'choices': [{'delta': {}, 'finish_reason': 'tool_calls'}]})
            yield data({'choices': [], 'usage': {'prompt_tokens': 2, 'completion_tokens': 2}})
            yield b'data: [DONE]\n\n'
    async def handler(request):
        nonlocal requests
        requests += 1
        if requests == 1:
            return httpx.Response(200, stream=Body())
        return httpx.Response(200, text='data: '+json.dumps({'choices': [{'delta': {'content': 'done'}, 'finish_reason': 'stop'}], 'usage': {'prompt_tokens': 2, 'completion_tokens': 2}})+'\n\ndata: [DONE]\n\n')
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            sessions = SessionStore(service.settings.workspace)
            result = await AgentEngine(service.settings, sessions, registry, OpenAICompatibleProvider(service.settings, client=client)).run(service, 'fake-demo', 'read')
            assert result.finish_reason == 'completed' and dispatched == [True]
            assert result.budget['source'] == 'api' and result.budget['spent_tokens'] == 8
            assert any(e['type'] == 'tool_arguments_delta' and e['delta'] == '{}' for e in sessions.snapshot(SID)['events'])
    asyncio.run(run())


def test_interruption_keeps_early_read_intent_without_replaying_or_dispatching_write(service):
    sessions = SessionStore(service.settings.workspace)
    read_finished, pause = asyncio.Event(), asyncio.Event()
    executions = []
    async def read():
        executions.append('read')
        read_finished.set()
        return {'durable': True}
    async def write():
        executions.append('write')
    registry = ToolRegistry([ToolSpec('read', 'read', Empty.model_json_schema(), read, input_model=Empty), ToolSpec('write', 'write', Empty.model_json_schema(), write, read_only=False, input_model=Empty)])
    class Interrupted:
        provider, model = 'simulated', 'interrupted-stream'
        async def stream(self, messages, tools, *, max_tokens):
            yield StreamEvent('tool_call_complete', index=0, tool_call=ToolCall('early', 'read', {}))
            yield StreamEvent('tool_call_complete', index=1, tool_call=ToolCall('pending', 'write', {}))
            await pause.wait()
    async def run():
        pending = asyncio.create_task(AgentEngine(service.settings, sessions, registry, Interrupted()).run(service, 'fake-demo', 'read then write'))
        await asyncio.wait_for(read_finished.wait(), 1)
        sessions.request_stop(SID)
        return await pending
    assert asyncio.run(run()).finish_reason == 'cancelled'
    restarted = SessionStore(service.settings.workspace)
    with restarted.turn_gate(SID):
        restarted.recover(SID, service)
        restarted.recover(SID, service)
    snapshot = restarted.snapshot(SID)
    assert executions == ['read']
    results = [r['message'] for r in snapshot['messages'] if r['message']['role'] == 'tool']
    assert [r['tool_call_id'] for r in results] == ['early', 'pending']
    assert json.loads(results[0]['text'])['value']['durable']
    assert not json.loads(results[1]['text'])['ok']
    assert snapshot['simulated_budget']['usage_known'] is False


def test_changed_completed_call_rejects_mutation_but_records_measured_usage(service):
    sessions = SessionStore(service.settings.workspace)
    writes = []
    registry = ToolRegistry([ToolSpec('write', 'write', Empty.model_json_schema(), lambda: writes.append(True), read_only=False, input_model=Empty)])
    class Invalid:
        provider, model = 'simulated', 'invalid-stream'
        async def stream(self, messages, tools, *, max_tokens):
            yield StreamEvent('tool_call_complete', index=0, tool_call=ToolCall('old', 'write', {}))
            yield StreamEvent('response_complete', reply=ModelReply(Message('assistant', tool_calls=[ToolCall('changed', 'write', {})]), Usage(3, 4), 'tool_calls'))
    result = asyncio.run(AgentEngine(service.settings, sessions, registry, Invalid()).run(service, 'fake-demo', 'write'))
    assert result.finish_reason == 'model_error' and not writes
    assert result.budget['spent_tokens'] == 7 and result.budget['usage_known']
    assert sessions.snapshot(SID)['budget']['requests'] == 0
    sessions.ensure('external-only', 'fake-demo')
    tid = sessions.start_turn('external-only', 'external', 'human-decision')
    sessions.append_external('external-only', 'fake-demo', 'external-decision', {'decision': 'stop', 'source': 'external'})
    sessions.finish_turn(tid, 'completed', 'Stop based on supplied evidence', 0, 'human-decision')
    assert sessions.snapshot('external-only')['budget']['requests'] == 0
    assert sessions.snapshot('external-only')['external_budget']['requests'] == 0


def test_crash_before_final_response_recovers_orphan_intents_once(service):
    sessions = SessionStore(service.settings.workspace)
    sessions.ensure(SID, 'fake-demo')
    tid = sessions.start_turn(SID, 'simulated', 'crashed-stream')
    # Persisted in completion arrival order, restored in original response order.
    write = ToolCall('later-write', 'write', {})
    read = ToolCall('first-read', 'read', {})
    sessions.intent(SID, tid, 'unfinished-group', write, {}, call_index=1)
    intent = sessions.intent(SID, tid, 'unfinished-group', read, {}, call_index=0)
    sessions.intent_status(intent, 'completed', {'ok': True, 'value': {'from_early_read': True}})
    restarted = SessionStore(service.settings.workspace)
    with restarted.turn_gate(SID):
        restarted.recover(SID, service)
        restarted.recover(SID, service)
    snapshot = restarted.snapshot(SID)
    messages = [r['message'] for r in snapshot['messages']]
    assert [c['id'] for c in messages[0]['tool_calls']] == ['first-read', 'later-write']
    assert [m['tool_call_id'] for m in messages if m['role'] == 'tool'] == ['first-read', 'later-write']
    assert len([e for e in snapshot['events'] if e.get('stage') == 'recovered']) == 2
    assert next(i for i in snapshot['intents'] if i['call_id'] == 'later-write')['status'] == 'cancelled'
    # Compaction must not cause historical intents to be reconstructed again.
    session, rows = restarted.view(SID)
    restarted.compact(SID, session['revision'], rows[-1]['seq'], {'source': {'through_seq': rows[-1]['seq']}})
    with restarted.turn_gate(SID):
        restarted.recover(SID, service)
    assert len(restarted.snapshot(SID)['messages']) == 3
