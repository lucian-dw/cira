"""Phase 1 queued steering (Soft-Steer) end-to-end verification tests."""

import asyncio
import json
import time

import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

from cira.action_policy import ActionPolicy
from cira.agent.attachments import AttachmentStore, pending_attachments
from cira.agent.context import ContextBuilder, complete_groups
from cira.agent.messages import Message, ModelReply, ToolCall, Usage
from cira.agent.provider import FakeProvider, wire_message
from cira.agent.provider_gemini import interactions_input
from cira.agent.provider_native import anthropic_messages, responses_input
from cira.agent.registry import Empty, ToolRegistry, ToolSpec
from cira.agent.response_contract import choose_intent, is_format_only_update
from cira.agent.task_context import format_action_user_request, task_instructions
from cira.config import Settings
from cira.experiments.service import ExperimentService
from cira.project_models import ReviewDecision
from cira.projects import Projects
from cira.session_runtime import SessionRuntime
from cira.sessions_api import routes
from cira.turn_submissions import SteerConflict


@pytest.fixture
def env(tmp_path):
    settings = Settings(
        workspace=tmp_path / "state",
        data_root=tmp_path / "data",
        knowledge_root=tmp_path / "knowledge",
        project_roots=[tmp_path],
    )
    projects = Projects(settings)
    project = projects.open(str(tmp_path), trusted=True)
    sid = projects.create_session(project["id"])["id"]
    service = ExperimentService(settings)
    runtime = SessionRuntime(service)
    return runtime, service, projects, sid, tmp_path


def _noop_title(runtime, monkeypatch):
    async def no_title(*_):
        pass

    monkeypatch.setattr(runtime, "_title", no_title)


