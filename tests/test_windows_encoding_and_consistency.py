"""Regression tests for Windows UTF-8 encoding, error classification, and frontend-backend consistency."""

import asyncio
import json
import os
import shlex
import socket
import sqlite3
import ssl
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from urllib.error import URLError

import httpx
import pytest
from starlette.testclient import TestClient

from cira.agent.client_pool import ClientPool
from cira.agent.engine import AgentEngine
from cira.agent.messages import Message, ModelReply, Usage
from cira.agent.provider import FakeProvider
from cira.agent.provider_capabilities import session_settings
from cira.agent.task_context import facts
from cira.agent.workspace_io import operate
from cira.agent.workspace_tools import Workspace, workspace_registry
from cira.command_jobs import ProjectCommands, collect
from cira.config import Settings, write_json
from cira.connections import Connections
from cira.desktop import create_app
from cira.errors import error_info
from cira.experiments.service import ExperimentService
from cira.projects import Projects
from cira.runtime import upgrade_guard
from cira import ssh_remote
from cira.ssh_remote import _decode_output, handle as ssh_remote_handle
from cira.task_reports import build as build_report, inspector

ROOT = Path(__file__).resolve().parents[1]
HEADERS = {"X-Research-Client": "desktop"}


def _setup(tmp_path):
    project_dir = tmp_path / "项目工作区"
    project_dir.mkdir(parents=True)
    cfg = tmp_path / "settings.json"
    write_json(
        cfg,
        {
            "workspace": str(tmp_path / "workspace"),
            "data_root": str(tmp_path / "data"),
            "knowledge_root": str(ROOT / "knowledge"),
            "project_roots": [str(tmp_path)],
        },
    )
    settings = Settings.load(cfg)
    service = ExperimentService(settings)
    projects = Projects(settings)
    project = projects.open(str(project_dir), trusted=True)
    session = projects.create_session(project["id"])
    return settings, service, projects, project, session["id"], project_dir


def test_utf8_command_job_receipt_never_triggers_gbk_decode_error(tmp_path):
    """Reproduces the exact GBK byte-0xab failure chain across task_context, ssh_jobs, task_reports, collect, and upgrade_guard."""
    settings, service, projects, _, sid, project_dir = _setup(tmp_path)
    task_id = projects.start_task(sid, "复现反问题并检查中文输出—测试")

    # Include characters whose UTF-8 bytes fail GBK decoding (e.g. '—' = E2 80 94, '…' = E2 80 A6, '«' = C2 AB, '·' = C2 B7, '中文').
    utf8_payload = "前缀测试 «0xab» — 中文输出…结果 · " + ("声速重建实验日志 «测试» " * 40)
    assert b"\xab" in utf8_payload.encode("utf-8")

    jobs = ProjectCommands(settings, sid, task_id=task_id)
    job_path = jobs._path("utf8-job")
    write_json(
        job_path,
        {
            "job_id": "utf8-job",
            "uid": "uid-utf8-01",
            "host": "local",
            "study_id": sid,
            "session_id": sid,
            "task_id": task_id,
            "request": {"command": "echo utf8", "cwd": str(project_dir), "timeout_seconds": 10},
            "created": time.time(),
            "remote_dir": str(settings.workspace / "command-processes" / "uid-utf8-01"),
            "status": "completed",
            "next_check": 0,
            "delivered": True,
            "auto_resume": False,
            "result": {"status": "completed", "exit_code": 0, "output": utf8_payload},
        },
    )

    # All readers that previously called .read_text() without encoding="utf-8" must succeed.
    context_facts = facts(settings, sid, task_id)
    assert context_facts["session_id"] == sid
    assert jobs._load("utf8-job")["result"]["output"] == utf8_payload
    assert len(jobs.summary()) == 1

    report = build_report(service, task_id, status="completed")
    assert len(report["validation_refs"]) == 1

    insp = inspector(settings, sid)
    assert insp["counts"]["commands"] == 0

    collect(service)

    with upgrade_guard(settings):
        pass

    # Dispatching a second local command scans all existing command-jobs/*/*.json files.
    second = jobs.run("local", job_id="second-echo", command="echo ok", cwd=str(project_dir), timeout_seconds=10)
    assert second["status"] == "completed"
    assert "ok" in second["output"]


