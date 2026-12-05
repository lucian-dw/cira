"""RC3 seams: ownership, approval recovery, working windows and study accounting."""

import asyncio
import json
import os
from pathlib import Path
import pytest
from cira.config import Settings
from cira.experiments.service import ExperimentService
from cira.projects import Projects
from cira.action_policy import ActionPolicy
from cira.agent.engine import AgentEngine
from cira.agent.messages import Message, ModelReply, ToolCall, Usage
from cira.agent.provider import FakeProvider
from cira.agent.workspace_tools import workspace_registry


@pytest.fixture
def setup(tmp_path):
    settings = Settings(
        workspace=tmp_path / "state",
        data_root=tmp_path / "data",
        knowledge_root=tmp_path / "knowledge",
        model_context_tokens=131072,
        model_output_tokens=1024,
    )
    return ExperimentService(settings), Projects(settings)


def test_old_api_caps_are_ignored_but_context_settings_survive(setup):
    from cira.project_models import SessionSettings

    service, _ = setup
    restored = Settings.model_validate({**service.settings.model_dump(),
        "model_budget_currency": "0.001", "model_turn_budget_currency": "0.001",
        "model_max_requests": 1, "model_max_tokens": 1})
    session = SessionSettings.model_validate({"monetary_budget": "0.001",
        "turn_monetary_budget": "0.001", "max_requests": 1, "max_tokens": 1,
        "working_window_tokens": 65536})
    assert "model_budget_currency" not in restored.model_dump()
    assert "model_max_requests" not in restored.model_dump()
    assert "monetary_budget" not in session.model_dump()
    assert session.working_window_tokens == 65536


def test_cancel_waiting_command_and_live_model_then_send_again(setup, tmp_path, monkeypatch):
    from cira.session_runtime import SessionRuntime
    from cira.command_jobs import ProjectCommands, collect
    from cira.agent.messages import StreamEvent
    service, projects = setup
    root = tmp_path/'cancel-project'
    root.mkdir()
    project = projects.open(str(root), trusted=True)
    sid = projects.create_session(project['id'])['id']
    projects.set_permission(sid, 'full_access', confirmed=True)
    provider = FakeProvider(replies=[
        ModelReply(Message('assistant', tool_calls=[ToolCall('slow', 'run_command',
            {'job_id':'slow', 'command':'ping -n 30 127.0.0.1 >NUL' if os.name == 'nt' else 'sleep 30', 'wait_seconds':0})]), Usage(1,1), 'tool_calls'),
        ModelReply(Message('assistant', 'New task completed'), Usage(1,1))])
    monkeypatch.setattr('cira.host.create_provider', lambda _: provider)
    async def run():
        runtime = SessionRuntime(service)
        runtime.submit(sid, 'Run a long command')
        await runtime.running[sid]
        task_id = projects.session(sid)['active_task_id']
        assert projects.task(task_id)['status'] == 'waiting_for_command'
        assert (await runtime.cancel(sid))['status'] == 'cancelled'
        await asyncio.gather(*list(runtime.background))
        assert projects.task(task_id)['status'] == 'cancelled'
        assert projects.sessions.snapshot(sid)['turns'][0]['finish_reason'] == 'cancelled'
        jobs = ProjectCommands(service.settings, sid)
        assert jobs.status('slow', wait_seconds=3)['status'] == 'cancelled'
        collect(service)
        monitor = asyncio.create_task(runtime.monitor())
        await asyncio.sleep(.1)
        with projects.sessions.connect() as db:
            assert db.execute('SELECT COUNT(*) FROM session_inbox WHERE consumed=0').fetchone()[0] == 0
        runtime.submit(sid, 'Start again')
        await runtime.running[sid]
        assert projects.sessions.snapshot(sid)['turns'][0]['finish_reason'] == 'completed'

        ready = asyncio.Event()
        class Waiting:
            provider, model = 'simulated', 'cancel-live'
            async def stream(self, *args, **kwargs):
                yield StreamEvent('text_delta', delta='Partial answer')
                ready.set()
                await asyncio.Event().wait()
        monkeypatch.setattr('cira.host.create_provider', lambda _: Waiting())
        runtime.submit(sid, 'Keep thinking')
        await asyncio.wait_for(ready.wait(), 2)
        await asyncio.wait_for(runtime.cancel(sid), 2)
        assert projects.sessions.snapshot(sid)['turns'][0]['finish_reason'] == 'cancelled'
        monitor.cancel()
        await asyncio.gather(monitor, return_exceptions=True)
        await runtime.close()
    asyncio.run(run())


