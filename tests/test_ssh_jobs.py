"""Real local worker processes, simulated SSH transport/model; A100 checked separately."""
import asyncio
import json
from pathlib import Path
import sys
import time

import pytest

from cira.agent.engine import AgentEngine
from cira.agent.messages import Message, ModelReply, ToolCall, Usage
from cira.agent.provider import FakeProvider
from cira.agent.registry import research_registry
from cira.agent.session import SessionStore
from cira.config import Settings
from cira.experiments.service import ExperimentService
from cira.models import StudySpec
from cira.ssh_jobs import SSHJobs, tick
from cira.ssh_remote import handle

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(sys.platform == 'win32', reason='The remote worker fixture requires POSIX/bash; the client uses OpenSSH on Windows.')


@pytest.fixture
def service(tmp_path, monkeypatch):
    config = tmp_path / 'config.json'
    config.write_text(json.dumps({'workspace': str(tmp_path/'workspace'), 'data_root': str(tmp_path),
        'knowledge_root': str(ROOT/'knowledge'), 'model_context_tokens': 80000,
        'action_rules': [{'tool': 'ssh_run', 'decision': 'allow'}],
        'ssh_hosts': {'test': {'destination': 'test', 'workdir': str(tmp_path), 'max_seconds': 10}}}))
    # This fixture explicitly authorizes its simulated host commands.
    service = ExperimentService(Settings.load(config))
    service.store.create_study(StudySpec.model_validate_json((ROOT/'examples/fake-study.json').read_text()))
    def local_rpc(self, row, action, **options):
        return handle({**row['request'], 'job_dir': str(tmp_path/'remote'/row['uid']), 'action': action, **options})
    monkeypatch.setattr(SSHJobs, '_rpc', local_rpc)
    monkeypatch.setattr('cira.desktop.ensure_worker', lambda _: {'started': False})
    return service


def test_remote_worker_idempotency_paging_and_restart(service):
    jobs = SSHJobs(service.settings, 'fake-demo')
    command = "printf x >> count.txt; printf 'abcdef'"
    result = jobs.run('test', 'once', command, timeout_seconds=5)
    assert result['status'] == 'completed' and result['output'] == 'abcdef'
    restarted = SSHJobs(service.settings, 'fake-demo')
    assert restarted.run('test', 'once', command, timeout_seconds=5)['exit_code'] == 0
    assert (Path(service.settings.ssh_hosts['test'].workdir)/'count.txt').read_text() == 'x'
    assert restarted.status('once', offset=2, limit=2)['output'] == 'cd'
    with pytest.raises(ValueError, match='different parameters'):
        jobs.run('test', 'once', 'echo changed', timeout_seconds=5)


def test_gpu_lock_queues_without_dispatch_and_supports_cancel(service, tmp_path, monkeypatch):
    import fcntl
    from cira import ssh_remote
    # Isolate the server-wide path while using the actual worker/flock protocol.
    lock_path = tmp_path/'cira_gpu.lock'
    monkeypatch.setattr(ssh_remote, 'WORKER', ssh_remote.WORKER.replace('/tmp/cira_gpu.lock', str(lock_path)))
    service.settings.ssh_hosts['test'].max_concurrent = 2
    jobs = SSHJobs(service.settings, 'fake-demo')
    with lock_path.open('wb') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        sessions = SessionStore(service.settings.workspace)
        call = ToolCall('gpu', 'ssh_run', {'host':'test', 'job_id':'queued-gpu',
            'command':'echo x >> gpu-count.txt', 'gpu':True, 'timeout_seconds':8, 'wait_seconds':.4})
        provider = FakeProvider(replies=[ModelReply(Message('assistant', tool_calls=[call]), Usage(1,1), 'tool_calls')])
        registry = research_registry(service, 'fake-demo', sessions, 'research-fake-demo', read_only=False)
        turn = asyncio.run(AgentEngine(service.settings, sessions, registry, provider).run(service, 'fake-demo', 'Run GPU check'))
        assert turn.finish_reason == 'waiting_for_ssh' and turn.steps == 1 and '资源忙碌' in turn.text
        result = jobs.status('queued-gpu')
        assert result['status'] == 'resource_wait' and 'GPU resource busy' in result['reason']
        assert not (tmp_path/'gpu-count.txt').exists()
        # An unrelated CPU command is unaffected by the GPU lock.
        assert jobs.run('test', 'cpu', 'echo cpu', timeout_seconds=5)['status'] == 'completed'
        jobs.run('test', 'cancel-gpu', 'touch should-not-run', gpu=True, timeout_seconds=8, wait_seconds=.4)
        jobs.cancel('cancel-gpu')
        assert jobs.status('cancel-gpu', wait_seconds=2)['status'] == 'cancelled'
        assert not (tmp_path/'should-not-run').exists()
    assert jobs.status('queued-gpu', wait_seconds=3)['status'] == 'completed'
    restarted = SSHJobs(service.settings, 'fake-demo')
    assert restarted.run('test', 'queued-gpu', 'echo x >> gpu-count.txt', gpu=True, timeout_seconds=8)['status'] == 'completed'
    assert (tmp_path/'gpu-count.txt').read_text() == 'x\n'


