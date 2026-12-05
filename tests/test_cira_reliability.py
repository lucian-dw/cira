"""Regression tests for Wave 2 P0/P1 backend reliability & packaging fixes."""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

from starlette.testclient import TestClient

from cira.agent.messages import Message, ModelReply, Usage
from cira.config import Settings
from cira.desktop import create_app
from cira.domain_flows.service import DomainFlows
from cira.experiments.service import ExperimentService
from cira.projects import Projects
from cira.session_runtime import SessionRuntime
from cira.task_reports import inspector


def _make_settings(tmp_path: Path) -> Settings:
    workspace = tmp_path / "workspace"
    workspace.mkdir(parents=True, exist_ok=True)
    data_root = tmp_path / "data"
    data_root.mkdir(parents=True, exist_ok=True)
    project_root = tmp_path / "project"
    project_root.mkdir(parents=True, exist_ok=True)
    cfg = tmp_path / "config.json"
    cfg.write_text(
        json.dumps(
            {
                "workspace": str(workspace),
                "data_root": str(data_root),
                "project_roots": [str(tmp_path)],
                "knowledge_root": str(Path(__file__).resolve().parents[1] / "knowledge"),
                "execution": "local-trusted",
                "api_enabled": False,
                "provider": "simulated",
                "model": "fake-model",
            }
        ),
        encoding="utf-8",
    )
    return Settings.load(cfg)


def test_p0_1_stop_does_not_poison_subsequent_workflow_or_idle_steer(tmp_path):
    settings = _make_settings(tmp_path)
    service = ExperimentService(settings)
    runtime = SessionRuntime(service)
    projects = runtime.projects
    project = projects.open(str(tmp_path / "project"), trusted=True)
    sid = projects.create_session(project["id"])["id"]
    old_task = projects.start_task(sid, "initial task")

    # Simulate stopping the session once.
    asyncio.run(runtime.cancel(sid))
    snap = projects.sessions.snapshot(sid)
    assert snap["session"]["status"] == "cancelled"
    assert projects.task(old_task)["status"] == "cancelled"
    # Once idle with no inflight mutations, _is_stopping must be False.
    assert runtime._is_stopping(sid) is False

    # A new UI workflow draft must NOT inherit the cancelled task_id.
    flows = DomainFlows(service)
    draft = flows.draft(
        {
            "session_id": sid,
            "library_id": "ct",
            "environment_id": "local",
            "objective": "fresh ct run after stop",
        }
    )
    assert draft["task_id"] is None

    # Manually allocate a fresh workflow task and enqueue a workflow.completed receipt.
    new_task = projects.start_task(sid, "fresh workflow task")
    projects.sessions.clear_stop(sid)
    assert projects.sessions.stopped(sid) is False

    # Even if stop_requested were still set while idle, _monitor_cycle must NOT drop
    # a non-cancelled task's inbox entry.
    projects.sessions.request_stop(sid)
    assert runtime._is_stopping(sid) is False
    inbox_id = "inbox-wf-after-stop"
    with projects.sessions.connect() as db:
        db.execute(
            "INSERT INTO session_inbox(id, session_id, task_id, kind, body, consumed, created) VALUES(?,?,?,?,?,0,1.0)",
            (
                inbox_id,
                sid,
                new_task,
                "workflow.completed",
                json.dumps({"workflow_id": "wf-1", "status": "completed", "visibility": "synthetic_public"}),
            ),
        )

    called = []
    runtime.submit = lambda *args, **kwargs: called.append((args, kwargs))
    asyncio.run(runtime._monitor_cycle())

    assert len(called) == 1
    assert called[0][1]["task_id"] == new_task
    assert called[0][1]["inbox_id"] == inbox_id
    with projects.sessions.connect() as db:
        consumed = db.execute("SELECT consumed FROM session_inbox WHERE id=?", (inbox_id,)).fetchone()[0]
    assert consumed == 0  # Not silently dropped to consumed=2