def test_navigation_pin_archive_remove_and_reopen_preserve_evidence(setup, tmp_path, monkeypatch):
    from starlette.testclient import TestClient
    from cira.desktop import create_app
    from cira import folder_picker

    service, projects = setup
    service.settings.project_roots = [tmp_path]
    root = tmp_path / "project"
    root.mkdir()
    source = root / "research.py"
    source.write_text("print('keep original')\n")
    p = projects.open(str(root), trusted=True)
    a, b = [projects.create_session(p["id"]) for _ in range(2)]
    projects.sessions.append(b["id"], None, "note", Message("user", "Retain experiment evidence"))
    shown = []
    monkeypatch.setattr(folder_picker, "show_folder", shown.append)
    headers = {"X-Research-Client": "desktop"}
    with TestClient(create_app(service.settings), base_url="http://localhost") as client:
        assert client.patch("/api/sessions/" + a["id"], json={"pinned": True}, headers=headers).status_code == 200
        restored = Projects(service.settings)
        assert restored.list_sessions(p["id"])[0]["id"] == a["id"]
        assert client.post(f'/api/projects/{p["id"]}/reveal', json={}, headers=headers).json()["opened"]
        assert shown == [str(root)]
        assert client.post(f'/api/projects/{p["id"]}/archive-sessions', json={}, headers=headers).status_code == 200
        assert len(restored.list_sessions(p["id"], archived=True)) == 2
        assert client.request("DELETE", "/api/sessions/" + b["id"], json={}, headers=headers).status_code == 200
        assert client.get("/api/sessions/" + b["id"]).status_code == 404
        assert [s["id"] for s in restored.list_sessions(p["id"], archived=True)] == [a["id"]]
        assert client.request("DELETE", "/api/projects/" + p["id"], json={}, headers=headers).status_code == 200
        assert client.get("/api/projects").json() == []
        reopened = client.post("/api/projects/open", json={"root_uri": str(root), "trusted": True}, headers=headers).json()
        assert reopened["id"] == p["id"]
    assert source.read_text() == "print('keep original')\n"
    assert projects.sessions.snapshot(b["id"])["messages"][0]["message"]["text"] == "Retain experiment evidence"


def test_rebinding_project_folder_resets_execution_grants(setup, tmp_path):
    _, projects = setup
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    p = projects.open(str(a), trusted=True)
    session = projects.create_session(p["id"])
    projects.set_permission(session["id"], "full_access", confirmed=True)
    revision = projects.project(p["id"]).trust_revision
    updated = projects.update(p["id"], {"root_uri": str(b), "name": "Renamed"})
    assert updated["root_uri"] == str(b) and updated["name"] == "Renamed"
    assert updated["trust_revision"] == revision + 1 and not updated["grants"]
    assert projects.session(session["id"])["settings"]["permission_mode"] == "ask_me"


def test_empty_sessions_roots_and_independent_settings(setup, tmp_path):
    service, projects = setup
    a = tmp_path / "a" / "same"
    b = tmp_path / "b" / "same"
    a.mkdir(parents=True)
    b.mkdir(parents=True)
    pa = projects.open(str(a), trusted=True)
    pb = projects.open(str(b), trusted=True)
    assert pa["id"] != pb["id"]
    sa = projects.create_session(pa["id"])
    sb = projects.create_session(pb["id"])
    assert sa["settings"]["permission_mode"] == "ask_me" and not service.store.studies()
    projects.set_settings(sa["id"], {"working_window_tokens": 65536})
    assert projects.session(sb["id"])["settings"]["working_window_tokens"] == 262144
    (a / "escape").symlink_to(b, target_is_directory=True)
    from cira.agent.workspace_tools import Workspace

    with pytest.raises(PermissionError):
        Workspace(service.settings, sa["id"]).operation(
            "read", {"path": "escape/secret.txt"}
        )
    with projects.sessions.connect() as db:
        assert (
            db.execute(
                "SELECT study_id FROM agent_sessions WHERE session_id=?", (sa["id"],)
            ).fetchone()[0]
            is None
        )