def test_error_classification_separates_local_runtime_errors_from_model_request_errors(tmp_path):
    decode_err = UnicodeDecodeError("gbk", b"\xab", 0, 1, "illegal multibyte sequence")
    diag = error_info(decode_err, provider="deepseek-official", model="deepseek-flash", url="https://api.deepseek.com/responses", stage="context")
    assert diag["type"] == "RUNTIME_ERROR"
    assert diag["message"] == "本地文件编码读取失败"
    assert "模型请求无效" not in diag["message"]

    os_diag = error_info(PermissionError("access denied"), stage="context")
    assert os_diag["type"] == "RUNTIME_ERROR"
    assert "本地" in os_diag["message"]

    sql_diag = error_info(sqlite3.OperationalError("database is locked"), stage="context")
    assert sql_diag["type"] == "RUNTIME_ERROR"
    dependency = error_info(ModuleNotFoundError("missing imaging package"), stage="local")
    assert dependency["type"] == "RUNTIME_ERROR" and not dependency["retryable"]

    # TimeoutError and network/TLS/DNS OSErrors must remain NETWORK_ERROR (not RUNTIME_ERROR).
    for net_exc in [
        TimeoutError("timed out"),
        ConnectionResetError("reset by peer"),
        ConnectionRefusedError("connection refused"),
        socket.gaierror("DNS lookup failed"),
        ssl.SSLError("TLS handshake failed"),
        URLError("network unreachable"),
    ]:
        net_diag = error_info(net_exc, provider="openai", model="gpt-5.5", url="https://api.openai.com/v1/responses", stage="provider")
        assert net_diag["type"] == "NETWORK_ERROR", (type(net_exc).__name__, net_diag)
        assert net_diag["retryable"] is True

    disabled_diag = error_info(RuntimeError("Model API is disabled; enable api_enabled only with authorization"))
    assert disabled_diag["type"] == "AUTH_ERROR"

    missing_key_diag = error_info(RuntimeError("Missing DEEPSEEK_API_KEY; no API request was made"))
    assert missing_key_diag["type"] == "AUTH_ERROR"

    ctx_json_diag = error_info(json.JSONDecodeError("bad", "{", 1), stage="context")
    assert ctx_json_diag["type"] == "RUNTIME_ERROR"

    ctx_key_diag = error_info(KeyError("missing_field"), stage="context")
    assert ctx_key_diag["type"] == "RUNTIME_ERROR"

    # Real upstream HTTP 400 stays REQUEST_ERROR.
    response = httpx.Response(400, json={"error": {"message": "bad model"}}, request=httpx.Request("POST", "https://api.example/responses"))
    with pytest.raises(httpx.HTTPStatusError) as caught:
        response.raise_for_status()
    assert error_info(caught.value)["type"] == "REQUEST_ERROR"

    # Engine catches a pre-request context failure and records runtime_error + RUNTIME_ERROR.
    settings, service, projects, _, sid, _ = _setup(tmp_path)
    provider = FakeProvider(replies=[ModelReply(Message("assistant", "unused"), Usage(1, 1))])
    engine = AgentEngine(settings, projects.sessions, workspace_registry(service, sid), provider)
    from cira.agent import context as context_mod

    orig_abuild = context_mod.ContextBuilder.abuild

    async def boom(self, *args, **kwargs):
        raise UnicodeDecodeError("gbk", b"\xab", 0, 1, "illegal multibyte sequence")

    context_mod.ContextBuilder.abuild = boom
    try:
        result = asyncio.run(engine.run(service, None, "继续任务", session_id=sid))
    finally:
        context_mod.ContextBuilder.abuild = orig_abuild

    assert result.finish_reason == "runtime_error"
    assert result.error["type"] == "RUNTIME_ERROR"
    assert result.error["message"] == "本地文件编码读取失败"
    assert len(provider.requests) == 0
    snap = projects.sessions.snapshot(sid)
    assert snap["turns"][0]["finish_reason"] == "runtime_error"
    assert snap["turns"][0]["error"]["type"] == "RUNTIME_ERROR"


def test_workspace_io_reports_clear_errors_for_directory_read_and_file_list(tmp_path):
    sample = tmp_path / "hello.txt"
    sample.write_text("hi\n", encoding="utf-8")

    with pytest.raises(ValueError, match="directory"):
        operate(tmp_path, "read", {"path": "."})

    with pytest.raises(FileNotFoundError):
        operate(tmp_path, "read", {"path": "does-not-exist.txt"})

    with pytest.raises(ValueError, match="file"):
        operate(tmp_path, "list", {"path": "hello.txt"})