def test_queued_steer_during_read_skips_write_and_experiment_and_serializes_all_protocols(env, monkeypatch):
    runtime, service, projects, sid, _ = env
    _noop_title(runtime, monkeypatch)

    read_entered = asyncio.Event()
    release_read = asyncio.Event()
    executed = []

    async def read_data():
        executed.append("read_data")
        read_entered.set()
        await release_read.wait()
        return {"rows": 52, "source": "nbpslice2d"}

    def edit_script():
        executed.append("edit_script")
        return {"edited": True}

    def submit_fwi():
        executed.append("submit_fwi")
        return {"submitted": True}

    registry = ToolRegistry([
        ToolSpec("read_data", "Read dataset", Empty.model_json_schema, read_data, read_only=True, input_model=Empty),
        ToolSpec("edit_script", "Edit script", Empty.model_json_schema, edit_script, read_only=False, input_model=Empty, action=lambda _: {"risk": "R0"}),
        ToolSpec("submit_fwi", "Submit FWI", Empty.model_json_schema, submit_fwi, read_only=False, input_model=Empty, action=lambda _: {"risk": "R0"}),
    ], progressive=False)

    provider = FakeProvider(replies=[
        ModelReply(
            Message(
                "assistant",
                "先读取数据，再修改脚本并提交 FWI。",
                [
                    ToolCall("call-read", "read_data", {}),
                    ToolCall("call-edit", "edit_script", {}),
                    ToolCall("call-fwi", "submit_fwi", {}),
                ],
            ),
            Usage(120, 40),
            "tool_calls",
        ),
        ModelReply(
            Message("assistant", "已停止提交 FWI，以下对比两种初始化的代价。"),
            Usage(220, 60),
            "stop",
        ),
    ])

    monkeypatch.setattr("cira.host.create_provider", lambda _: provider)
    monkeypatch.setattr("cira.agent.workspace_tools.workspace_registry", lambda *a, **k: registry)

    async def scenario():
        first = runtime.submit(sid, "读取 NBPSlice2D 并提交 FWI 实验", request_id="req-first")
        assert first["durable"]
        await asyncio.wait_for(read_entered.wait(), 3)

        state = runtime.steering_state(sid)
        assert state["actions"] == ["steer", "interrupt"]
        assert state["task_id"] == first["task_id"]
        assert state["turn_id"] is not None

        # Queue steering while read_data is still running.
        queued = runtime.submit(
            sid,
            "先别提交实验，先比较两种初始化的代价",
            request_id="req-steer-1",
            mode="steer",
            expected_task_id=state["task_id"],
            expected_turn_id=state["turn_id"],
        )
        assert queued["status"] == "queued_steer"

        # Duplicate POST with same request_id is idempotent.
        dup = runtime.submit(
            sid,
            "先别提交实验，先比较两种初始化的代价",
            request_id="req-steer-1",
            mode="steer",
            expected_task_id=state["task_id"],
            expected_turn_id=state["turn_id"],
        )
        assert dup["request_id"] == queued["request_id"] and dup["status"] == "queued_steer"

        # Second distinct steer in the same task is rejected (single-slot).
        with pytest.raises(SteerConflict) as exc:
            runtime.submit(
                sid,
                "另一条排队消息",
                request_id="req-steer-2",
                mode="steer",
                expected_task_id=state["task_id"],
                expected_turn_id=state["turn_id"],
            )
        assert exc.value.code == "slot_occupied"

        # Verify steering state now exposes withdraw & promote.
        queued_state = runtime.steering_state(sid)
        assert queued_state["actions"] == ["withdraw", "promote"]
        assert queued_state["pending"]["request_id"] == "req-steer-1"

        release_read.set()
        await asyncio.wait_for(runtime.running[sid], 5)

    asyncio.run(scenario())

    # Only read_data ran; edit_script & submit_fwi were skipped (0 executions).
    assert executed == ["read_data"]
    assert len(provider.requests) == 2

    snap = projects.sessions.snapshot(sid)
    turns = sorted(snap["turns"], key=lambda t: t["started"])
    assert len(turns) == 2
    assert turns[0]["finish_reason"] == "steered"
    assert turns[0]["origin"] == "user"
    assert turns[0]["partial_text"] == ""
    assert turns[1]["finish_reason"] == "completed"
    assert turns[1]["origin"] == "steer"
    assert turns[0]["task_id"] == turns[1]["task_id"]

    # Check tool intents and paired tool messages.
    intents = {i["call_id"]: i for i in snap["intents"]}
    assert intents["call-read"]["status"] == "completed"
    assert intents["call-edit"]["status"] == "cancelled_before_dispatch"
    assert intents["call-fwi"]["status"] == "cancelled_before_dispatch"
    assert intents["call-edit"]["result"]["dispatched"] is False
    assert intents["call-edit"]["result"]["skipped"] is True

    # Verify strict group pairing and all 4 wire serializers on the exact messages sent in request 2.
    _, rows = projects.sessions.view(sid)
    complete_groups(rows)
    second_messages = provider.requests[1][0]
    assert second_messages[-1].role == "user"
    assert "比较两种初始化的代价" in second_messages[-1].text
    assert [wire_message(m) for m in second_messages]
    sys_prompt, anth_msgs = anthropic_messages(second_messages)
    assert sys_prompt and anth_msgs[-1]["role"] == "user"
    assert responses_input(second_messages)
    gem_sys, gem_steps = interactions_input(second_messages)
    assert gem_sys and gem_steps

    # Submissions settled accurately.
    assert runtime.submissions.read(sid, "req-first")["status"] == "steered"
    sub2 = runtime.submissions.read(sid, "req-steer-1")
    assert sub2["status"] == "completed" and sub2["turn_id"] == turns[1]["turn_id"]