def test_approval_restart_rechecks_file_and_executes_original_call_once(
    setup, tmp_path
):
    service, projects = setup
    root = tmp_path / "project"
    root.mkdir()
    file = root / "solver.py"
    file.write_text("x = 1\n")
    project = projects.open(str(root), trusted=True)
    session = projects.create_session(project["id"], settings={"work_mode": "act"})
    sid = session["id"]
    task = projects.start_task(sid, "Change x to 2 and preserve user edits")
    old = projects.sessions.start_turn(sid, "simulated", "fixture")
    projects.sessions.append(
        sid,
        old,
        old + "-step-0",
        Message("assistant", tool_calls=[ToolCall("patch-1", "other_tool", {})]),
    )
    projects.sessions.append(
        sid,
        old,
        old + "-step-0",
        Message("tool", '{"ok":true}', tool_call_id="patch-1"),
    )
    projects.sessions.finish_turn(
        old, "completed", "Earlier independent turn", 1, "fixture"
    )
    provider = FakeProvider(
        replies=[
            ModelReply(
                Message(
                    "assistant",
                    tool_calls=[
                        ToolCall(
                            "patch-1",
                            "edit_file",
                            {
                                "path": "solver.py",
                                "old_text": "x = 1",
                                "new_text": "x = 2",
                            },
                        )
                    ],
                ),
                Usage(1, 1),
                "tool_calls",
            ),
            ModelReply(
                Message("assistant", "Changed and checked the patch."), Usage(1, 1)
            ),
        ]
    )

    def engine():
        return AgentEngine(
            service.settings,
            projects.sessions,
            workspace_registry(service, sid),
            provider,
        )

    first = asyncio.run(engine().run(service, None, "Change x", session_id=sid))
    assert first.finish_reason == "waiting_approval" and file.read_text() == "x = 1\n"
    gate = ActionPolicy(service, sid)
    aid = gate.list()[0]["id"]
    file.write_text("x = 1\nuser_change = True\n")
    gate.decide(aid, "allow")
    second = asyncio.run(engine().run(service, None, "", session_id=sid, resume=True))
    assert (
        second.finish_reason == "waiting_approval"
        and gate.get(aid)["status"] == "awaiting_user"
    )
    gate.decide(aid, "allow")
    final = asyncio.run(engine().run(service, None, "", session_id=sid, resume=True))
    assert final.turn_id == first.turn_id and final.finish_reason == "completed"
    assert file.read_text() == "x = 2\nuser_change = True\n"
    with projects.sessions.connect() as db:
        assert (
            db.execute(
                "SELECT COUNT(*) FROM agent_intents WHERE session_id=?", (sid,)
            ).fetchone()[0]
            == 1
        )
    from cira.task_reports import changes

    diff = changes(service.settings, task)[0]
    assert (
        "-x = 1" in diff["patch"]
        and "+x = 2" in diff["patch"]
        and "+user_change" not in diff["patch"]
    )


def test_window_profiles_and_effort_mapping(setup):
    service, _ = setup
    from cira.agent.window_policy import WindowPolicy
    from cira.agent.provider_capabilities import profile

    for size in (65536, 131072, 262144):
        limits = WindowPolicy(
            working_window_tokens=size, provider_context_limit=1048576
        ).limits()
        assert limits["input_limit"] == size - 16384 - 4096
    settings = service.settings.model_copy(
        update={
            "base_url": "https://api.deepseek.com",
            "model": "deepseek-flash",
            "api_format": "openai-responses",
        }
    )
    caps = profile(settings, requested_effort="medium")
    assert caps["requested_effort"] == "medium" and caps["effective_effort"] == "high"


