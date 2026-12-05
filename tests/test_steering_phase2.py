"""Phase 2 immediate interrupt, /promote, abandoned-group recovery, reject-and-steer, and usage accounting tests."""

import asyncio
import json

import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

from cira.action_policy import ActionPolicy
from cira.agent.messages import Message, ModelReply, StreamEvent, ToolCall, Usage
from cira.agent.provider import FakeProvider
from cira.agent.registry import Empty, ToolRegistry, ToolSpec
from cira.agent.usage import report as usage_report, usage_from
from cira.config import Settings
from cira.experiments.service import ExperimentService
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


class ControlledStreamProvider:
    """Streaming test provider with controllable pause points and partial usage."""

    provider = "anthropic"
    model = "claude-test"
    api_format = "anthropic-messages"

    def __init__(self, script):
        self.script = list(script)
        self.requests = []
        self.last_partial_usage = None
        self.last_receipt = {}
        self.scope = {"model": self.model, "url": "https://example.invalid"}

    async def stream(self, messages, tools, *, max_tokens):
        self.requests.append((list(messages), list(tools), max_tokens))
        step_fn = self.script.pop(0)
        async for ev in step_fn(self, messages, tools):
            yield ev


def test_promote_mid_stream_aborts_cleanly_preserves_early_read_and_skips_orphan_recovery(env, monkeypatch):
    runtime, service, projects, sid, _ = env
    _noop_title(runtime, monkeypatch)

    read_started = asyncio.Event()
    release_read = asyncio.Event()
    stream_waiting = asyncio.Event()
    stream_cancelled = asyncio.Event()
    executed = []

    async def read_data():
        executed.append("read_data")
        read_started.set()
        await release_read.wait()
        return {"rows": 52, "source": "nbpslice2d"}

    def write_script():
        executed.append("write_script")
        return {"written": True}

    registry = ToolRegistry(
        [
            ToolSpec("read_data", "Read data", Empty.model_json_schema, read_data, read_only=True, input_model=Empty),
            ToolSpec("write_script", "Write script", Empty.model_json_schema, write_script, read_only=False, input_model=Empty, action=lambda _: {"risk": "R0"}),
        ],
        progressive=False,
    )

    async def step1(prov, messages, tools):
        # Simulate Anthropic message_start partial usage (input + cache_read, no final output_tokens).
        prov.last_partial_usage = {"input_tokens": 120, "cache_read_input_tokens": 480}
        yield StreamEvent("text_delta", delta="<think>内部思考不应外泄</think>准备读取并修改脚本…")
        yield StreamEvent("tool_call_complete", index=0, tool_call=ToolCall("call-r", "read_data", {}))
        yield StreamEvent("tool_call_complete", index=1, tool_call=ToolCall("call-w", "write_script", {}))
        stream_waiting.set()
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            stream_cancelled.set()
            raise

    async def step2(prov, messages, tools):
        prov.last_partial_usage = None
        reply = ModelReply(
            Message("assistant", "已中断旧计划，仅输出方案对比。"),
            Usage(input_tokens=620, output_tokens=45, input_uncached=140, cache_read=480),
            "stop",
            "claude-test",
        )
        yield StreamEvent("text_delta", delta=reply.message.text)
        yield StreamEvent("response_complete", reply=reply)

    provider = ControlledStreamProvider([step1, step2])
    monkeypatch.setattr("cira.host.create_provider", lambda _: provider)
    monkeypatch.setattr("cira.agent.workspace_tools.workspace_registry", lambda *a, **k: registry)

    async def scenario():
        first = runtime.submit(sid, "读取数据并修改脚本", request_id="p2-first")
        await asyncio.wait_for(read_started.wait(), 3)
        await asyncio.wait_for(stream_waiting.wait(), 3)

        st = runtime.steering_state(sid)
        assert st["actions"] == ["steer", "interrupt"]

        # 1) Enqueue soft steer first.
        queued = runtime.submit(
            sid,
            "停下别写脚本，直接给方案对比",
            request_id="p2-steer",
            mode="steer",
            expected_task_id=st["task_id"],
            expected_turn_id=st["turn_id"],
        )
        assert queued["status"] == "queued_steer"
        assert runtime.steering_state(sid)["actions"] == ["withdraw", "promote"]

        # 2) Promote to interrupt (twice for idempotency) without mutating body.
        promoted = runtime.promote(sid, "p2-steer")
        assert promoted["status"] == "queued_interrupt"
        # Retry of original POST with original body stays idempotent because promote does NOT mutate body!
        retry = runtime.submit(
            sid,
            "停下别写脚本，直接给方案对比",
            request_id="p2-steer",
            mode="steer",
            expected_task_id=st["task_id"],
            expected_turn_id=st["turn_id"],
        )
        assert retry["request_id"] == "p2-steer"
        assert retry["status"] in {"queued_interrupt", "applying", "running"}

        # Wait for stream cancellation, then release the already-started early read.
        await asyncio.wait_for(stream_cancelled.wait(), 3)
        release_read.set()
        await asyncio.wait_for(runtime.running[sid], 5)

        # Promote after claim raises already_claimed.
        with pytest.raises(SteerConflict) as exc:
            runtime.promote(sid, "p2-steer")
        assert exc.value.code in {"already_claimed", "target_changed"}

    asyncio.run(scenario())

    # Early read finished once; write_script never ran!
    assert executed == ["read_data"]
    snap = projects.sessions.snapshot(sid, limit=100)
    turns = list(reversed(snap["turns"]))
    assert len(turns) == 2
    assert turns[0]["finish_reason"] == "preempted"
    assert turns[0]["partial_text"] == ""
    assert turns[1]["origin"] == "steer"
    assert turns[1]["finish_reason"] == "completed"
    assert turns[1]["task_id"] == turns[0]["task_id"]

    # Stream abandoned event recorded durably; abandoned prose did NOT enter Turn 2's messages!
    abandoned = [e for e in snap["events"] if e.get("type") == "stream.abandoned"]
    assert len(abandoned) == 1
    assert abandoned[0]["reason"] == "user_interrupt"
    turn2_messages = provider.requests[1][0]
    assert all("准备读取并修改脚本" not in m.text for m in turn2_messages)
    assert all(m.role != "tool" for m in turn2_messages)

    # Intents: read_data completed, write_script cancelled_before_dispatch.
    intents_by_tool = {i["tool"]: i["status"] for i in snap["intents"]}
    assert intents_by_tool["read_data"] == "completed"
    assert intents_by_tool["write_script"] == "cancelled_before_dispatch"

    # Running recover() on this session must NOT synthesize orphan assistant/tool messages for the abandoned group!
    msg_count_before = len(projects.sessions.snapshot(sid, limit=100)["messages"])
    projects.sessions.recover(sid, service)
    msg_count_after = len(projects.sessions.snapshot(sid, limit=100)["messages"])
    assert msg_count_after == msg_count_before

    # Request details record abort_reason=user_interrupt with status='unknown' (NOT 'aborted') and preserved input/cache.
    with projects.sessions.connect() as db:
        reqs = db.execute(
            "SELECT r.status, r.input_tokens, r.output_tokens, d.body "
            "FROM agent_requests r LEFT JOIN agent_request_details d USING(request_id) "
            "WHERE r.session_id=? ORDER BY r.rowid ASC",
            (sid,),
        ).fetchall()
    assert len(reqs) == 2
    assert reqs[0]["status"] == "unknown"
    assert reqs[0]["input_tokens"] == 600
    assert reqs[0]["output_tokens"] is None
    body0 = json.loads(reqs[0]["body"])
    assert body0["abort_reason"] == "user_interrupt"
    assert body0["usage"]["cache_read"] == 480
    assert reqs[1]["status"] == "spent"