def test_p0_2_empty_session_id_returns_empty_lists(tmp_path):
    settings = _make_settings(tmp_path)
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        headers = {"X-Research-Client": "desktop"}
        proj = client.post(
            "/api/projects/open",
            json={"root_uri": str(tmp_path / "project"), "trusted": True},
            headers=headers,
        ).json()
        sess = client.post(f"/api/projects/{proj['id']}/sessions", json={}, headers=headers).json()
        res = client.post(
            "/api/workflow-drafts",
            json={
                "session_id": sess["id"],
                "library_id": "ct",
                "environment_id": "local",
                "objective": "test isolation",
            },
            headers=headers,
        )
        assert res.status_code == 200

        # Empty string session_id must NOT leak other sessions' drafts/workflows.
        assert client.get("/api/workflow-drafts?session_id=").json() == []
        assert client.get("/api/workflows?session_id=").json() == []
        # Scoped session_id still returns the session's draft.
        scoped = client.get(f"/api/workflow-drafts?session_id={sess['id']}").json()
        assert len(scoped) == 1
        # Omitted session_id keeps backwards-compatible unfiltered view.
        assert len(client.get("/api/workflow-drafts").json()) == 1


def test_p0_4_delete_and_archive_cancel_running_session_and_reject_deleted(tmp_path):
    settings = _make_settings(tmp_path)
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        headers = {"X-Research-Client": "desktop"}
        proj = client.post(
            "/api/projects/open",
            json={"root_uri": str(tmp_path / "project"), "trusted": True},
            headers=headers,
        ).json()
        sess = client.post(f"/api/projects/{proj['id']}/sessions", json={}, headers=headers).json()
        sid = sess["id"]

        # Delete session, then ensure turn submission is rejected cleanly with 404.
        deleted = client.delete(f"/api/sessions/{sid}", headers=headers)
        assert deleted.status_code == 200
        assert deleted.json()["deleted"] is True

        submit_res = client.post(
            f"/api/sessions/{sid}/turns",
            json={"instruction": "should fail on deleted session"},
            headers=headers,
        )
        assert submit_res.status_code == 404
        assert "deleted" in submit_res.json()["error"].lower()


def test_p1_4_inspector_resolves_ssh_run_by_study_id(tmp_path):
    settings = _make_settings(tmp_path)
    projects = Projects(settings)
    project = projects.open(str(tmp_path / "project"), trusted=True)
    sid = projects.create_session(project["id"])["id"]
    study_id = f"project-{project['id']}"
    job_id = "ssh-job-42"

    # Write ssh job receipt under ssh-jobs/<study_id>/<job_id>.json (matching SSHJobs).
    ssh_dir = settings.workspace / "ssh-jobs" / study_id
    ssh_dir.mkdir(parents=True, exist_ok=True)
    (ssh_dir / f"{job_id}.json").write_text(
        json.dumps(
            {
                "job_id": job_id,
                "session_id": sid,
                "result": {
                    "status": "completed",
                    "exit_code": 0,
                    "output": "PSNR=32.45 dB\n",
                },
            }
        ),
        encoding="utf-8",
    )

    with projects.sessions.connect() as db:
        db.execute(
            "INSERT INTO agent_intents(intent_id, session_id, turn_id, group_id, call_id, call_index, tool, arguments, status, result, created) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                "intent-ssh-1",
                sid,
                "turn-1",
                "g-1",
                "call-1",
                0,
                "ssh_run",
                json.dumps({"command": "python eval.py", "host": "gpu1", "job_id": job_id}),
                "dispatched",
                json.dumps({"ok": True, "value": {"job_id": job_id, "status": "running"}}),
                100.0,
            ),
        )

    proj_inspector = inspector(settings, sid)
    assert len(proj_inspector["commands"]) == 1
    cmd = proj_inspector["commands"][0]
    assert cmd["status"] == "completed"
    assert cmd["exit_code"] == 0
    assert "32.45" in cmd["output"]


def test_p1_9_none_guards_and_missing_fields_return_4xx_never_500(tmp_path):
    settings = _make_settings(tmp_path)
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        headers = {"X-Research-Client": "desktop"}

        # Missing draft_id PATCH -> 400 (not 500)
        res = client.patch(
            "/api/workflow-drafts/nonexistent-draft",
            json={"objective": "x"},
            headers={**headers, "If-Match": '"1"'},
        )
        assert res.status_code == 400

        # Missing recommendation_id / invalid action -> 400 (not 500)
        res = client.post("/api/recommendations/nonexistent-rec/dismiss", json={}, headers=headers)
        assert res.status_code == 400
        res_bad = client.post("/api/recommendations/nonexistent-rec/typo", json={}, headers=headers)
        assert res_bad.status_code == 400

        # Missing install plan -> 400 (not 500)
        res = client.get("/api/install-jobs/nonexistent-plan")
        assert res.status_code == 400

        # Missing required JSON field in sessions_api -> 400 (not 404 "'root_uri'")
        res = client.post("/api/projects/open", json={}, headers=headers)
        assert res.status_code == 400
        assert "root_uri" in res.json()["error"]