def test_retired_study_cap_does_not_block_shared_study_accounting(setup, tmp_path):
    service, projects = setup
    from cira.models import StudySpec
    from cira.policy import approve, current_approval
    from cira.provenance import save_contract
    from cira.benchmarks import study_contract

    root = tmp_path / "project"
    root.mkdir()
    p = projects.open(str(root), trusted=True)
    spec = StudySpec.model_validate_json(
        (Path(__file__).resolve().parents[1] / "examples/fake-study.json").read_text()
    )
    service.store.create_study(spec)
    save_contract(
        service.store, study_contract(spec, service.settings, "fixture", "reproduce")
    )
    approve(
        service.store,
        spec.study_id,
        {
            "actor": "user",
            "contract_revision": 1,
            "model_budget": {"requests": 1, "tokens": 100000},
        },
    )
    a = projects.create_session(p["id"])["id"]
    b = projects.create_session(p["id"])["id"]
    projects.bind_study(a, spec.study_id)
    projects.bind_study(b, spec.study_id)
    settings = service.settings.model_copy(
        update={"active_study_id": spec.study_id}
    )
    ta = projects.sessions.start_turn(a, "openai", "fixture")
    tb = projects.sessions.start_turn(b, "openai", "fixture")
    rid = projects.sessions.reserve_request(a, ta, 100, settings)
    projects.sessions.settle_request(rid, Usage(10, 2), {})
    second = projects.sessions.reserve_request(b, tb, 100, settings)
    projects.sessions.settle_request(second, Usage(10, 2), {})
    assert projects.sessions.budget(b, settings)["spent_tokens"] == 12
    with projects.sessions.connect() as db:
        assert [row[0] for row in db.execute("SELECT study_id FROM agent_requests")] == [spec.study_id] * 2
    assert "model_budget" not in current_approval(service.store, spec.study_id).model_dump()


@pytest.mark.parametrize("review_reply", ["invalid-json", "timeout", "insufficient"])
def test_independent_reviewer_failure_never_dispatches(
    setup, tmp_path, monkeypatch, review_reply
):
    service, projects = setup
    root = tmp_path / "review"
    root.mkdir()
    p = projects.open(str(root), trusted=True, grants={"auto_review": True})
    s = projects.create_session(
        p["id"], settings={"work_mode": "act", "permission_mode": "auto_review"}
    )
    sid = s["id"]
    projects.start_task(sid, "Inspect the project, no granted execution")
    class Reviewer:
        provider = "fixture"
        model = "fixture"
        native_schema = True
        scope = {}

        async def complete(self, *args, **kwargs):
            if review_reply == "timeout":
                raise TimeoutError("bounded reviewer timeout")
            return ModelReply(
                Message(
                    "assistant",
                    "not json"
                    if review_reply == "invalid-json"
                    else json.dumps(
                        {
                            "decision": "ask",
                            "risk": "R2",
                            "reason": "Missing authorization",
                            "facts_needed": ["User approval"],
                        }
                    ),
                ),
                Usage(4, 2),
            )

    monkeypatch.setattr(
        "cira.agent.provider.create_provider", lambda _: Reviewer()
    )
    gate = ActionPolicy(service, sid)
    tid = projects.sessions.start_turn(sid, "simulated", "fixture")
    tool = workspace_registry(service, sid).snapshot()["run_command"]
    args = tool.prepare({"job_id": "review", "command": 'python3 -c "print(1)"'})
    permit = asyncio.run(
        gate.authorize(
            {
                "call": ToolCall("review-call", "run_command", args),
                "args": args,
                "intent": "review-intent",
                "spec": tool,
            },
            tid,
        )
    )
    assert permit["status"] == "ask"
    assert not (
        service.settings.workspace / "command-jobs" / sid / "review.json"
    ).exists()
    assert gate.get(permit["approval_id"])["status"] == "awaiting_user"
    with projects.sessions.connect() as db:
        roles = [
            json.loads(r[0])["role"]
            for r in db.execute("SELECT body FROM agent_request_details")
        ]
    assert roles == ["review"]