def test_stale_interrupt_signal_does_not_abort_after_withdraw_and_response_complete_race_wins(env, monkeypatch):
    runtime, service, projects, sid, _ = env
    _noop_title(runtime, monkeypatch)

    stream_waiting = asyncio.Event()
    release_stream = asyncio.Event()
    executed = []

    def write_step():
        executed.append("write_step")
        return {"ok": True}

    registry = ToolRegistry(
        [ToolSpec("write_step", "Write", Empty.model_json_schema, write_step, read_only=False, input_model=Empty, action=lambda _: {"risk": "R0"})],
        progressive=False,
    )

    async def step1(prov, messages, tools):
        yield StreamEvent("text_delta", delta="正在生成第一段…")
        stream_waiting.set()
        await release_stream.wait()
        reply = ModelReply(
            Message("assistant", "正在生成第一段…", [ToolCall("c-w", "write_step", {})]),
            Usage(100, 30),
            "tool_calls",
            "claude-test",
        )
        yield StreamEvent("response_complete", reply=reply)

    async def step2(prov, messages, tools):
        reply = ModelReply(Message("assistant", "按软纠偏跳过写入，直接总结。"), Usage(120, 20), "stop", "claude-test")
        yield StreamEvent("text_delta", delta=reply.message.text)
        yield StreamEvent("response_complete", reply=reply)

    provider = ControlledStreamProvider([step1, step2])
    monkeypatch.setattr("cira.host.create_provider", lambda _: provider)
    monkeypatch.setattr("cira.agent.workspace_tools.workspace_registry", lambda *a, **k: registry)

    async def scenario():
        runtime.submit(sid, "请执行写入", request_id="stale-1")
        await asyncio.wait_for(stream_waiting.wait(), 3)
        st = runtime.steering_state(sid)

        # Enqueue interrupt, immediately withdraw, then enqueue soft steer!
        # Wait: ensure controller stays resilient if preempt_event is checked while only queued_steer exists.
        runtime.submit(
            sid,
            "立刻打断",
            request_id="stale-int",
            mode="interrupt",
            expected_task_id=st["task_id"],
            expected_turn_id=st["turn_id"],
        )
        # Withdraw before engine loop consumes it (or if engine hasn't woken yet in same tick).
        wd = runtime.withdraw(sid, "stale-int")
        assert wd["status"] == "withdrawn"

        # Now enqueue a soft steer AND manually set preempt_event to simulate a stale wakeup race!
        runtime.submit(
            sid,
            "等这轮生成完再跳过写入",
            request_id="soft-after-wd",
            mode="steer",
            expected_task_id=st["task_id"],
            expected_turn_id=st["turn_id"],
        )
        runtime.active_runs[sid]["controller"].preempt_event.set()
        await asyncio.sleep(0.05)

        # Stale preempt_event must NOT have abandoned the stream!
        snap_mid = projects.sessions.snapshot(sid, limit=50)
        assert not any(e.get("type") == "stream.abandoned" for e in snap_mid["events"])

        release_stream.set()
        await asyncio.wait_for(runtime.running[sid], 5)

    asyncio.run(scenario())

    # Stream finished cleanly, write_step was skipped by soft steer, Turn 1 is 'steered', Turn 2 'completed'.
    assert executed == []
    snap = projects.sessions.snapshot(sid, limit=100)
    turns = list(reversed(snap["turns"]))
    assert [t["finish_reason"] for t in turns] == ["steered", "completed"]
    assert not any(e.get("type") == "stream.abandoned" for e in snap["events"])
    assert snap["intents"][0]["status"] == "cancelled_before_dispatch"


