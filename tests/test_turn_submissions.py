"""Reception survives pre-turn rejection, response loss, restart and duplicate POST."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import socket
import threading
import time

import httpx
import pytest

from cira.agent.messages import Message, ModelReply, Usage
from cira.agent.provider import FakeProvider
from cira.config import Settings
from cira.experiments.service import ExperimentService
from cira.projects import Projects
from cira.session_runtime import SessionRuntime
from cira.agent.session import SessionBusy


@pytest.fixture
def runtime(tmp_path):
    settings=Settings(workspace=tmp_path/'state',data_root=tmp_path/'data',knowledge_root=tmp_path/'knowledge',project_roots=[tmp_path])
    projects=Projects(settings)
    sid=projects.create_session(projects.open(str(tmp_path),trusted=True)['id'])['id']
    return SessionRuntime(ExperimentService(settings)),sid


@pytest.mark.parametrize('error',[PermissionError('Study data is not approved for this model endpoint'),SessionBusy('Another worker holds session')])
def test_rejected_before_turn_remains_visible_and_duplicate_does_not_run_again(runtime,monkeypatch,error):
    runtime,sid=runtime
    count=[]
    def reject(*args):
        count.append(1)
        raise error
    monkeypatch.setattr('cira.session_runtime.session_settings',reject)
    async def scenario():
        receipt=runtime.submit(sid,'Preserve this request',request_id='client-1')
        assert receipt['durable'] and receipt['instruction']=='Preserve this request'
        await runtime.running[sid]
        saved=runtime.submissions.read(sid,'client-1')
        assert saved['status']=='failed' and saved['error']==str(error)
        assert runtime.projects.task(saved['task_id'])['status']=='error'
        assert runtime.submit(sid,'Preserve this request',request_id='client-1')==saved
        assert len(count)==1
        with pytest.raises(ValueError,match='different content'):
            runtime.submit(sid,'Different request',request_id='client-1')
        with runtime.projects.sessions.connect() as db:
            assert db.execute('SELECT COUNT(*) FROM tasks').fetchone()[0]==1
            assert db.execute('SELECT COUNT(*) FROM agent_messages').fetchone()[0]==0
    asyncio.run(scenario())
    restarted=SessionRuntime(runtime.service)
    assert restarted.submissions.read(sid,'client-1')['instruction']=='Preserve this request'


def test_crash_after_accept_never_automatically_resubmits(runtime):
    runtime,sid=runtime
    runtime.submissions.accept(sid,'before-crash',{'instruction':'saved','resume':False,'attachment_ids':[]})
    restarted=SessionRuntime(runtime.service)
    receipt=restarted.submissions.read(sid,'before-crash')
    assert receipt['status']=='interrupted'
    assert restarted.running=={}


def test_restart_repairs_receipt_when_an_older_version_saved_the_turn_first(runtime):
    runtime, sid = runtime
    sessions = runtime.projects.sessions
    runtime.submissions.accept(sid, "saved-turn", {"instruction": "saved", "resume": False})
    tid = sessions.start_turn(sid, "simulated", "test")
    runtime.submissions.update(sid, "saved-turn", "running", turn_id=tid)
    sessions.finish_turn(tid, "completed", "saved response", 1, "test")
    assert runtime.submissions.read(sid, "saved-turn")["status"] == "running"

    restarted = SessionRuntime(runtime.service)

    assert restarted.submissions.read(sid, "saved-turn")["status"] == "completed"
    assert not restarted.running


def test_receipt_lookup_is_independent_of_broken_model_settings(runtime,monkeypatch):
    from starlette.applications import Starlette
    from starlette.testclient import TestClient
    from cira.sessions_api import routes
    runtime,sid=runtime
    runtime.submissions.accept(sid,'lost-response',{'instruction':'saved','resume':False,'attachment_ids':[]})
    monkeypatch.setattr('cira.sessions_api.session_settings',lambda *_: (_ for _ in ()).throw(ValueError('missing profile')))
    with TestClient(Starlette(routes=routes(runtime.service,runtime))) as client:
        receipt=client.get(f'/api/sessions/{sid}/submissions/lost-response').json()['submission']
        assert receipt['durable'] and receipt['instruction']=='saved'
        assert client.get(f'/api/sessions/{sid}/submissions/absent').json()=={'submission':None}


def test_additive_migration_backs_up_existing_workspace(runtime):
    from cira.schema import initialize
    runtime,sid=runtime
    path=runtime.service.settings.workspace/'research.sqlite3'
    with runtime.projects.sessions.connect() as db:
        db.execute('DROP TABLE turn_submissions')
        db.execute('DELETE FROM schema_migrations WHERE version>=6')
    with runtime.projects.sessions.connect() as db:
        initialize(db,path)
        assert db.execute('SELECT id FROM sessions WHERE id=?',(sid,)).fetchone()
        assert db.execute('SELECT COUNT(*) FROM turn_submissions').fetchone()[0]==0
    assert (path.parent/'backups/before-turn-submissions-v6.sqlite3').is_file()


@pytest.mark.parametrize("changed", [
    {"instruction": "other"},
    {"resume": True},
    {"attachment_ids": ["new-attachment"]},
])
def test_identity_includes_complete_payload(runtime, changed):
    runtime, sid = runtime
    body = {"instruction": "same text", "resume": False, "attachment_ids": ["old-attachment"]}
    _, saved = runtime.submissions.accept(sid, "complete-payload", body)
    with pytest.raises(ValueError, match="different content"):
        runtime.submissions.accept(sid, "complete-payload", {**body, **changed})
    assert runtime.submissions.read(sid, "complete-payload") == saved


@pytest.mark.parametrize("request_id", ["", "a/b", "id with spaces", "x" * 101, 42])
def test_invalid_identity_never_creates_receipt(runtime, request_id):
    runtime, sid = runtime
    with pytest.raises(ValueError, match="Invalid submission request_id"):
        runtime.submit(sid, "Do not run", request_id=request_id)
    assert runtime.submissions.list(sid) == []


def test_attachment_preparation_failure_keeps_original_payload(runtime, monkeypatch):
    runtime, sid = runtime

    def reject(*_):
        raise ValueError("Missing model profile")

    monkeypatch.setattr("cira.session_runtime.session_settings", reject)
    with pytest.raises(ValueError, match="Missing model profile"):
        runtime.submit(sid, "Analyze this", attachment_ids=["source-data"], request_id="attachments")
    saved = runtime.submissions.read(sid, "attachments")
    assert saved["status"] == "failed"
    assert saved["instruction"] == "Analyze this"
    assert saved["attachment_ids"] == ["source-data"]
    assert saved["task_id"] is None
    assert runtime.submit(sid, "Analyze this", attachment_ids=["source-data"], request_id="attachments") == saved


def test_concurrent_duplicate_acceptance_inserts_once(runtime):
    runtime, sid = runtime
    body = {"instruction": "One operation", "resume": False, "attachment_ids": []}
    barrier = threading.Barrier(4)

    def accept(_):
        barrier.wait()
        return runtime.submissions.accept(sid, "concurrent", body)

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(accept, range(4)))
    assert sum(inserted for inserted, _ in results) == 1
    assert all(saved == results[0][1] for _, saved in results)
    assert len(runtime.submissions.list(sid)) == 1


def test_list_loads_recent_receipts_with_one_query(runtime, monkeypatch):
    runtime, sid = runtime
    for number in range(105):
        runtime.submissions.accept(sid, f"r-{number}", {
            "instruction": str(number), "resume": False, "attachment_ids": [],
        })
    statements = []
    connect = runtime.projects.sessions.connect

    @contextmanager
    def traced_connection():
        with connect() as db:
            db.set_trace_callback(statements.append)
            yield db

    monkeypatch.setattr(runtime.projects.sessions, "connect", traced_connection)
    saved = runtime.submissions.list(sid)
    assert [receipt["instruction"] for receipt in saved] == [str(n) for n in range(5, 105)]
    assert len([sql for sql in statements if sql.startswith("SELECT")]) == 1


def test_recovery_does_not_interrupt_live_owner(runtime):
    runtime, sid = runtime
    runtime.submissions.accept(sid, "live-owner", {
        "instruction": "Still running", "resume": False, "attachment_ids": [],
    })
    runtime.submissions.update(sid, "live-owner", "running")
    with runtime.projects.sessions.turn_gate(sid):
        restarted = SessionRuntime(runtime.service)
        assert restarted.submissions.read(sid, "live-owner")["status"] == "running"
    restarted = SessionRuntime(runtime.service)
    assert restarted.submissions.read(sid, "live-owner")["status"] == "interrupted"
    assert not restarted.running


def test_cancel_before_coroutine_start_persists_receipt(runtime):
    runtime, sid = runtime

    async def scenario():
        runtime.submit(sid, "Never started", request_id="cancel-immediately")
        await runtime.cancel(sid)
        assert runtime.submissions.read(sid, "cancel-immediately")["status"] == "cancelled"
        assert not runtime.projects.sessions.snapshot(sid)["turns"]
        await runtime.close()

    asyncio.run(scenario())


def test_delayed_http_post_after_retry_starts_one_turn(runtime, monkeypatch):
    """An empty GET cannot invalidate the ID of a POST not yet accepted."""
    from starlette.applications import Starlette
    from cira.sessions_api import routes
    import uvicorn

    runtime, sid = runtime
    provider = FakeProvider(replies=[ModelReply(Message("assistant", "Done"), Usage(1, 1))])
    monkeypatch.setattr("cira.host.create_provider", lambda _: provider)

    async def no_title(*_):
        pass

    monkeypatch.setattr(runtime, "_title", no_title)
    reached, release, finished = threading.Event(), threading.Event(), threading.Event()
    application = Starlette(routes=routes(runtime.service, runtime))

    async def delayed_app(scope, receive, send):
        if scope["type"] == "http" and (b"x-delay-accept", b"yes") in scope["headers"]:
            reached.set()
            await asyncio.to_thread(release.wait, 5)
            try:
                await application(scope, receive, send)
            finally:
                finished.set()
        else:
            await application(scope, receive, send)

    server = uvicorn.Server(uvicorn.Config(delayed_app, log_level="error", lifespan="off"))
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 5
            while not server.started and thread.is_alive() and time.monotonic() < deadline:
                time.sleep(.01)
            assert server.started
            body = {"instruction": "长输入" * 8192, "resume": False, "attachment_ids": [], "request_id": "late-http"}
            headers = {"X-Research-Client": "desktop"}
            base_url = f"http://127.0.0.1:{port}/api/sessions/{sid}"
            with httpx.Client(timeout=5, trust_env=False) as client, ThreadPoolExecutor(max_workers=1) as pool:
                first = pool.submit(client.post, base_url + "/turns", json=body,
                                    headers={**headers, "X-Delay-Accept": "yes"})
                try:
                    assert reached.wait(3)
                    assert client.get(base_url + "/submissions/late-http").json() == {"submission": None}
                    retried = client.post(base_url + "/turns", json=body, headers=headers)
                    assert retried.status_code == 202
                    assert retried.json()["durable"]
                finally:
                    release.set()
                delayed = first.result(5)
                assert delayed.status_code == 202
                assert delayed.json()["request_id"] == retried.json()["request_id"]
                assert delayed.json()["task_id"] == retried.json()["task_id"]
                assert finished.wait(3)
            deadline = time.monotonic() + 5
            while runtime.submissions.read(sid, "late-http")["status"] != "completed" and time.monotonic() < deadline:
                time.sleep(.01)
            saved = runtime.submissions.read(sid, "late-http")
            assert saved["instruction"] == body["instruction"]
            assert saved["status"] == "completed"
            with runtime.projects.sessions.connect() as db:
                assert db.execute("SELECT COUNT(*) FROM turn_submissions").fetchone()[0] == 1
                assert db.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 1
                assert db.execute("SELECT COUNT(*) FROM agent_turns").fetchone()[0] == 1
        finally:
            release.set()
            server.should_exit = True
            thread.join(5)
            assert not thread.is_alive()


def test_original_receipt_follows_the_resumed_turn(runtime):
    runtime, sid = runtime
    sessions = runtime.projects.sessions
    tid = sessions.start_turn(sid, 'simulated', 'test')
    runtime.submissions.accept(sid, 'original', {'instruction':'save','resume':False,'attachment_ids':[]})
    runtime.submissions.update(sid, 'original', 'waiting_approval', turn_id=tid)
    with sessions.connect() as db:
        db.execute("UPDATE agent_turns SET finish_reason='completed' WHERE turn_id=?", (tid,))
    assert runtime.submissions.read(sid, 'original')['status'] == 'completed'
    assert runtime.submissions.list(sid)[0]['status'] == 'completed'


@pytest.mark.parametrize("kind,waiting", [("ssh.completed", "waiting_for_ssh"), ("workflow.completed", "waiting_for_experiment")])
def test_background_receipt_follows_automatic_wakeup(runtime, monkeypatch, kind, waiting):
    from cira.scientific_store import Records
    from cira.task_reports import build

    runtime, sid = runtime
    task_id = runtime.projects.start_task(sid, "Run the experiment")
    runtime.submissions.accept(sid, "background", {"instruction": "Run the experiment", "resume": False, "attachment_ids": []})
    runtime.submissions.update(sid, "background", waiting, task_id=task_id)
    build(runtime.service, task_id, status=waiting)
    if kind == "workflow.completed":
        Records(runtime.service.settings).put("workflow", "test-flow", {"visibility": "synthetic_public", "status": "completed"})
    with runtime.projects.sessions.connect() as db:
        db.execute(
            "INSERT INTO session_inbox(id,session_id,task_id,kind,body,created) VALUES(?,?,?,?,?,?)",
            ("finished", sid, task_id, kind, '{"workflow_id":"test-flow"}' if kind == "workflow.completed" else '{}', time.time()),
        )
    runtime.projects.start_task(sid, "Another task in the same chat")
    assert runtime.submissions.read(sid, "background")["status"] == waiting
    provider = FakeProvider(replies=[ModelReply(Message("assistant", "Result reviewed."))])
    monkeypatch.setattr("cira.host.create_provider", lambda _: provider)

    async def run():
        await runtime._monitor_cycle()
        await runtime.running[sid]
        assert runtime.submissions.list(sid)[0]["status"] == "completed"
        await runtime.close()

    asyncio.run(run())