def test_queued_steer_during_dispatched_write_finishes_write_once_and_skips_next(env, monkeypatch):
    runtime, service, projects, sid, _ = env
    _noop_title(runtime, monkeypatch)

    write_entered = asyncio.Event()
    release_write = asyncio.Event()
    executed = []

    async def write_script():
        executed.append("write_script")
        write_entered.set()
        await release_write.wait()
        return {"written": "solver.py"}

    def submit_fwi():
        executed.append("submit_fwi")
        return {"submitted": True}

    registry = ToolRegistry([
        ToolSpec("write_script", "Write script", Empty.model_json_schema, write_script, read_only=False, input_model=Empty, action=lambda _: {"risk": "R0"}),
        ToolSpec("submit_fwi", "Submit FWI", Empty.model_json_schema, submit_fwi, read_only=False, input_model=Empty, action=lambda _: {"risk": "R0"}),
    ], progressive=False)

    provider = FakeProvider(replies=[
        ModelReply(
            Message("assistant", "", [ToolCall("c-write", "write_script", {}), ToolCall("c-fwi", "submit_fwi", {})]),
            Usage(80, 20),
            "tool_calls",
        ),
        ModelReply(Message("assistant", "已保留脚本修改，未提交实验。"), Usage(120, 30), "stop"),
    ])
    monkeypatch.setattr("cira.host.create_provider", lambda _: provider)
    monkeypatch.setattr("cira.agent.workspace_tools.workspace_registry", lambda *a, **k: registry)

    async def scenario():
        runtime.submit(sid, "修改脚本并提交实验", request_id="w-1")
        await asyncio.wait_for(write_entered.wait(), 3)
        st = runtime.steering_state(sid)
        runtime.submit(
            sid,
            "改完先停下，不要提交实验",
            request_id="w-steer",
            mode="steer",
            expected_task_id=st["task_id"],
            expected_turn_id=st["turn_id"],
        )
        release_write.set()
        await asyncio.wait_for(runtime.running[sid], 5)

    asyncio.run(scenario())
    assert executed == ["write_script"]
    intents = {i["call_id"]: i for i in projects.sessions.snapshot(sid)["intents"]}
    assert intents["c-write"]["status"] == "completed"
    assert intents["c-fwi"]["status"] == "cancelled_before_dispatch"


def test_withdraw_releases_attachments_and_allows_original_tools_and_restart_expires_queued(env, monkeypatch):
    runtime, service, projects, sid, _ = env
    _noop_title(runtime, monkeypatch)

    store = AttachmentStore(service.settings.workspace, sid)
    att = store.save("notes.txt", "experimental constraint")
    assert [a["attachment_id"] for a in pending_attachments(service.settings, sid)] == [att["attachment_id"]]

    read_entered = asyncio.Event()
    release_read = asyncio.Event()
    executed = []

    async def read_step():
        executed.append("read_step")
        read_entered.set()
        await release_read.wait()
        return {"ok": True}

    def write_step():
        executed.append("write_step")
        return {"ok": True}

    registry = ToolRegistry([
        ToolSpec("read_step", "Read", Empty.model_json_schema, read_step, read_only=True, input_model=Empty),
        ToolSpec("write_step", "Write", Empty.model_json_schema, write_step, read_only=False, input_model=Empty, action=lambda _: {"risk": "R0"}),
    ], progressive=False)
    provider = FakeProvider(replies=[
        ModelReply(Message("assistant", "", [ToolCall("r1", "read_step", {}), ToolCall("w1", "write_step", {})]), Usage(50, 20), "tool_calls"),
        ModelReply(Message("assistant", "两步都已完成。"), Usage(80, 20), "stop"),
    ])
    monkeypatch.setattr("cira.host.create_provider", lambda _: provider)
    monkeypatch.setattr("cira.agent.workspace_tools.workspace_registry", lambda *a, **k: registry)

    async def scenario():
        runtime.submit(sid, "读并写", request_id="run-1")
        await asyncio.wait_for(read_entered.wait(), 3)
        st = runtime.steering_state(sid)
        runtime.submit(
            sid,
            "临时想改主意",
            request_id="wd-1",
            mode="steer",
            expected_task_id=st["task_id"],
            expected_turn_id=st["turn_id"],
            attachment_ids=[att["attachment_id"]],
        )
        # While queued, attachment is excluded from pending_attachments.
        assert pending_attachments(service.settings, sid) == []

        # Withdraw via runtime (and repeat for idempotency).
        wd = runtime.withdraw(sid, "wd-1")
        assert wd["status"] == "withdrawn"
        assert runtime.withdraw(sid, "wd-1")["status"] == "withdrawn"
        # Attachment immediately returns to pending_attachments!
        assert [a["attachment_id"] for a in pending_attachments(service.settings, sid)] == [att["attachment_id"]]

        release_read.set()
        await asyncio.wait_for(runtime.running[sid], 5)

        # Withdrawing a completed/claimed submission raises SteerConflict.
        with pytest.raises(SteerConflict) as exc:
            runtime.withdraw(sid, "run-1")
        assert exc.value.code == "already_claimed"

    asyncio.run(scenario())
    assert executed == ["read_step", "write_step"]

    # Process restart converts orphaned queued_steer / applying to expired_queued without auto-replay.
    task_id = projects.session(sid)["active_task_id"]
    runtime.submissions.enqueue_steer(
        sid,
        "orphan-q",
        {"instruction": "未送达的纠偏", "resume": False, "attachment_ids": [], "mode": "steer", "expected_task_id": task_id, "expected_turn_id": "turn-x"},
        task_id,
    )
    restarted = SessionRuntime(service)
    assert restarted.submissions.read(sid, "orphan-q")["status"] == "expired_queued"
    assert restarted.running == {}


