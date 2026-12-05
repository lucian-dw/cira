"""Regressions for concrete cancellation and event-loop ownership failures."""

import asyncio
import shlex
import sys
import threading

import pytest

from cira.agent.messages import Message, ModelReply, ToolCall
from cira.agent.provider import FakeProvider
from cira.agent.registry import Empty, ToolRegistry, ToolSpec
from cira.agent.session import SessionBusy
from cira.config import Settings
from cira.experiments.service import ExperimentService
from cira.projects import Projects
from cira.session_runtime import SessionRuntime


@pytest.fixture
def harness(tmp_path, monkeypatch):
    settings = Settings(workspace=tmp_path / 'state', data_root=tmp_path / 'data',
                        knowledge_root=tmp_path / 'knowledge')
    service = ExperimentService(settings)
    projects = Projects(settings)
    project = projects.open(str(tmp_path), trusted=True)
    sid = projects.create_session(project['id'])['id']
    projects.set_permission(sid, 'full_access', confirmed=True)
    # Session titles are unrelated to the operation under test.
    async def no_title(*args):
        pass
    monkeypatch.setattr(SessionRuntime, '_title', no_title)
    return service, projects, sid


def test_stop_accepts_inflight_mutation_and_retains_its_late_receipt(harness, monkeypatch):
    service, projects, sid = harness
    entered, release = threading.Event(), threading.Event()
    def mutate():
        entered.set()
        release.wait(3)
        return {'committed': True}
    registry = ToolRegistry([ToolSpec('mutate', 'Controlled write', Empty.model_json_schema(),
                                     mutate, read_only=False, input_model=Empty)])
    provider = FakeProvider(replies=[ModelReply(Message('assistant', tool_calls=[ToolCall('write', 'mutate', {})]))])
    monkeypatch.setattr('cira.agent.workspace_tools.workspace_registry', lambda *a, **k: registry)
    monkeypatch.setattr('cira.host.create_provider', lambda _: provider)

    async def run():
        runtime = SessionRuntime(service)
        runtime.submit(sid, 'Perform the controlled write')
        try:
            assert await asyncio.to_thread(entered.wait, 2)
            result = await runtime.cancel(sid)
            assert result['status'] == 'stopping'
            assert projects.sessions.snapshot(sid)['intents'][0]['status'] == 'inflight_after_cancel'
            with pytest.raises(SessionBusy):
                with projects.sessions.turn_gate(sid):
                    pass
            owner = projects.session(sid)['active_task_id']
            with pytest.raises(SessionBusy):
                runtime.submit(sid, 'Must wait for the dispatched mutation')
            assert projects.session(sid)['active_task_id'] == owner
        finally:
            release.set()
            await runtime.close()
        for _ in range(100):
            snapshot = projects.sessions.snapshot(sid)
            late_id = 'late-' + snapshot['intents'][0]['intent_id']
            if snapshot['intents'][0]['status'] == 'completed' and any(
                    row['external_id'] == late_id for row in snapshot['messages']):
                break
            await asyncio.sleep(.01)
        assert snapshot['session']['status'] == 'cancelled'
        assert snapshot['intents'][0]['result']['value']['committed']
        assert any(row['external_id'] == 'late-' + snapshot['intents'][0]['intent_id']
                   for row in snapshot['messages'])
    asyncio.run(run())


def test_action_inspection_does_not_block_the_session_event_loop(harness):
    from cira.action_policy import ActionPolicy

    service, projects, sid = harness
    projects.start_task(sid, 'Inspect remote file metadata')
    inspected = threading.Event()
    release = threading.Event()
    def inspect_action(args):
        inspected.set()
        release.wait(.5)
        return {}
    spec = ToolSpec('read', 'Read', Empty.model_json_schema(), lambda: None,
                    action=inspect_action)
    item = {'spec': spec, 'args': {}, 'intent': 'inspection', 'call': ToolCall('read', 'read', {})}

    async def run():
        permit = asyncio.create_task(ActionPolicy(service, sid).authorize(item, None))
        try:
            assert await asyncio.to_thread(inspected.wait, 1)
            # Reaching this while inspection is blocked proves other sessions,
            # stop requests and streamed events can still make progress.
            assert not permit.done()
            release.set()
            assert (await permit)['status'] == 'allow'
        finally:
            release.set()
            await asyncio.gather(permit, return_exceptions=True)
    asyncio.run(run())


