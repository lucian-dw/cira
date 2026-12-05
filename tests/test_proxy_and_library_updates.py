"""Tests for local proxy auto-detection/memory, forward-compatible config, and incremental library updates."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import socket
import threading

import httpx
import pytest

from cira import libraries as libraries_mod
from cira import library_installer, net_proxy
from cira.agent import web_http
from cira.config import Settings
from cira.libraries import Libraries
from cira.scientific_store import Records


def _start_dummy_tcp_listener():
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", 0))
    srv.listen(4)
    port = srv.getsockname()[1]
    stop = threading.Event()

    def accept_loop():
        srv.settimeout(0.1)
        while not stop.is_set():
            try:
                conn, _ = srv.accept()
                conn.close()
            except socket.timeout:
                continue
            except OSError:
                break

    th = threading.Thread(target=accept_loop, daemon=True)
    th.start()
    return srv, port, stop, th


def test_net_proxy_route_memory_and_graceful_degradation(tmp_path, monkeypatch):
    net_proxy.configure_route_store(tmp_path)
    monkeypatch.delenv("HTTP_PROXY", raising=False)
    monkeypatch.delenv("HTTPS_PROXY", raising=False)
    monkeypatch.delenv("ALL_PROXY", raising=False)
    monkeypatch.delenv("http_proxy", raising=False)
    monkeypatch.delenv("https_proxy", raising=False)
    monkeypatch.delenv("all_proxy", raising=False)
    monkeypatch.setattr("urllib.request.getproxies", lambda: {})

    srv, port, stop, th = _start_dummy_tcp_listener()
    try:
        proxy_url = f"http://127.0.0.1:{port}"
        net_proxy.remember_proxy_host("github.com", proxy_url)
        assert (tmp_path / "network-routes.json").is_file()
        assert net_proxy.host_prefers_proxy("github.com") is True
        assert net_proxy.host_prefers_proxy("api.github.com") is True
        assert net_proxy.host_prefers_proxy("arxiv.org") is False
        assert net_proxy.preferred_proxy_for_host("github.com") == proxy_url

        overlay = net_proxy.proxy_env_overlay({}, probe_ports=False)
        assert overlay["HTTPS_PROXY"] == proxy_url
        assert "127.0.0.1" in overlay["NO_PROXY"] and "localhost" in overlay["NO_PROXY"]
    finally:
        stop.set()
        srv.close()
        th.join(timeout=2)

    # Once the local proxy port stops listening, preferred_proxy_for_host degrades cleanly to None.
    monkeypatch.setattr(net_proxy, "COMMON_LOCAL_PROXY_PORTS", ())
    assert net_proxy.preferred_proxy_for_host("github.com") is None


def test_web_http_auto_falls_back_to_local_proxy_and_remembers_host(tmp_path, monkeypatch):
    net_proxy.configure_route_store(tmp_path)
    monkeypatch.setattr(web_http, "has_outbound_proxy", lambda _u: False)
    monkeypatch.setattr(net_proxy, "env_or_system_proxy", lambda: None)
    monkeypatch.setattr(net_proxy, "discover_candidate_proxies", lambda **_kw: ["http://127.0.0.1:17890"])
    monkeypatch.setattr(net_proxy, "is_proxy_reachable", lambda url, timeout=0.08: url == "http://127.0.0.1:17890")

    calls: list[str | None] = []

    async def fake_execute(url, *, proxy_url=None, **kwargs):
        calls.append(proxy_url)
        if proxy_url is None:
            raise httpx.ConnectTimeout("direct timed out")
        return web_http.WebResponse(
            url=url,
            final_url=url,
            status_code=200,
            content_type="text/html",
            body=b"<html>ok</html>",
        )

    monkeypatch.setattr(web_http, "_execute_fetch", fake_execute)

    # First call: direct fails -> auto-discovers local proxy -> succeeds & persists github.com route.
    resp1 = asyncio.run(web_http.fetch_bytes("https://github.com/lucian-dw/cira"))
    assert resp1.status_code == 200
    assert calls == [None, "http://127.0.0.1:17890"]
    assert net_proxy.host_prefers_proxy("github.com") is True

    # Second call: goes straight to remembered proxy with zero direct timeout wasted!
    calls.clear()
    resp2 = asyncio.run(web_http.fetch_bytes("https://github.com/lucian-dw/cira"))
    assert resp2.status_code == 200
    assert calls == ["http://127.0.0.1:17890"]

    # Arbitrary non-research host must NEVER be routed through fallback proxy (SSRF boundary).
    calls.clear()
    with pytest.raises(httpx.ConnectTimeout):
        asyncio.run(web_http.fetch_bytes("https://unknown-private.example.org/secret"))
    assert calls == [None]


def test_local_ssh_remote_preserves_proxy_env_for_git_and_pip(tmp_path, monkeypatch):
    from cira import ssh_remote

    captured_env = {}

    class DummyProc:
        pid = 12345

    def fake_popen(argv, *, env=None, **kwargs):
        captured_env.update(env or {})
        return DummyProc()

    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:12000")
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:12000")
    monkeypatch.setattr(ssh_remote.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(ssh_remote, "status", lambda *a, **kw: {"status": "running"})

    ssh_remote.handle({
        "job_dir": str(tmp_path / "job"),
        "local": True,
        "action": "start",
        "command": "git clone https://github.com/lucian-dw/cira.git",
        "cwd": str(tmp_path),
        "timeout_seconds": 30,
    })
    assert captured_env.get("HTTPS_PROXY") == "http://127.0.0.1:12000"
    assert captured_env.get("HTTP_PROXY") == "http://127.0.0.1:12000"
    assert "127.0.0.1" in captured_env.get("NO_PROXY", "")


def test_settings_forward_compatible_with_future_version_keys(tmp_path):
    ws = tmp_path / "workspace"
    ws.mkdir()
    (ws / "ssh-hosts.json").write_text(
        json.dumps({"gpu": {"destination": "lab@gpu.edu", "future_v2_tunnel_opt": True}}),
        encoding="utf-8",
    )
    cfg = tmp_path / "config.json"
    cfg.write_text(
        json.dumps({
            "workspace": "workspace",
            "data_root": "data",
            "knowledge_root": "knowledge",
            "config_schema_version": 2,
            "future_v2_feature_toggle": True,
            "unknown_nested_v1_1": {"a": 1},
        }),
        encoding="utf-8",
    )
    settings = Settings.load(cfg)
    assert settings.config_schema_version == 2
    assert "gpu" in settings.ssh_hosts
    assert settings.ssh_hosts["gpu"].destination == "lab@gpu.edu"


def test_library_check_updates_and_incremental_plan_reuse(tmp_path, monkeypatch):
    cfg = tmp_path / "config.json"
    cfg.write_text(
        json.dumps({"workspace": "workspace", "data_root": "data", "knowledge_root": "knowledge"}),
        encoding="utf-8",
    )
    settings = Settings.load(cfg)
    libs = Libraries(settings)
    records = Records(settings)

    personal_repo = tmp_path / "my-personal-imaging-lab"
    personal_repo.mkdir()
    old_sha = "5a0f353527127916d2540b31717c1fd0c542e06a"
    new_sha = "abcdef1234567890abcdef1234567890abcdef12"

    records.put("library_runtime", "rt-ct-1", {
        "library_id": "ct",
        "environment_id": "local",
        "profile": "base",
        "python_executable": str(tmp_path / "venv/bin/python"),
        "status": "ready",
    })
    records.put("binding", "ct", {
        "library_id": "ct",
        "repository_url": "https://github.com/apricity093/imaging-lab.git",
        "source_checkout": str(personal_repo),
        "source_path": str(settings.workspace / "sources/ct/sha256-old"),
        "source_revision": "sha256-old",
        "upstream_revision": old_sha,
        "python_executable": str(tmp_path / "venv/bin/python"),
        "profile": "base",
        "runtime_id": "rt-ct-1",
        "target_device": "cpu",
        "status": "ready",
    })

    monkeypatch.setattr(
        libraries_mod,
        "_fetch_upstream_head",
        lambda url: {"revision": new_sha, "message": "Add FISTA-Net solver", "date": "2026-12-05"},
    )
    check = libs.check_updates("local")
    assert check["updates"]["ct"]["has_update"] is True
    assert check["updates"]["ct"]["latest_revision"] == new_sha
    assert check["updates"]["ct"]["latest_message"] == "Add FISTA-Net solver"

    plan = libs.plan("ct", mode="update", target_revision=new_sha)
    assert plan["mode"] == "update"
    assert plan["environment_mode"] == "reuse"
    assert plan["python_executable"] == str(tmp_path / "venv/bin/python")
    assert plan["source_revision"] == new_sha
    assert "update_source" in plan["operations"]
    assert "sync_dependencies" in plan["operations"]
    assert "create_environment" not in plan["operations"]
    # Personal repo outside CIRA's managed external/ must NEVER be mutated in place.
    assert Path(plan["source_path"]) != personal_repo.resolve()
    assert "external" in Path(plan["source_path"]).parts


def test_delta_requirements_installs_only_missing_or_outdated_packages(tmp_path, monkeypatch):
    source = tmp_path / "lib"
    source.mkdir()
    (source / "pyproject.toml").write_text(
        '[project]\nname = "demo-lib"\nversion = "0.2.0"\nrequires-python = ">=3.11"\n'
        'dependencies = ["torch>=2.0", "numpy>=1.26", "einops>=0.8"]\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(
        library_installer,
        "_inspect_runtime",
        lambda _exe: {
            "python_version": "3.12.5",
            "runtime_roots": [],
            "dependency_paths": [],
            "packages": {"torch": "2.4.1", "numpy": "1.26.4"},
        },
    )
    missing = library_installer.delta_requirements("python", source, "base")
    assert missing == ["einops>=0.8"]