def test_idle_grace_continuity_and_target_mismatch_http_409(env, monkeypatch):
    runtime, service, projects, sid, _ = env
    _noop_title(runtime, monkeypatch)

    provider = FakeProvider(replies=[
        ModelReply(Message("assistant", "第一轮已完成。"), Usage(40, 20), "stop"),
        ModelReply(Message("assistant", "已按同一任务补充要求完成第二轮。"), Usage(80, 20), "stop"),
    ])
    monkeypatch.setattr("cira.host.create_provider", lambda _: provider)

    with TestClient(Starlette(routes=routes(service, runtime))) as client:
        headers = {"X-Research-Client": "desktop"}
        r1 = client.post(
            f"/api/sessions/{sid}/turns",
            headers=headers,
            json={"instruction": "首轮问题", "resume": False, "attachment_ids": [], "request_id": "t1"},
        )
        assert r1.status_code == 202
        deadline = time.monotonic() + 5
        while runtime.submissions.read(sid, "t1")["status"] != "completed" and time.monotonic() < deadline:
            time.sleep(0.02)
        sub1 = runtime.submissions.read(sid, "t1")
        assert sub1["status"] == "completed"

        # Steer targeting the just-finished turn smoothly continues the SAME task!
        r2 = client.post(
            f"/api/sessions/{sid}/turns",
            headers=headers,
            json={
                "instruction": "补充对比误差",
                "resume": False,
                "attachment_ids": [],
                "request_id": "t2",
                "mode": "steer",
                "expected_task_id": sub1["task_id"],
                "expected_turn_id": sub1["turn_id"],
            },
        )
        assert r2.status_code == 202
        deadline = time.monotonic() + 5
        while runtime.submissions.read(sid, "t2")["status"] != "completed" and time.monotonic() < deadline:
            time.sleep(0.02)
        sub2 = runtime.submissions.read(sid, "t2")
        assert sub2["task_id"] == sub1["task_id"]
        assert sub2["turn_id"] != sub1["turn_id"]

        # Stale steer targeting turn 1 after turn 2 already ran returns 409 target_changed!
        r3 = client.post(
            f"/api/sessions/{sid}/turns",
            headers=headers,
            json={
                "instruction": "迟到的旧目标",
                "resume": False,
                "attachment_ids": [],
                "request_id": "t3",
                "mode": "steer",
                "expected_task_id": sub1["task_id"],
                "expected_turn_id": sub1["turn_id"],
            },
        )
        assert r3.status_code == 409
        assert r3.json()["code"] == "target_changed"

        # DELETE withdraw endpoint returns 409 on already-completed submission.
        wd = client.delete(f"/api/sessions/{sid}/submissions/t2", headers=headers)
        assert wd.status_code == 409
        assert wd.json()["code"] == "already_claimed"