def test_waiting_approval_reject_and_steer_atomic_and_strict_target_binding(env, monkeypatch):
    runtime, service, projects, sid, _ = env
    _noop_title(runtime, monkeypatch)

    dispatched = []

    def risky_write():
        dispatched.append("risky_write")
        return {"ok": True}

    def second_write():
        dispatched.append("second_write")
        return {"ok": True}

    registry = ToolRegistry(
        [
            ToolSpec("risky_write", "Risky write", Empty.model_json_schema, risky_write, read_only=False, input_model=Empty, action=lambda _: {"risk": "R2"}),
            ToolSpec("second_write", "Second write", Empty.model_json_schema, second_write, read_only=False, input_model=Empty, action=lambda _: {"risk": "R2"}),
        ],
        progressive=False,
    )
    provider = FakeProvider(
        replies=[
            ModelReply(
                Message("assistant", "", [ToolCall("c-1", "risky_write", {}), ToolCall("c-2", "second_write", {})]),
                Usage(60, 20),
                "tool_calls",
            ),
            ModelReply(Message("assistant", "已拒绝高风险写入，改为只读分析。"), Usage(110, 30), "stop"),
        ]
    )
    monkeypatch.setattr("cira.host.create_provider", lambda _: provider)
    monkeypatch.setattr("cira.agent.workspace_tools.workspace_registry", lambda *a, **k: registry)

    app = Starlette(routes=routes(service, runtime))
    client = TestClient(app)

    async def pause_on_approval():
        runtime.submit(sid, "执行两步写入", request_id="ap-1")
        await asyncio.wait_for(runtime.running[sid], 5)

    asyncio.run(pause_on_approval())

    snap_resp = client.get(f"/api/sessions/{sid}").json()
    st = snap_resp["steering"]
    assert st["actions"] == ["reject_and_steer"]
    assert st["approval_id"] is not None
    aid = st["approval_id"]
    task_id = st["task_id"]
    turn_id = st["turn_id"]

    # Wrong approval_id must return HTTP 409 target_changed and keep original approval awaiting_user!
    headers = {"X-Research-Client": "desktop"}
    bad = client.post(
        f"/api/sessions/{sid}/turns",
        headers=headers,
        json={
            "request_id": "ap-wrong",
            "mode": "interrupt",
            "expected_task_id": task_id,
            "expected_turn_id": turn_id,
            "expected_approval_id": "approval-nonexistent",
            "instruction": "改方向",
            "attachment_ids": [],
            "resume": False,
        },
    )
    assert bad.status_code == 409
    assert bad.json()["code"] == "target_changed"
    assert ActionPolicy(service, sid).get(aid)["status"] == "awaiting_user"

    # Inject a second awaiting_user approval in the same turn -> must expose actions=[] and reject with 409 multiple_approvals!
    second_intent = next(i for i in snap_resp["intents"] if i["call_id"] == "c-2")
    with projects.sessions.connect() as db:
        db.execute(
            "INSERT INTO action_approvals VALUES(?,?,?,?,?,?,?,?,?,?)",
            ("approval-extra", sid, second_intent["intent_id"], "awaiting_user", "{}", None, None, None, 1.0, 1.0),
        )
    assert runtime.steering_state(sid)["actions"] == []
    multi = client.post(
        f"/api/sessions/{sid}/turns",
        headers=headers,
        json={
            "request_id": "ap-multi",
            "mode": "interrupt",
            "expected_task_id": task_id,
            "expected_turn_id": turn_id,
            "expected_approval_id": aid,
            "instruction": "改方向",
            "attachment_ids": [],
            "resume": False,
        },
    )
    assert multi.status_code == 409
    assert multi.json()["code"] == "multiple_approvals"
    with projects.sessions.connect() as db:
        db.execute("DELETE FROM action_approvals WHERE id='approval-extra'")

    # Valid reject-and-steer via runtime (same path as HTTP 202) -> atomically denies target, skips c-2, preempts old turn, runs new turn!
    async def do_reject_and_steer():
        res = runtime.submit(
            sid,
            "不要写入文件，改为只读分析",
            request_id="ap-steer-ok",
            mode="interrupt",
            expected_task_id=task_id,
            expected_turn_id=turn_id,
            expected_approval_id=aid,
        )
        assert res["status"] == "accepted"
        await asyncio.wait_for(runtime.running[sid], 5)

    asyncio.run(do_reject_and_steer())

    assert dispatched == []
    # Approval is denied and recorded in approval_history.
    ap_after = ActionPolicy(service, sid).get(aid, history=True)
    assert ap_after["status"] == "denied"
    assert len(ap_after["history"]) >= 1

    snap = projects.sessions.snapshot(sid, limit=100)
    turns = list(reversed(snap["turns"]))
    assert [t["finish_reason"] for t in turns] == ["preempted", "completed"]
    assert turns[1]["origin"] == "steer"
    assert turns[1]["task_id"] == task_id

    intents = {i["call_id"]: i["status"] for i in snap["intents"]}
    assert intents["c-1"] == "denied"
    assert intents["c-2"] == "cancelled_before_dispatch"

    # Both tool calls have properly paired tool results in history (c-1 rejected, c-2 skipped).
    tool_msgs = {m["message"]["tool_call_id"]: json.loads(m["message"]["text"]) for m in snap["messages"] if m["message"]["role"] == "tool"}
    assert tool_msgs["c-1"]["rejected"] is True
    assert tool_msgs["c-2"]["skipped"] is True and tool_msgs["c-2"]["dispatched"] is False

    # Stale expected_approval_id on now-completed session must NEVER demote to ordinary interrupt -> 409 target_changed!
    stale = client.post(
        f"/api/sessions/{sid}/turns",
        headers=headers,
        json={
            "request_id": "ap-stale-after",
            "mode": "interrupt",
            "expected_task_id": task_id,
            "expected_turn_id": turn_id,
            "expected_approval_id": aid,
            "instruction": "迟到的审批拒绝",
            "attachment_ids": [],
            "resume": False,
        },
    )
    assert stale.status_code == 409
    assert stale.json()["code"] == "target_changed"