def test_remote_cancel_timeout_and_terminal_handoff(service, monkeypatch):
    jobs = SSHJobs(service.settings, 'fake-demo')
    assert jobs.run('test', 'cancel-me', 'sleep 5', timeout_seconds=8, wait_seconds=0)['status'] == 'running'
    jobs.cancel('cancel-me')
    assert jobs.status('cancel-me', wait_seconds=3)['status'] == 'cancelled'
    assert jobs.run('test', 'deadline', 'sleep 5', timeout_seconds=1, wait_seconds=3)['status'] == 'timed_out'
    sessions = SessionStore(service.settings.workspace); sessions.ensure('research-fake-demo', 'fake-demo')
    service.settings.api_enabled = True
    jobs._update('deadline', delivered=False, auto_resume=True, next_check=0)
    launched=[]
    monkeypatch.setattr('cira.desktop_actions.launch', lambda *a, **kw: launched.append(kw['action_id']))
    tick(service, time.time())
    tick(service, time.time()+60)
    assert len(launched) == 1
    receipts=[json.loads(r['message'].text.split('\n',1)[1]) for r in sessions.view('research-fake-demo')[1]]
    assert sum(r.get('result',{}).get('job_id')=='deadline' for r in receipts)==1


def test_project_ssh_completion_returns_to_owning_task_once(service, tmp_path):
    from cira.projects import Projects
    projects = Projects(service.settings)
    project = projects.open(str(tmp_path), trusted=True)
    sid = projects.create_session(project['id'])['id']
    task_id = projects.start_task(sid, 'Run and review the remote calculation')
    tid = projects.sessions.start_turn(sid, 'fixture-api', 'fixture')
    with projects.sessions.connect() as db:
        db.execute('INSERT INTO task_turns VALUES(?,?,?)', (tid, task_id, '{}'))
    jobs = SSHJobs(service.settings, 'fake-demo', sid)
    jobs.run('test', 'task-ssh', 'sleep 0.3; echo ready', wait_seconds=0)
    assert jobs._load('task-ssh')['task_id'] == task_id
    projects.sessions.finish_turn(tid, 'waiting_for_ssh', '', 1, 'fixture')
    assert jobs.status('task-ssh', wait_seconds=2)['status'] == 'completed'
    jobs._update('task-ssh', next_check=0)
    tick(service, time.time())
    tick(service, time.time()+60)
    with projects.sessions.connect() as db:
        receipts = db.execute('SELECT * FROM session_inbox WHERE session_id=?', (sid,)).fetchall()
    assert len(receipts) == 1
    assert receipts[0]['task_id'] == task_id and receipts[0]['kind'] == 'ssh.completed'
    assert receipts[0]['consumed'] == 0
    jobs.read_status('task-ssh')
    with projects.sessions.connect() as db:
        assert db.execute('SELECT consumed FROM session_inbox WHERE id=?', (receipts[0]['id'],)).fetchone()[0] == 2