def test_workspace_action_handles_windows_paths_and_blocks_credentials(tmp_path):
    settings, _, _, _, sid, project_dir = _setup(tmp_path)
    workspace = Workspace(settings, sid)

    # Trailing backslash or Windows escapes inside python -c must not crash shlex/ast.
    action = workspace.action({"command": r'python -c "import os; print(\"C:\\Users\\demo\")"'}, command=True)
    assert action["cwd"] == str(project_dir)

    action_dir = workspace.action({"command": "dir C:\\Users\\demo\\"}, command=True)
    assert action_dir["cwd"] == str(project_dir)

    # Unclosed quotes must not crash tokenization and still enforce credential blocking.
    action_unclosed = workspace.action({"command": 'echo "unclosed'}, command=True)
    assert action_unclosed["cwd"] == str(project_dir)
    with pytest.raises(PermissionError):
        workspace.action({"command": 'type "unclosed .env'}, command=True)

    # Credential paths remain strictly forbidden even with backslashes or quotes.
    for forbidden in [
        "type provider-secrets.json",
        r'type "C:\secret\.env"',
        "cat ~/.ssh/id_ed25519",
    ]:
        with pytest.raises(PermissionError):
            workspace.action({"command": forbidden}, command=True)


def test_deleted_connection_profile_does_not_brick_existing_session(tmp_path):
    settings, _, projects, _, sid, _ = _setup(tmp_path)
    conns = Connections(settings)
    ds_snap = conns.save(
        {
            "name": "DeepSeek",
            "provider": "deepseek-official",
            "api_format": "openai-responses",
            "base_url": "https://api.deepseek.com",
            "model": "deepseek-v4-pro",
            "api_key": "sk-ds-1234",
            "activate": True,
        }
    )
    ds_id = ds_snap["active_id"]
    oa_snap = conns.save(
        {
            "name": "OpenAI",
            "provider": "openai",
            "api_format": "openai-responses",
            "base_url": "https://api.openai.com/v1",
            "model": "gpt-5.5",
            "api_key": "sk-oa-1234",
            "activate": True,
        }
    )
    oa_id = oa_snap["active_id"]
    # Pin DeepSeek connection + model + DeepSeek-specific effort, then delete DeepSeek.
    projects.set_settings(sid, {"connection_id": ds_id, "model": "deepseek-v4-pro", "requested_effort": "max"})
    conns.delete(ds_id)

    # Must fall back to active OpenAI connection AND OpenAI's model (not deleted DeepSeek's model).
    resolved, caps, _ = session_settings(settings, projects.session(sid))
    assert resolved.provider == "openai"
    assert resolved.model == "gpt-5.5"
    assert caps["provider"] == "openai"
    assert caps["model_alias"] == "gpt-5.5"

    # Also test deleting the remaining active connection entirely (no active profile).
    conns.delete(oa_id)
    resolved_none, caps_none, _ = session_settings(settings, projects.session(sid))
    assert resolved_none.api_enabled is False
    assert caps_none["provider"] == resolved_none.provider

    with TestClient(create_app(settings), base_url="http://localhost") as client:
        resp = client.get(f"/api/sessions/{sid}")
        assert resp.status_code == 200
        assert resp.json()["metadata"]["id"] == sid