def test_receipt_claim_is_atomic_with_its_turn_and_orphan_is_visible(setup, tmp_path):
    from cira.agent.session import SessionBusy
    from cira.session_runtime import SessionRuntime

    service, projects = setup
    root = tmp_path / "inbox"
    root.mkdir()
    project = projects.open(str(root), trusted=True)
    sid = projects.create_session(project["id"])["id"]
    task = projects.start_task(sid, "Read one completion receipt")
    with projects.sessions.connect() as db:
        db.execute(
            "INSERT INTO session_inbox VALUES(?,?,?,?,?,?,0)",
            (
                "receipt-one",
                sid,
                task,
                "command.completed",
                '{"status":"completed"}',
                1,
            ),
        )
    tid = projects.sessions.start_turn(
        sid, "simulated", "fixture", inbox_id="receipt-one"
    )
    with projects.sessions.connect() as db:
        db.execute(
            "INSERT INTO task_turns VALUES(?,?,?)", (tid, task, '{"origin":"receipt"}')
        )
    with pytest.raises(SessionBusy):
        projects.sessions.start_turn(
            sid, "simulated", "fixture", inbox_id="receipt-one"
        )
    # No live engine holds the kernel turn gate: a fresh runtime marks the lost turn.
    SessionRuntime(service)
    snapshot = projects.sessions.snapshot(sid)
    assert snapshot["turns"][0]["finish_reason"] == "interrupted"
    assert projects.task(task)["status"] == "interrupted"
    with projects.sessions.connect() as db:
        assert (
            db.execute(
                "SELECT consumed FROM session_inbox WHERE id=?", ("receipt-one",)
            ).fetchone()[0]
            == 1
        )
        assert (
            db.execute(
                "SELECT COUNT(*) FROM agent_turns WHERE session_id=?", (sid,)
            ).fetchone()[0]
            == 1
        )


def test_permission_picker_confirms_full_access_without_a_second_grant(setup, tmp_path):
    from starlette.testclient import TestClient
    from cira.desktop import create_app

    service, projects = setup
    root = tmp_path / "picker"
    root.mkdir()
    project = projects.open(str(root), trusted=True)
    session = projects.create_session(project["id"])
    url = "/api/sessions/" + session["id"] + "/permissions"
    with TestClient(
        create_app(service.settings), base_url="http://127.0.0.1"
    ) as client:
        headers = {"X-Research-Client": "desktop"}
        assert (
            client.post(
                url, headers=headers, json={"permission_mode": "full_access"}
            ).status_code
            == 400
        )
        assert not projects.project(project["id"]).grants
        response = client.post(
            url,
            headers=headers,
            json={"permission_mode": "full_access", "confirmed": True},
        )
        assert response.status_code == 200
        assert response.json()["settings"]["permission_mode"] == "full_access"
        assert "work_mode" not in response.json()["settings"]
        assert projects.project(project["id"]).grants == {"full_access": True}
        assert (
            client.post(
                url, headers=headers, json={"permission_mode": "ask_me"}
            ).json()["settings"]["permission_mode"]
            == "ask_me"
        )
        assert (
            client.post(
                url, headers=headers, json={"permission_mode": "auto_review"}
            ).status_code
            == 200
        )
        assert projects.project(project["id"]).grants["auto_review"]
    with projects.sessions.connect() as db:
        assert db.execute("SELECT COUNT(*) FROM agent_requests").fetchone()[0] == 0


def test_inspector_uses_cached_receipts_and_original_diff_task(setup, tmp_path):
    from cira.agent.workspace_tools import Workspace
    from cira.task_reports import inspector

    service, projects = setup
    root = tmp_path / "inspect"
    root.mkdir()
    (root / "solver.py").write_text("x = 1\n")
    project = projects.open(str(root), trusted=True)
    session = projects.create_session(project["id"])
    sid = session["id"]
    original = projects.start_task(sid, "Edit the solver")
    workspace = Workspace(service.settings, sid, original)
    workspace.patch(path="solver.py", old_text="1", new_text="2")
    workspace.patch(path="solver.py", old_text="2", new_text="3")
    turn = projects.sessions.start_turn(sid, "simulated", "fixture")
    with projects.sessions.connect() as db:
        db.execute("INSERT INTO task_turns VALUES(?,?,?)", (turn, original, "{}"))
    args = {"job_id": "check", "command": "python solver.py"}
    intent = projects.sessions.intent(
        sid, turn, turn, ToolCall("command-1", "run_command", args), args
    )
    projects.sessions.intent_status(
        intent,
        "completed",
        {"ok": True, "value": {"job_id": "check", "status": "running"}},
    )
    folder = service.settings.workspace / "command-jobs" / sid
    folder.mkdir(parents=True)
    (folder / "check.json").write_text(
        json.dumps(
            {
                "result": {
                    "status": "failed",
                    "exit_code": 7,
                    "output": "validation failed",
                }
            }
        )
    )
    projects.start_task(sid, "Explain earlier findings without editing")
    result = inspector(service.settings, sid)
    assert result["counts"] == {"actions": 1, "files": 1, "commands": 1}
    assert result["changes"][0]["task_id"] == original
    assert result["commands"][0]["status"] == "failed"
    assert result["commands"][0]["exit_code"] == 7
    assert result["commands"][0]["output"] == "validation failed"