def test_snapshot_cursor_replays_completion_committed_during_snapshot(harness, monkeypatch):
    from starlette.applications import Starlette
    from starlette.testclient import TestClient
    from cira.sessions_api import routes

    service, _, sid = harness
    runtime = SessionRuntime(service)
    sessions = runtime.projects.sessions
    tid = sessions.start_turn(sid, 'simulated', 'fixture')
    original = sessions.snapshot
    def snapshot_then_complete(*args, **kwargs):
        result = original(*args, **kwargs)
        sessions.finish_turn(tid, 'completed', 'Done', 0, 'fixture')
        sessions.append_event(sid, tid, tid, {'type': 'turn.completed'})
        return result
    monkeypatch.setattr(sessions, 'snapshot', snapshot_then_complete)
    with TestClient(Starlette(routes=routes(service, runtime))) as client:
        snapshot = client.get('/api/sessions/' + sid).json()
        assert snapshot['turns'][0]['finish_reason'] is None
        replay = client.get(f'/api/sessions/{sid}/events?after={snapshot["cursor"]}').json()
        assert [event['kind'] for event in replay['events']] == ['turn.completed']


def test_workflow_history_limit_never_hides_active_or_paused_work(harness):
    from starlette.applications import Starlette
    from starlette.testclient import TestClient
    from cira.scientific_api import routes
    from cira.scientific_store import Records

    service, _, sid = harness
    records = Records(service.settings)
    for index in range(14):
        records.put('workflow', f'flow-{index}', {
            'session_id': sid, 'status': 'running' if index < 2 else 'completed',
            'paused': index == 1, 'nodes': {}, 'plan': {'objective': 'fixture'}, 'started': index,
        })
    with TestClient(Starlette(routes=routes(service))) as client:
        rows = client.get('/api/workflows?session_id=' + sid).json()
        assert {row['id'] for row in rows} == {'flow-0', 'flow-1', *[f'flow-{i}' for i in range(4, 14)]}
        trace = client.get('/api/workflows?session_id=' + sid + '&view=trace').json()
        assert {row['id'] for row in trace} == {'flow-0', 'flow-1', 'flow-11', 'flow-12', 'flow-13'}


def test_approval_resume_returns_unprepared_call_error_without_losing_the_turn(harness):
    import json
    from cira.action_policy import ActionPolicy
    from cira.agent.engine import AgentEngine

    service, projects, sid = harness
    projects.set_permission(sid, 'ask_me')
    projects.start_task(sid, 'Perform one approved write')
    writes = []
    registry = ToolRegistry([ToolSpec('write', 'Write', Empty.model_json_schema(),
                                     lambda: writes.append('saved'), read_only=False, input_model=Empty)])
    provider = FakeProvider(replies=[
        ModelReply(Message('assistant', tool_calls=[ToolCall('valid', 'write', {}),
                                                    ToolCall('invalid', 'unknown_tool', {})])),
        ModelReply(Message('assistant', 'Write saved; unsupported call was not executed.')),
    ])
    engine = AgentEngine(service.settings, projects.sessions, registry, provider)
    async def run():
        assert (await engine.run(service, None, 'Write once', session_id=sid)).finish_reason == 'waiting_approval'
        gate = ActionPolicy(service, sid)
        gate.decide(gate.list()[0]['id'], 'allow')
        result = await engine.run(service, None, '', session_id=sid, resume=True)
        assert result.finish_reason == 'completed'
        assert writes == ['saved']
        errors = [json.loads(row['message']['text']) for row in projects.sessions.snapshot(sid)['messages']
                  if row['message'].get('tool_call_id') == 'invalid']
        assert len(errors) == 1 and not errors[0]['ok']
    asyncio.run(run())