def test_usage_report_cache_coverage_includes_zero_hit_and_aborted_subtotal(env):
    runtime, service, projects, sid, _ = env
    settings = service.settings
    settings.model_prices = {"input_per_million": "1", "output_per_million": "4", "cache_read_per_million": "0.1"}
    sessions = projects.sessions
    sessions.ensure(sid, None)
    tid = sessions.start_turn(sid, "deepseek-official", "deepseek-flash")

    # 1) Completed request with ZERO cache hit (valid sample!).
    r1 = sessions.reserve_request(sid, tid, 1100, settings, source="api", role="main")
    sessions.settle_request(
        r1,
        Usage(input_tokens=1000, output_tokens=100, input_uncached=1000, cache_read=0),
        settings.model_prices,
    )

    # 2) Completed request with cache hit (valid sample!).
    r2 = sessions.reserve_request(sid, tid, 1100, settings, source="api", role="main")
    sessions.settle_request(
        r2,
        Usage(input_tokens=1000, output_tokens=100, input_uncached=200, cache_read=800),
        settings.model_prices,
    )

    # 3) Aborted mid-stream request: confirmed input + cache_read, missing final output_tokens -> status='unknown' + abort_reason='user_interrupt'.
    r3 = sessions.reserve_request(sid, tid, 600, settings, source="api", role="main")
    partial = usage_from({"input_tokens": 100, "cache_read_input_tokens": 400}, "anthropic-messages")
    assert partial.input_tokens == 500 and partial.cache_read == 400 and partial.output_tokens is None
    sessions.settle_request(r3, partial, settings.model_prices, abort_reason="user_interrupt")

    # 4) Request without cache bucket metadata (excluded from cache coverage, included in total).
    r4 = sessions.reserve_request(sid, tid, 250, settings, source="api", role="review")
    sessions.settle_request(r4, Usage(input_tokens=200, output_tokens=50), settings.model_prices)

    rep = usage_report(sessions, sid)
    assert rep["cache_usage_covered_requests"] == 3
    assert rep["cache_usage_total_requests"] == 4
    assert rep["cache_read_ratio"] == pytest.approx((0 + 800 + 400) / (1000 + 1000 + 500))
    assert rep["aborted_requests"] == 1
    assert rep["unknown_requests"] == 1
    assert rep["cost_is_subtotal"] is True
    assert rep["roles"]["main"]["aborted"] == 1
    assert rep["roles"]["main"]["cache_usage_covered_requests"] == 3
    assert rep["roles"]["review"]["cache_read_ratio"] is None

    # Verify DB statuses never invent 'aborted'; aborted request uses 'unknown' with abort_reason in details.
    with sessions.connect() as db:
        statuses = {r["request_id"]: r["status"] for r in db.execute("SELECT request_id, status FROM agent_requests WHERE session_id=?", (sid,))}
    assert statuses == {r1: "spent", r2: "spent", r3: "unknown", r4: "spent"}