def test_p1_10_bundle_export_writes_lf_reproduce_sh(tmp_path):
    from cira.bundle import export_bundle
    from cira.models import EvaluationProtocol, StudyPolicy, StudySpec

    settings = _make_settings(tmp_path)
    service = ExperimentService(settings)
    spec = StudySpec(
        study_id="study-lf-check",
        objective="Check LF endings on Windows",
        backend="fake",
        case_id="demo",
        algorithm="toy",
        evaluation=EvaluationProtocol(protocol_id="proto-lf"),
        policy=StudyPolicy(max_runs=5, total_seconds=60, per_run_seconds=30, approved_by="tester"),
    )
    service.store.create_study(spec)
    out_dir = tmp_path / "bundle_out"
    export_bundle(service, ["study-lf-check"], out_dir)
    repro = (out_dir / "reproduce.sh").read_bytes()
    assert b"\r\n" not in repro
    assert repro.startswith(b"#!/bin/sh\n")
    assert b"cira bundle replay" in repro


def test_p0_4_unexpected_run_exception_closes_turn_and_releases_queued_steer(tmp_path, monkeypatch):
    from cira.session_runtime import OwnedHost

    settings = _make_settings(tmp_path)
    service = ExperimentService(settings)
    runtime = SessionRuntime(service)
    project = runtime.projects.open(str(tmp_path / "project"), trusted=True)
    sid = runtime.projects.create_session(project["id"])["id"]

    class CrashingEngine:
        provider = SimpleNamespace(provider="simulated", model="fake-model")

        async def execute_turn(self, *args, **kwargs):
            # Enqueue a steer while active, then crash unexpectedly outside _loop.
            active = runtime.active_runs[sid]
            runtime.submissions.enqueue_steer(
                sid,
                "req-queued-steer",
                {"instruction": "queued steer", "resume": False, "attachment_ids": [], "mode": "steer"},
                active["task_id"],
                status="queued_steer",
            )
            raise RuntimeError("boom outside loop")

    monkeypatch.setattr(
        OwnedHost,
        "prepare_engine",
        lambda self, *args, **kwargs: (None, None, CrashingEngine()),
    )

    async def _drive():
        runtime.submit(sid, "trigger crash", request_id="req-main")
        await runtime.running[sid]

    asyncio.run(_drive())

    # Active turn must be closed so persona switching isn't permanently blocked.
    with runtime.projects.sessions.connect() as db:
        active_turn = db.execute("SELECT active_turn FROM agent_sessions WHERE session_id=?", (sid,)).fetchone()[0]
        turn_reason = db.execute("SELECT finish_reason FROM agent_turns WHERE session_id=?", (sid,)).fetchone()[0]
    assert active_turn is None
    assert turn_reason == "runtime_error"
    # Queued steer must be released to expired_queued rather than stuck forever.
    assert runtime.submissions.read(sid, "req-queued-steer")["status"] == "expired_queued"


def test_delete_session_cancels_waiting_background_command(tmp_path):
    """Core review #1: deleting a session during waiting_for_command must cancel its detached command."""
    import sys
    import time
    from cira.command_jobs import ProjectCommands

    settings = _make_settings(tmp_path)
    app = create_app(settings)
    headers = {"X-Research-Client": "desktop"}
    marker = tmp_path / "project" / "should_not_exist.txt"
    with TestClient(app, base_url="http://127.0.0.1") as client:
        proj = client.post(
            "/api/projects/open",
            json={"root_uri": str(tmp_path / "project"), "trusted": True},
            headers=headers,
        ).json()
        sid = client.post(f"/api/projects/{proj['id']}/sessions", json={}, headers=headers).json()["id"]
        projects = Projects(settings)
        task_id = projects.start_task(sid, "delayed file write")
        # Start a real detached local command that sleeps 2.5s before writing marker.
        jobs = ProjectCommands(settings, sid, task_id=task_id)
        script = f"import time, pathlib; time.sleep(2.5); pathlib.Path({str(marker)!r}).write_text('late')"
        receipt = jobs.run("local", job_id="delayed-write", command=f'"{sys.executable}" -c "{script}"', cwd=str(tmp_path / "project"), wait_seconds=0)
        assert receipt["status"] in {"running", "submitting", "prepared", "dispatched"}
        assert not marker.exists()

        # Delete session while no asyncio turn is in memory (waiting_for_command state).
        res = client.delete(f"/api/sessions/{sid}", headers=headers)
        assert res.status_code == 200
        assert res.json()["deleted"] is True

        # Wait past the delayed command deadline; marker must never appear.
        time.sleep(3.0)
        assert not marker.exists()
        assert jobs.read_status("delayed-write")["status"] == "cancelled"