def test_auto_review_steer_intercepts_before_ask_and_invalidates_review_cache_with_long_goal(env, monkeypatch):
    runtime, service, projects, sid, _ = env
    _noop_title(runtime, monkeypatch)

    # Enable auto_review on project & session.
    project = projects.project(projects.session(sid)["project_id"])
    projects.update(project.id, {"grants": {**project.grants, "auto_review": True}})
    projects.set_permission(sid, "auto_review")

    review_started = asyncio.Event()
    release_review = asyncio.Event()
    dispatched = []

    def risky_write():
        dispatched.append(True)
        return {"ok": True}

    registry = ToolRegistry([
        ToolSpec("risky_write", "Write something", Empty.model_json_schema, risky_write, read_only=False, input_model=Empty, action=lambda _: {"risk": "R2"}),
    ], progressive=False)

    async def slow_review(self, action, tid):
        self.review_receipt = {}
        review_started.set()
        await release_review.wait()
        return ReviewDecision(decision="ask", risk="R2", reason="Need confirmation")

    monkeypatch.setattr(ActionPolicy, "review", slow_review)
    provider = FakeProvider(replies=[
        ModelReply(Message("assistant", "", [ToolCall("c-risk", "risky_write", {})]), Usage(50, 20), "tool_calls"),
        ModelReply(Message("assistant", "已按纠偏取消写入，仅做说明。"), Usage(80, 20), "stop"),
    ])
    monkeypatch.setattr("cira.host.create_provider", lambda _: provider)
    monkeypatch.setattr("cira.agent.workspace_tools.workspace_registry", lambda *a, **k: registry)

    long_goal = "请基于二维超声层析模体执行重建与误差分析。" * 120  # > 2500 chars!

    async def scenario():
        runtime.submit(sid, long_goal, request_id="long-1")
        await asyncio.wait_for(review_started.wait(), 3)
        st = runtime.steering_state(sid)
        assert st["actions"] == ["steer", "interrupt"]
        runtime.submit(
            sid,
            "不要修改文件，只说明思路",
            request_id="long-steer",
            mode="steer",
            expected_task_id=st["task_id"],
            expected_turn_id=st["turn_id"],
        )
        release_review.set()
        await asyncio.wait_for(runtime.running[sid], 5)

    asyncio.run(scenario())

    # Tool was NOT dispatched and turn did NOT pause on waiting_approval!
    assert dispatched == []
    snap = projects.sessions.snapshot(sid)
    assert all(t["finish_reason"] != "waiting_approval" for t in snap["turns"])
    assert all(a["status"] == "cancelled" for a in ActionPolicy(service, sid).list())

    # Verify long goal (>2000 chars) never truncates away the latest steer update & seq in ActionPolicy.user_request!
    task_id = projects.session(sid)["active_task_id"]
    updates = task_instructions(projects.sessions, sid, task_id)
    assert len(updates) == 2
    formatted = format_action_user_request(task_id, long_goal, updates)
    assert f"latest_update_seq={updates[-1]['seq']}" in formatted
    assert "不要修改文件，只说明思路" in formatted