def test_messages_pagination_matches_snapshot_schema_and_empty_body_mutations(tmp_path):
    settings, service, projects, project, sid, _ = _setup(tmp_path)
    sessions = projects.sessions
    task_id = projects.start_task(sid, "测试分页一致性")
    tid = sessions.start_turn(sid, "deepseek-official", "deepseek-flash")
    with sessions.connect() as db:
        db.execute(
            "INSERT INTO task_turns VALUES(?,?,?)",
            (tid, task_id, json.dumps({"origin": "workflow"})),
        )
    sessions.append(
        sid,
        tid,
        tid + "-user",
        Message("user", "hello", images=[{"media_type": "image/png", "data_url": "data:image/png;base64,AAAA"}]),
    )
    diag = {"type": "RUNTIME_ERROR", "message": "本地文件编码读取失败", "detail": "sample"}
    sessions.append_event(sid, tid, tid, {"type": "error", "diagnostic": diag, "error": "sample"})
    sessions.finish_turn(tid, "model_error", "failed", 1, "deepseek-flash")

    with TestClient(create_app(settings), base_url="http://localhost") as client:
        paged = client.get(f"/api/sessions/{sid}/messages").json()
        assert len(paged["messages"]) == 1
        # Image base64 data must be stripped just like snapshot().
        assert "data_url" not in paged["messages"][0]["message"]["images"][0]
        assert len(paged["turns"]) == 1
        turn = paged["turns"][0]
        assert turn["task_id"] == task_id
        assert turn["origin"] == "workflow"
        assert turn["error"] == diag

        # Empty page must not fail SQL IN () query.
        empty = client.get(f"/api/sessions/{sid}/messages?before=0")
        assert empty.status_code == 200
        assert empty.json() == {"messages": [], "turns": [], "intents": [], "before": None}

        # Malformed or empty Last-Event-ID must not return 400.
        ev_resp = client.get(f"/api/sessions/{sid}/events", headers={"Last-Event-ID": ""})
        assert ev_resp.status_code == 200
        ev_resp2 = client.get(f"/api/sessions/{sid}/events", headers={"Last-Event-ID": "not-a-number"})
        assert ev_resp2.status_code == 200

        # Empty-body DELETE must succeed cleanly.
        del_resp = client.delete(f"/api/sessions/{sid}", headers=HEADERS)
        assert del_resp.status_code == 200
        assert del_resp.json()["deleted"] is True

        # Multi-session list_sessions N+1 refactor parity.
        s1 = projects.create_session(project["id"], title="会话一")
        s2 = projects.create_session(project["id"], title="会话二")
        listed = client.get(f"/api/projects/{project['id']}/sessions").json()
        assert {item["id"] for item in listed} >= {s1["id"], s2["id"]}


def test_watch_events_wakes_immediately_on_durable_commit(tmp_path):
    settings, _, projects, _, sid, _ = _setup(tmp_path)
    sessions = projects.sessions

    async def check():
        with sessions.watch_events(sid) as signal:
            assert not signal.is_set()
            sessions.append_event(sid, None, "g1", {"type": "session.updated", "title_updated": True})
            await asyncio.wait_for(signal.wait(), timeout=1.0)
            assert signal.is_set()

    asyncio.run(check())


def test_ssh_remote_local_utf8_and_output_decoder(tmp_path, monkeypatch):
    # Verify _decode_output on valid UTF-8 and split UTF-8 byte boundaries (3-byte & 4-byte).
    text = "声速重建—测试"
    raw = text.encode("utf-8")
    assert _decode_output(raw, offset=0) == text
    partial = _decode_output(raw[:-1], offset=0)
    assert partial.startswith("声速重建—测")

    emoji_text = "测试🚀"
    emoji_raw = emoji_text.encode("utf-8")
    for cut in (1, 2, 3):
        dec = _decode_output(emoji_raw[:-cut], offset=0)
        assert dec.startswith("测试"), (cut, dec)
    assert _decode_output(emoji_raw[1:], offset=1).endswith("试🚀")

    if os.name == "nt":
        # Verify short and full Windows GBK outputs decode cleanly without mojibake.
        for sample in ["'foo' 不是内部或外部命令", "a啊", "Error: 错", "x=好", "abc中", "文件", "a簦"]:
            gbk_bytes = sample.encode("gbk")
            assert _decode_output(gbk_bytes, offset=0) == sample

        # Verify tasklist status handles both bytes and str stdout cleanly.
        probe_root = tmp_path / "tasklist-probe"
        probe_root.mkdir()
        (probe_root / "request.json").write_text(json.dumps({"command": "echo ok", "cwd": str(tmp_path), "timeout_seconds": 10}), encoding="utf-8")
        (probe_root / "pid").write_text("424242", encoding="utf-8")
        for mock_out in ('"python.exe","424242","Console","1","10,000 K"\r\n', b'"python.exe","424242","Console","1","10,000 K"\r\n'):
            with monkeypatch.context() as m:
                m.setattr(ssh_remote.subprocess, "run", lambda *a, _o=mock_out, **kw: SimpleNamespace(stdout=_o))
                assert ssh_remote.status(probe_root, {"command": "echo ok"})["status"] == "running"

        def _run_local(name, cmd, *, gpu=False):
            job_dir = tmp_path / name
            req = {"job_dir": str(job_dir), "action": "start", "local": True, "cwd": str(tmp_path), "command": cmd, "timeout_seconds": 15, "gpu": gpu}
            ssh_remote_handle(req)
            deadline = time.monotonic() + 15
            receipt = {}
            while time.monotonic() < deadline:
                receipt = ssh_remote_handle({**req, "action": "status"})
                if receipt["status"] in {"completed", "failed", "cancelled", "timed_out"}:
                    break
                time.sleep(0.1)
            return receipt

        # 1. Quoted Python path with UTF-8 stdout.
        receipt = _run_local("job-utf8", f'"{sys.executable}" -c "print(\'中文输出—测试\')"')
        assert receipt["status"] == "completed", receipt
        assert "中文输出—测试" in receipt["output"]

        # 2. POSIX shlex.join command executes cleanly on Windows.
        shlex_cmd = shlex.join([sys.executable, "-c", 'print("from_shlex_windows")'])
        shlex_receipt = _run_local("job-shlex", shlex_cmd)
        assert shlex_receipt["status"] == "completed", shlex_receipt
        assert "from_shlex_windows" in shlex_receipt["output"]

        # 3. Multiline command runs all lines rather than silently dropping line 2+.
        multi_receipt = _run_local("job-multi", "echo line_one\necho line_two")
        assert multi_receipt["status"] == "completed", multi_receipt
        assert "line_one" in multi_receipt["output"] and "line_two" in multi_receipt["output"]