def test_restart_resolves_orphan_stopping_without_replaying_write(harness):
    service, projects, sid = harness
    sessions = projects.sessions
    task_id = projects.start_task(sid, 'Interrupted write')
    tid = sessions.start_turn(sid, 'simulated', 'test')
    call = ToolCall('old-write', 'mutate', {})
    sessions.append(sid, tid, 'write-group', Message('assistant', tool_calls=[call]))
    intent = sessions.intent(sid, tid, 'write-group', call, {})
    sessions.intent_status(intent, 'inflight_after_cancel')
    sessions.finish_turn(tid, 'cancelled', '', 1, 'test')
    sessions.request_stop(sid)
    with sessions.connect() as db:
        db.execute('UPDATE agent_intents SET owner_pid=99999999 WHERE intent_id=?', (intent,))
        db.execute("UPDATE tasks SET status='stopping' WHERE id=?", (task_id,))
        db.execute("INSERT INTO task_turns VALUES(?,?,?)", (tid, task_id, '{}'))
    SessionRuntime(service)
    snapshot = sessions.snapshot(sid)
    assert snapshot['session']['status'] == 'cancelled'
    assert snapshot['intents'][0]['status'] == 'unknown'
    assert projects.task(task_id)['status'] == 'cancelled'
    assert any(row['message'].get('tool_call_id') == 'old-write' for row in snapshot['messages'])


def test_background_command_restart_and_manual_continuation_keep_one_task(harness, monkeypatch, tmp_path):
    from cira.command_jobs import ProjectCommands

    service, projects, sid = harness
    command = shlex.join([sys.executable, '-c',
        'from pathlib import Path; import time; time.sleep(.3); '
        'p=Path("executions.txt"); p.write_text(p.read_text()+"done\\n" if p.exists() else "done\\n"); print("ready")'])
    provider = FakeProvider(replies=[
        ModelReply(Message('assistant', tool_calls=[ToolCall('work', 'run_command',
            {'job_id':'long-work', 'command':command, 'wait_seconds':0})]), finish_reason='tool_calls'),
        ModelReply(Message('assistant', 'The saved result is ready.')),
        ModelReply(Message('assistant', 'Continued from saved evidence.')),
    ])
    monkeypatch.setattr('cira.host.create_provider', lambda _: provider)

    async def run():
        runtime = SessionRuntime(service)
        receipt = runtime.submit(sid, 'Complete and review the long calculation')
        task_id = receipt['task_id']
        await runtime.running[sid]
        assert projects.task(task_id)['status'] == 'waiting_for_command'
        original = runtime.submissions.read(sid, receipt['request_id'])
        assert original['status'] == 'waiting_for_command'
        await runtime.close()
        jobs = ProjectCommands(service.settings, sid)
        assert jobs._load('long-work')['request']['timeout_seconds'] is None
        assert jobs.status('long-work', wait_seconds=3)['status'] == 'completed'
        jobs._update('long-work', next_check=0)

        restarted = SessionRuntime(service)
        await restarted._monitor_cycle()
        await restarted.running[sid]
        await restarted._monitor_cycle()
        assert len(provider.requests) == 2
        assert projects.session(sid)['active_task_id'] == task_id
        assert projects.task(task_id)['status'] == 'completed'
        finished = restarted.submissions.read(sid, receipt['request_id'])
        assert finished['status'] == 'completed' and finished['turn_id'] == original['turn_id']
        assert restarted.submit(sid, original['instruction'], request_id=receipt['request_id']) == finished
        assert 'ready' in '\n'.join(m.text for m in provider.requests[1][0])
        assert (tmp_path/'executions.txt').read_text() == 'done\n'
        with projects.sessions.connect() as db:
            assert db.execute('SELECT COUNT(*) FROM session_inbox WHERE consumed=1').fetchone()[0] == 1
            # A historical step-limited turn exposes the same manual continuation path.
            db.execute("UPDATE agent_turns SET finish_reason='step_limit' WHERE turn_id=(SELECT turn_id FROM agent_turns ORDER BY started DESC LIMIT 1)")
        assert restarted.submit(sid, resume=True)['task_id'] == task_id
        await restarted.running[sid]
        assert projects.task(task_id)['status'] == 'completed'
        assert (tmp_path/'executions.txt').read_text() == 'done\n'
        with projects.sessions.connect() as db:
            assert db.execute('SELECT COUNT(DISTINCT task_id) FROM task_turns').fetchone()[0] == 1
        await restarted.close()
    asyncio.run(run())