def test_multi_steer_compaction_intent_routing_and_atomic_inbox_wakeup(env, monkeypatch):
    runtime, service, projects, sid, _ = env
    _noop_title(runtime, monkeypatch)

    # Verify choose_intent handles negated execute + pure format updates.
    assert choose_intent("不要新增运行，改为比较误差") == "analyze"
    assert is_format_only_update("用表格") is True

    # Build a task with original goal + 2 sequential steers + synthetic old tool turns to force compaction.
    task_id = projects.start_task(sid, "分析原始重建结果")
    sessions = projects.sessions
    sessions.ensure(sid, None)
    t1 = sessions.start_turn(
        sid, "simulated", "fake", task_id=task_id,
        task_profile={"origin": "user"},
        user_message=Message("user", "分析原始重建结果"),
    )
    runtime.submissions.accept(sid, "s1", {"instruction": "分析原始重建结果", "resume": False, "attachment_ids": []}, task_id=task_id)
    runtime.submissions.update(sid, "s1", "completed", turn_id=t1)
    sessions.append(sid, t1, t1 + "-step-0", Message("assistant", "初版分析" + "x" * 1200))
    sessions.finish_turn(t1, "completed", "初版分析", 1, "fake")

    t2 = sessions.start_turn(
        sid, "simulated", "fake", task_id=task_id,
        task_profile={"origin": "steer"},
        user_message=Message("user", "不要新增运行，改为比较误差"),
    )
    runtime.submissions.accept(sid, "s2", {"instruction": "不要新增运行，改为比较误差", "resume": False, "attachment_ids": [], "mode": "steer"}, task_id=task_id)
    runtime.submissions.update(sid, "s2", "completed", turn_id=t2)
    sessions.append(sid, t2, t2 + "-step-0", Message("assistant", "误差分析草稿" + "y" * 1200))
    sessions.finish_turn(t2, "completed", "误差分析草稿", 1, "fake")

    t3 = sessions.start_turn(
        sid, "simulated", "fake", task_id=task_id,
        task_profile={"origin": "steer"},
        user_message=Message("user", "用表格"),
    )
    runtime.submissions.accept(sid, "s3", {"instruction": "用表格", "resume": False, "attachment_ids": [], "mode": "steer"}, task_id=task_id)
    runtime.submissions.update(sid, "s3", "completed", turn_id=t3)
    sessions.append(sid, t3, t3 + "-step-0", Message("assistant", "已整理" + "z" * 1200))
    sessions.finish_turn(t3, "completed", "已整理", 1, "fake")

    # An approval resume reuses the steering turn's ID without a new user message.
    runtime.submissions.accept(sid, "s2-resume", {"instruction": "", "resume": True, "attachment_ids": []}, task_id=task_id)
    runtime.submissions.update(sid, "s2-resume", "completed", turn_id=t2)

    # Compact through t2 so both original goal and steer 1 fall before compacted_through.
    with sessions.connect() as db:
        seq_t2 = db.execute("SELECT MAX(seq) FROM agent_messages WHERE turn_id=?", (t2,)).fetchone()[0]
        rev = db.execute("SELECT revision FROM agent_sessions WHERE session_id=?", (sid,)).fetchone()[0]
    assert sessions.compact(sid, rev, seq_t2, {"kind": "test", "source": {"from_seq": 1, "through_seq": seq_t2}})

    builder = ContextBuilder(sessions, service.settings)
    builder.task_id = task_id
    built = builder.build(sid, service, None, [])
    joined_user = "\n".join(m.text for m in built if m.role == "user")
    # Both original goal AND intermediate steer 1 ("不要新增运行，改为比较误差") AND steer 2 ("用表格") survive compaction!
    assert "分析原始重建结果" in joined_user
    assert "不要新增运行，改为比较误差" in joined_user
    assert "用表格" in joined_user
    facts_msg = next(m.text for m in built if m.text.startswith("Current authoritative research facts:"))
    assert '"intent":"analyze"' in facts_msg

    # Verify _monitor_cycle skips sessions with pending steer and atomically consumes inbox when idle.
    with sessions.connect() as db:
        db.execute(
            "INSERT INTO session_inbox(id,session_id,task_id,kind,body,created,consumed) VALUES(?,?,?,?,?,?,0)",
            ("inbox-1", sid, task_id, "command.completed", '{"job_id":"j1","status":"completed"}', time.time()),
        )
    runtime.submissions.enqueue_steer(
        sid, "hold-inbox",
        {"instruction": "先别急着分析", "resume": False, "attachment_ids": [], "mode": "steer", "expected_task_id": task_id, "expected_turn_id": t3},
        task_id,
    )
    asyncio.run(runtime._monitor_cycle())
    with sessions.connect() as db:
        assert db.execute("SELECT consumed FROM session_inbox WHERE id='inbox-1'").fetchone()[0] == 0

    runtime.withdraw(sid, "hold-inbox")
    provider = FakeProvider(replies=[ModelReply(Message("assistant", "| 方法 | RMSE |\n|---|---|\n| FBP | 0.04 |"), Usage(100, 40), "stop")])
    monkeypatch.setattr("cira.host.create_provider", lambda _: provider)

    async def wake():
        await runtime._monitor_cycle()
        assert sid in runtime.running
        await asyncio.wait_for(runtime.running[sid], 5)

    asyncio.run(wake())
    with sessions.connect() as db:
        assert db.execute("SELECT consumed FROM session_inbox WHERE id='inbox-1'").fetchone()[0] == 1
        ext = db.execute("SELECT COUNT(*) FROM agent_messages WHERE session_id=? AND external_id='inbox-1'", (sid,)).fetchone()[0]
        assert ext == 1