def test_steer_skips_early_read_before_its_approval_is_presented(env, monkeypatch):
    runtime, service, projects, sid, _ = env
    _noop_title(runtime, monkeypatch)
    read_prepared = asyncio.Event()
    finish_stream = asyncio.Event()
    call = ToolCall("read-1", "read_data", {})

    def read_data():
        pytest.fail("The unapproved read must not dispatch")

    registry = ToolRegistry([
        ToolSpec("read_data", "Read data", Empty.model_json_schema, read_data, read_only=True, input_model=Empty),
    ], progressive=False)
    project = projects.session(sid)["project_id"]
    projects.update(project, {"rules": [{"tool": "read_data", "decision": "ask"}]})

    original_authorize = ActionPolicy.authorize

    async def authorize(self, item, tid):
        permit = await original_authorize(self, item, tid)
        assert permit["status"] == "ask"
        read_prepared.set()
        return permit

    async def first(*_):
        yield StreamEvent("tool_call_complete", index=0, tool_call=call)
        await finish_stream.wait()
        yield StreamEvent("response_complete", reply=ModelReply(
            Message("assistant", "", [call]), Usage(5, 5), "tool_calls",
        ))

    async def second(*_):
        yield StreamEvent("response_complete", reply=ModelReply(
            Message("assistant", "已改为讨论方法。"), Usage(8, 5), "stop",
        ))

    provider = ControlledStreamProvider([first, second])
    monkeypatch.setattr(ActionPolicy, "authorize", authorize)
    monkeypatch.setattr("cira.host.create_provider", lambda _: provider)
    monkeypatch.setattr("cira.agent.workspace_tools.workspace_registry", lambda *a, **k: registry)

    async def scenario():
        runtime.submit(sid, "读文件", request_id="original")
        await asyncio.wait_for(read_prepared.wait(), 3)
        target = runtime.steering_state(sid)
        runtime.submit(sid, "改为讨论方法", mode="steer", request_id="revision",
                       expected_task_id=target["task_id"], expected_turn_id=target["turn_id"])
        finish_stream.set()
        await asyncio.wait_for(runtime.running[sid], 3)

    asyncio.run(scenario())
    assert runtime.submissions.read(sid, "original")["status"] == "steered"
    assert runtime.submissions.read(sid, "revision")["status"] == "completed"
    assert projects.sessions.snapshot(sid)["intents"][0]["status"] == "cancelled_before_dispatch"
    assert [a["status"] for a in ActionPolicy(service, sid).list()] == ["cancelled"]