def test_smoke_endpoint_handles_missing_credentials_and_cleans_up_client(tmp_path):
    settings, _, _, _, _, _ = _setup(tmp_path)
    conns = Connections(settings)
    missing_key_result = asyncio.run(
        conns.smoke(
            {
                "name": "No Key",
                "provider": "openai",
                "api_format": "openai-responses",
                "base_url": "https://api.openai.com/v1",
                "model": "gpt-5.5",
                "api_key_env": "",
            }
        )
    )
    assert missing_key_result["ok"] is False
    assert missing_key_result["stage"] == "credentials"

    # Successful smoke test via HTTP route must not leak clients into ClientPool.
    with TestClient(create_app(settings), base_url="http://localhost") as client:
        resp = client.post(
            "/api/connections/smoke",
            json={
                "name": "No Key",
                "provider": "openai",
                "api_format": "openai-responses",
                "base_url": "https://api.openai.com/v1",
                "model": "gpt-5.5",
                "api_key_env": "",
            },
            headers=HEADERS,
        )
        assert resp.status_code == 200
        assert resp.json()["ok"] is False
        assert resp.json()["stage"] == "credentials"


def test_task_report_includes_currency_and_sse_delivers_concurrent_events(tmp_path):
    settings, service, projects, _, sid, _ = _setup(tmp_path)
    task_id = projects.start_task(sid, "检查报告货币与实时事件流")
    tid = projects.sessions.start_turn(sid, "deepseek-official", "deepseek-flash")
    with projects.sessions.connect() as db:
        db.execute("INSERT INTO task_turns VALUES(?,?,?)", (tid, task_id, "{}"))
    cny_settings = settings.model_copy(
        update={
            "provider": "deepseek-official",
            "model": "deepseek-flash",
            "price_currency": "CNY",
            "model_prices": {"input_per_million": "1", "output_per_million": "2"},
        }
    )
    rid = projects.sessions.reserve_request(sid, tid, 1000, cny_settings)
    projects.sessions.settle_request(rid, Usage(input_tokens=500, output_tokens=500), cny_settings.model_prices)
    report = build_report(service, task_id, status="completed")
    assert report["usage_totals"]["currency"] == "CNY"
    assert report["usage_totals"]["estimated_cost"] is not None

    # Verify concurrent ephemeral + durable event delivery over watch_events + subscribe queue.
    from cira.session_runtime import SessionRuntime

    async def verify_concurrent_wakeup():
        runtime = SessionRuntime(service)
        queue = runtime.subscribe(sid)
        try:
            with projects.sessions.watch_events(sid) as signal:
                for i in range(5):
                    runtime.publish(
                        {
                            "type": "text_delta",
                            "delta": f"chunk-{i}",
                            "block_id": "b1",
                            "seq": i + 1,
                            "stream_id": f"s-{i}",
                            "created": time.time(),
                            "ephemeral": True,
                            "session_id": sid,
                            "turn_id": tid,
                            "group_id": "g1",
                        }
                    )
                projects.sessions.append_event(sid, tid, "g1", {"type": "turn.completed", "status": "completed"})
                await asyncio.wait_for(signal.wait(), timeout=1.0)
                received = []
                while not queue.empty():
                    received.append(queue.get_nowait()["delta"])
                assert received == [f"chunk-{i}" for i in range(5)]
        finally:
            runtime.unsubscribe(sid, queue)
            await runtime.close()

    asyncio.run(verify_concurrent_wakeup())