def test_stopping_session_defers_unrelated_inbox_and_blocks_new_confirm(tmp_path):
    """Core review #2: monitor must defer (not drop to consumed=2) non-cancelled task receipts while stopping."""
    settings = _make_settings(tmp_path)
    service = ExperimentService(settings)
    runtime = SessionRuntime(service)
    project = runtime.projects.open(str(tmp_path / "project"), trusted=True)
    sid = runtime.projects.create_session(project["id"])["id"]
    task_id = runtime.projects.start_task(sid, "active workflow task")

    # Simulate an older inflight_after_cancel intent putting the session into 'stopping'.
    with runtime.projects.sessions.connect() as db:
        db.execute(
            "INSERT INTO agent_turns(turn_id, session_id, started, provider, model, finish_reason) VALUES(?,?,?,?,?,?)",
            ("turn-old", sid, 1.0, "simulated", "fake-model", "cancelled"),
        )
        db.execute(
            "INSERT INTO agent_intents(intent_id, session_id, turn_id, group_id, call_id, tool, arguments, status, created) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            ("intent-inflight", sid, "turn-old", "g1", "c1", "run_command", "{}", "inflight_after_cancel", 1.0),
        )
        db.execute(
            "INSERT INTO session_inbox(id, session_id, task_id, kind, body, consumed, created) VALUES(?,?,?,?,?,0,2.0)",
            ("inbox-fresh", sid, task_id, "workflow.completed", json.dumps({"workflow_id": "wf-fresh", "status": "completed"})),
        )
    runtime.projects.sessions.request_stop(sid)
    assert runtime._is_stopping(sid) is True

    # Monitor must defer (keep consumed=0 and schedule retry), NOT drop to consumed=2.
    asyncio.run(runtime._monitor_cycle())
    with runtime.projects.sessions.connect() as db:
        consumed = db.execute("SELECT consumed FROM session_inbox WHERE id='inbox-fresh'").fetchone()[0]
    assert consumed == 0
    assert "inbox-fresh" in runtime._inbox_retry

    # DomainFlows must not reuse a stopping task and must block new confirmation while stopping.
    flows = DomainFlows(service)
    assert flows._session_is_stopping(sid) is True
    with runtime.projects.sessions.connect() as db:
        db.execute("UPDATE tasks SET status='stopping' WHERE id=?", (task_id,))
    assert flows._reusable_task_id(task_id) is None


def test_stop_reply_cancels_only_active_task_preserving_other_open_tasks(tmp_path):
    """Ordinary Stop Reply (/stop) must only cancel active_task_id, not other open tasks or their inbox receipts."""
    settings = _make_settings(tmp_path)
    service = ExperimentService(settings)
    runtime = SessionRuntime(service)
    project = runtime.projects.open(str(tmp_path / "project"), trusted=True)
    sid = runtime.projects.create_session(project["id"])["id"]

    older_task = runtime.projects.start_task(sid, "older background experiment")
    active_task = runtime.projects.start_task(sid, "current reply turn")
    with runtime.projects.sessions.connect() as db:
        db.execute(
            "INSERT INTO session_inbox(id, session_id, task_id, kind, body, consumed, created) VALUES(?,?,?,?,?,0,1.0)",
            ("inbox-older", sid, older_task, "workflow.completed", json.dumps({"workflow_id": "wf-old"})),
        )
        db.execute(
            "INSERT INTO session_inbox(id, session_id, task_id, kind, body, consumed, created) VALUES(?,?,?,?,?,0,2.0)",
            ("inbox-active", sid, active_task, "command.completed", json.dumps({"job_id": "cmd-active"})),
        )

    # Ordinary cancel (all_tasks=False) must leave older_task running and its inbox unconsumed.
    asyncio.run(runtime.cancel(sid))
    with runtime.projects.sessions.connect() as db:
        statuses = dict(db.execute("SELECT id, status FROM tasks WHERE session_id=?", (sid,)).fetchall())
        inboxes = dict(db.execute("SELECT id, consumed FROM session_inbox WHERE session_id=?", (sid,)).fetchall())
    assert statuses[active_task] == "cancelled"
    assert statuses[older_task] == "running"
    assert inboxes["inbox-active"] == 2
    assert inboxes["inbox-older"] == 0

    # Session retirement (all_tasks=True) must cancel all remaining open tasks cleanly.
    asyncio.run(runtime.cancel(sid, wait_commands=True, all_tasks=True))
    with runtime.projects.sessions.connect() as db:
        statuses_after = dict(db.execute("SELECT id, status FROM tasks WHERE session_id=?", (sid,)).fetchall())
        older_consumed = db.execute("SELECT consumed FROM session_inbox WHERE id='inbox-older'").fetchone()[0]
    assert statuses_after[older_task] == "cancelled"
    assert older_consumed == 2