def test_completed_task_evidence_survives_next_task(setup, tmp_path):
    from starlette.testclient import TestClient
    from cira.desktop import create_app
    from cira.task_reports import build

    service, projects = setup
    project = projects.open(str(tmp_path), trusted=True)
    sid = projects.create_session(project["id"])["id"]
    task = projects.start_task(sid, "Reconstruct and compare")
    turn = projects.sessions.start_turn(sid, "simulated", "test")
    projects.sessions.append(sid, turn, "report", Message("assistant", "![Result](result.png)"))
    projects.sessions.finish_turn(turn, "completed", "![Result](result.png)", 1, "test")
    with projects.sessions.connect() as db:
        db.execute("INSERT INTO task_turns VALUES(?,?,?)", (turn, task, "{}"))
        db.execute("INSERT INTO task_changes VALUES(?,?,?,?,?,?,?,?)",
                   ("change", task, sid, "solver.py", "", "x = 1", '{"version":{}}', 1))
        # Two edits to our own line, then an external edit between tool calls.
        db.executemany("INSERT INTO task_changes VALUES(?,?,?,?,?,?,?,?)", [
            ("second", task, sid, "solver.py", "x = 1", "x = 2", '{"version":{}}', 2),
            ("third", task, sid, "solver.py", "x = 2\nexternal", "x = 2\nexternal\ny", '{"version":{}}', 3),
        ])
    report = build(service, task)
    assert len(report["change_refs"]) == 1
    # Historical reports used one entry for each patch, including repeated paths.
    with projects.sessions.connect() as db:
        report["change_refs"] *= 3
        db.execute("UPDATE task_reports SET body=? WHERE task_id=?", (json.dumps(report), task))
    projects.start_task(sid, "Next question")
    import base64
    png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jY9sAAAAASUVORK5CYII=")
    (tmp_path / "result.png").write_bytes(png)
    (tmp_path / "report.md").write_text("## 结果", encoding="utf-8")
    with TestClient(create_app(service.settings), base_url="http://localhost") as client:
        base = f"/api/sessions/{sid}"
        for path in (base, base + "/messages"):
            evidence = client.get(path).json()["turns"][0]["change_refs"]
            assert [(ref["path"], ref["add"], ref["delete"]) for ref in evidence] == [("solver.py", 2, 0)]
        patch = client.get(f"/api/tasks/{task}/changes").json()["changes"][0]["patch"]
        assert "+x = 2" in patch and "+y" in patch and "+external" not in patch
        assert client.get(base + "/project-report", params={"path": "report.md"}).json()["text"] == "## 结果"
        csv = tmp_path / "cv.csv"
        csv.write_bytes(b"seed,gain\r\n3,1.64\r\n")
        download = base + "/project-download"
        result = client.get(download, params={"path": csv.name})
        assert result.content == csv.read_bytes() and "attachment" in result.headers["content-disposition"]
        assert client.get(download, params={"path": "../cv.csv"}).status_code == 403
        preview = base + "/project-image"
        result = client.get(preview, params={"path": "result.png"})
        assert result.content == png and result.headers["content-type"] == "image/png"
        assert client.get(preview, params={"path": "../outside.png"}).status_code == 403
        projects.update(project["id"], {"trusted": False})
        assert client.get(preview, params={"path": "result.png"}).status_code == 403
        assert client.get(download, params={"path": csv.name}).status_code == 403