def test_engine_uses_ssh_result_to_choose_next_command(service):
    sessions = SessionStore(service.settings.workspace)
    sid='research-fake-demo'
    registry = research_registry(service,'fake-demo',sessions,sid,ssh_commands=True)
    assert not registry.snapshot()['ssh_run'].read_only
    assert 'submit_experiment' not in registry.snapshot()
    from cira.tools import ResearchMCPServer
    assert 'ssh_run' in ResearchMCPServer(service.settings,'fake-demo').registry.snapshot()
    assert 'ssh_run' not in research_registry(service,'fake-demo',sessions,sid,read_only=True).snapshot()
    class Model(FakeProvider):
        async def complete(self, messages, tools, **kwargs):
            outputs=[json.loads(m.text)['value'] for m in messages if m.role=='tool']
            if not outputs:
                call=ToolCall('inspect','ssh_run',{'host':'test','job_id':'inspect','command':"printf 'cpu-ready'",'timeout_seconds':5})
            elif len(outputs)==1:
                assert outputs[0]['output']=='cpu-ready'
                call=ToolCall('calculate','ssh_run',{'host':'test','job_id':'calculate','command':"printf 'sum=10'",'timeout_seconds':5})
            else:
                assert outputs[1]['output']=='sum=10'
                return ModelReply(Message('assistant','Remote evidence confirms sum=10.'),Usage(1,1))
            return ModelReply(Message('assistant',tool_calls=[call]),Usage(1,1),'tool_calls')
    result=asyncio.run(AgentEngine(service.settings,sessions,registry,Model()).run(service,'fake-demo','Inspect and calculate remotely'))
    assert result.finish_reason=='completed' and result.steps==3
    assert len(SSHJobs(service.settings,'fake-demo').summary())==2


def test_long_ssh_turn_hands_off_without_polling_model(service, monkeypatch):
    sessions=SessionStore(service.settings.workspace);sid='research-fake-demo'
    provider=FakeProvider(replies=[ModelReply(Message('assistant',tool_calls=[ToolCall('slow','ssh_run',
        {'host':'test','job_id':'slow','command':'sleep 0.5; echo ready','timeout_seconds':5,'wait_seconds':0})]),Usage(1,1),'tool_calls')])
    provider.provider='api-fixture'
    registry=research_registry(service,'fake-demo',sessions,sid,read_only=False)
    result=asyncio.run(AgentEngine(service.settings,sessions,registry,provider).run(service,'fake-demo','Run and continue'))
    assert result.finish_reason=='waiting_for_ssh' and result.steps==1
    jobs=SSHJobs(service.settings,'fake-demo')
    assert jobs.status('slow',wait_seconds=3)['output']=='ready\n'
    jobs._update('slow',next_check=0)
    service.settings.api_enabled=True
    launched=[]
    monkeypatch.setattr('cira.desktop_actions.launch',lambda *a,**kw:launched.append(kw['action_id']))
    with sessions.turn_gate(sid):
        tick(service,time.time())  # No receipt interleaves with an active model turn.
        assert not launched
    tick(service,time.time()+60)
    tick(service,time.time()+120)
    assert len(launched)==1


def test_historical_ssh_command_requires_and_resumes_real_action_approval(service):
    from cira.action_policy import ActionPolicy

    service.settings.action_rules = []
    sid = 'research-fake-demo'
    sessions = SessionStore(service.settings.workspace)
    registry = research_registry(service, 'fake-demo', sessions, sid, ssh_commands=True)
    provider = FakeProvider(replies=[
        ModelReply(Message('assistant', tool_calls=[ToolCall('approved-command', 'ssh_run', {
            'host': 'test', 'job_id': 'after-approval', 'command': 'printf authorized', 'timeout_seconds': 5,
        })]), Usage(1, 1), 'tool_calls'),
        ModelReply(Message('assistant', 'Command finished after approval.'), Usage(1, 1)),
    ])
    engine = AgentEngine(service.settings, sessions, registry, provider)
    first = asyncio.run(engine.run(service, 'fake-demo', 'Run the command'))
    assert first.finish_reason == 'waiting_approval'
    jobs = SSHJobs(service.settings, 'fake-demo')
    assert not jobs.summary()
    gate = ActionPolicy(service, sid)
    gate.decide(gate.list()[0]['id'], 'allow')
    final = asyncio.run(engine.run(service, 'fake-demo', '', session_id=sid, resume=True))
    assert final.turn_id == first.turn_id and final.finish_reason == 'completed'
    assert jobs.status('after-approval')['output'] == 'authorized'


def test_log_byte_cursor_preserves_split_utf8(tmp_path):
    from cira.ssh_remote import status

    (tmp_path / "result.json").write_text('{"status":"completed"}', encoding="utf-8")
    message = "完成第 3 步 🚀"
    (tmp_path / "output.log").write_bytes(message.encode("utf-8"))
    offset, pages = 0, []
    while True:
        page = status(tmp_path, {"offset": offset, "limit": 1})
        pages.append(page["output"])
        assert page["next_offset"] > offset
        offset = page["next_offset"]
        if not page["has_more"]:
            break
    assert "".join(pages) == message