def test_desktop_root_returns_503_guidance_when_frontend_not_built(tmp_path, monkeypatch):
    import cira.desktop as desktop_mod

    settings = _make_settings(tmp_path)
    empty_web = tmp_path / "empty-web"
    empty_web.mkdir()
    monkeypatch.setattr(desktop_mod, "WEB", empty_web)
    app = desktop_mod.create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        res = client.get("/")
    assert res.status_code == 503
    assert "npm run build" in res.text


def test_retiring_session_cancels_active_workflows_and_preserves_completed_tasks(tmp_path):
    from cira.scientific_store import Records

    settings = _make_settings(tmp_path)
    service = ExperimentService(settings)
    runtime = SessionRuntime(service)
    project = runtime.projects.open(str(tmp_path / "project"), trusted=True)
    sid = runtime.projects.create_session(project["id"])["id"]

    # 1. A completed active_task_id must NOT be overwritten to 'cancelled' by cancel().
    done_task = runtime.projects.start_task(sid, "already finished task")
    with runtime.projects.sessions.connect() as db:
        db.execute("UPDATE tasks SET status='completed' WHERE id=?", (done_task,))
    asyncio.run(runtime.cancel(sid))
    assert runtime.projects.task(done_task)["status"] == "completed"

    # 2. An active DomainFlows workflow owned by sid must count as active work and be cancelled on retirement.
    records = Records(settings)
    records.put(
        "workflow",
        "wf-retire-1",
        {
            "id": "wf-retire-1",
            "session_id": sid,
            "project_id": project["id"],
            "status": "running",
            "paused": False,
            "study_ids": [],
            "run_ids": [],
            "nodes": {},
            "plan": {"objective": "test"},
        },
    )
    assert runtime.has_active_work(sid) is True
    asyncio.run(runtime.cancel(sid, wait_commands=True, all_tasks=True))
    wf_after = records.get("workflow", "wf-retire-1")
    assert wf_after["status"] in {"cancelled", "cancelling"}
    assert runtime.projects.task(done_task)["status"] == "completed"


def test_workspace_io_patch_preserves_lf_and_supports_crlf_roundtrip(tmp_path):
    from cira.agent.workspace_io import operate

    # New files created by patch must keep clean LF endings even on Windows.
    operate(tmp_path, "patch", {"path": "new.py", "old_text": "", "new_text": "a = 1\nb = 2\n"})
    assert (tmp_path / "new.py").read_bytes() == b"a = 1\nb = 2\n"

    # Existing CRLF files must work with BOTH raw CRLF old_text (from read_file) and LF old_text, keeping CRLF.
    crlf_file = tmp_path / "win.py"
    crlf_file.write_bytes(b"x = 1\r\ny = 2\r\n")
    read_res = operate(tmp_path, "read", {"path": "win.py"})
    assert read_res["text"] == "x = 1\r\ny = 2\r\n"
    operate(tmp_path, "patch", {"path": "win.py", "old_text": "x = 1\r\ny = 2", "new_text": "x = 10\r\ny = 2"})
    assert crlf_file.read_bytes() == b"x = 10\r\ny = 2\r\n"
    operate(tmp_path, "patch", {"path": "win.py", "old_text": "x = 10\ny = 2", "new_text": "x = 20\ny = 3"})
    assert crlf_file.read_bytes() == b"x = 20\r\ny = 3\r\n"




