import json
import sys

import pytest

from cira import native_app, runtime


def test_startup_failure_is_visible_in_logo_page():
    loading = (native_app.Path(native_app.__file__).parent / "resources/startup.html").read_text(encoding="utf-8")
    page = native_app.startup_error(loading, RuntimeError("config <missing>"))
    assert 'role="alert"' in page
    assert "config &lt;missing&gt;" in page
    assert "config <missing>" not in page


def test_bootstrap_preserves_config_workspace_and_knowledge(tmp_path, monkeypatch):
    seed = tmp_path / "seed"
    seed.mkdir()
    (seed / "card.json").write_text('{"seed": true}')
    monkeypatch.setattr(native_app, "seed_directory", lambda: seed)
    support = tmp_path / "support"
    config = native_app.bootstrap(support)
    values = json.loads(config.read_text())
    assert values["api_enabled"] is False and values["backend_roots"] == {}
    assert (support / "workspace").is_dir()
    values["workspace"] = str(tmp_path / "existing-research")
    config.write_text(json.dumps(values))
    (support / "knowledge/card.json").write_text("researcher revision")
    native_app.bootstrap(support)
    assert json.loads(config.read_text())["workspace"] == values["workspace"]
    assert (support / "knowledge/card.json").read_text() == "researcher revision"


@pytest.mark.parametrize("value", ["https://example.com", "file:///tmp/index.html", "http://user:key@localhost:8791", "http://localhost:8791/?key=secret", "http://localhost:8791/other", "http://localhost:90000"])
def test_connection_rejects_non_loopback_or_embedded_credentials(value):
    with pytest.raises(ValueError):
        native_app.connection_url(value)


def test_frozen_process_dispatch(monkeypatch):
    assert runtime.python_command("cira.cli", "--help")[1:] == ["-m", "cira.cli", "--help"]
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert runtime.python_command("cira.cli", "--help")[1:] == ["--module", "cira.cli", "--help"]
    with pytest.raises(ValueError):
        runtime.python_command("untrusted_plugin")
    with pytest.raises(SystemExit):
        runtime.dispatch_module(["--module", "untrusted_plugin"])


def test_frozen_command_worker_uses_owned_entry_and_missing_receipt_fails(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from cira import ssh_remote
    request = {'job_dir':str(tmp_path/'launch'), 'local':True, 'action':'start',
               'command':'echo ready', 'cwd':str(tmp_path), 'timeout_seconds':10}
    calls = []
    with monkeypatch.context() as patch:
        patch.setattr(sys, 'frozen', True, raising=False)
        patch.setattr(ssh_remote.subprocess, 'Popen', lambda argv, **kw: calls.append(argv) or SimpleNamespace(pid=99999999))
        patch.setattr(ssh_remote, 'status', lambda *a: {'status':'running'})
        ssh_remote.handle(request)
    assert calls[0][1:4] == ['--module', 'cira.ssh_remote', '--worker']
    root = tmp_path/'launch'
    (root/'worker.log').write_text('Worker startup failed')
    result = ssh_remote.status(root, request)
    assert result['status'] == 'failed' and 'Worker startup failed' in result['error']
    assert json.loads((root/'result.json').read_text())['status'] == 'failed'
    (root/'result.json').unlink()
    def finished_during_check(*args, **kwargs):
        (root/'result.json').write_text(json.dumps({'status':'cancelled', 'exit_code':None}))
        return SimpleNamespace(stdout='')
    monkeypatch.setattr(ssh_remote.subprocess, 'run', finished_during_check)
    assert ssh_remote.status(root, request)['status'] == 'cancelled'


def test_local_service_owns_fresh_port_and_stops_without_worker(tmp_path):
    config = native_app.bootstrap(tmp_path / "support")
    service = native_app.LocalRuntime(config, start_worker=False)
    try:
        url = service.start()
        system = native_app.inspect_server(url)
        assert system["workspace"] == str(tmp_path / "support/workspace")
        assert not system["worker"]["running"]
        assert system["api_enabled"] is False
    finally:
        service.stop()
    assert not service.thread.is_alive()


def test_saved_remote_workspace_reopens_with_owned_connection(tmp_path, monkeypatch):
    from types import SimpleNamespace
    profile = {"id": "im2", "name": "im2"}
    calls = []
    manager = SimpleNamespace(
        snapshot=lambda: {"profiles": [profile]},
        connect=lambda config: calls.append(config) or {"url": "http://127.0.0.1:12345"},
        status=lambda: {"hostname": "im2"},
    )
    desktop = native_app.Desktop(tmp_path, tmp_path / "config.json", remote=manager)
    monkeypatch.setattr(desktop, "_show", lambda url, title: calls.append((url, title)))
    desktop.connect({"mode": "remote", "profile_id": "im2"})
    assert calls == [profile, ("http://127.0.0.1:12345", f"{native_app.DISPLAY_NAME} · im2")]
    assert json.loads((tmp_path / "desktop.json").read_text()) == {"mode": "remote", "profile_id": "im2"}


@pytest.mark.parametrize("platform,env,ending", [
    ("darwin", {}, "Library/Application Support/CIRA"),
    ("win32", {"LOCALAPPDATA": "/user/local"}, "/user/local/CIRA"),
    ("linux", {"XDG_DATA_HOME": "/user/data"}, "/user/data/CIRA"),
])
def test_native_platform_paths_and_renderers(monkeypatch, platform, env, ending):
    monkeypatch.setattr(sys, "platform", platform)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    assert native_app.support_directory().as_posix().endswith(ending)
    assert native_app.renderer() == {"darwin": "cocoa", "win32": "edgechromium", "linux": "qt"}[platform]


def test_bridge_revokes_on_remote_navigation_and_requires_capability():
    class Window:
        _js_api = object()
        destroyed = False
        url = "about:blank"
        def get_current_url(self):
            return self.url
        def destroy(self):
            self.destroyed = True
    class Desktop:
        def snapshot(self):
            return {"profiles": []}
    api = native_app.ConnectionAPI(Desktop(), "private-capability")
    api._window = Window()
    assert api.snapshot("private-capability") == {"profiles": []}
    with pytest.raises(PermissionError):
        api.snapshot("guess")
    api._guard_navigation()  # Initial trusted HTML document.
    api._window.url = "http://127.0.0.1:8791/"
    api._guard_navigation()
    api._close_untrusted()
    assert api._window.destroyed and api._window._js_api is None
    with pytest.raises(PermissionError):
        api.snapshot("private-capability")


def test_setup_operations_are_nonblocking_serial_and_never_persist_password(tmp_path, monkeypatch):
    import threading
    import time
    entered, release = threading.Event(), threading.Event()
    class Remote:
        def snapshot(self):
            return {"profiles": [], "status": {"connected": False}}
        def connect(self, config, password="", fingerprint=None):
            assert password == "one-time-password" and fingerprint == "SHA256:confirmed"
            entered.set()
            assert release.wait(3)
            return {"url": "http://127.0.0.1:43210", "profile_id": "lab"}
        def disconnect(self):
            pass
    monkeypatch.setattr(native_app, "inspect_server", lambda url: {"runtime": "owned-python"})
    desktop = native_app.Desktop(tmp_path, tmp_path / "config.json", remote=Remote())
    response = desktop.begin("connect", config={"host": "lab.example", "mode": "existing"},
                             password="one-time-password", fingerprint="SHA256:confirmed")
    assert response["ok"] and entered.wait(1)
    assert desktop.snapshot()["operation"]["busy"]
    assert not desktop.begin("local")["ok"]
    assert "one-time-password" not in repr(desktop.__dict__)
    release.set()
    deadline = time.monotonic() + 3
    while desktop.snapshot()["operation"]["busy"] and time.monotonic() < deadline:
        time.sleep(.01)
    assert desktop.snapshot()["operation"]["error"] is None
    preference = json.loads((tmp_path / "desktop.json").read_text())
    assert preference == {"mode": "remote", "profile_id": "lab"}
    assert "one-time-password" not in repr(desktop.snapshot())


def test_shutdown_disconnects_transport_but_does_not_stop_remote_worker(tmp_path):
    class Remote:
        disconnects = 0
        def disconnect(self):
            self.disconnects += 1
    remote = Remote()
    desktop = native_app.Desktop(tmp_path, tmp_path / "config.json", remote=remote)
    desktop.stop()
    assert desktop.stopped and remote.disconnects == 1
    assert not desktop.begin("connect", config={})["ok"]


def test_workspace_label_tracks_active_workbench_not_ssh_connection(tmp_path):
    from types import SimpleNamespace
    from cira.native_app import Desktop

    desktop = Desktop(tmp_path, tmp_path / "config.json", remote=SimpleNamespace(
        snapshot=lambda: {"status": {"connected": True, "hostname": "im2", "mode": "managed"}},
    ))
    desktop.preference = {"mode": "local"}
    assert desktop.workspace_location()["mode"] == "local"
    desktop.preference = {"mode": "remote", "profile_id": "server"}
    assert desktop.workspace_location() == {"mode": "remote", "host": "im2"}


def test_startup_opens_home_without_ssh_window_after_remote_session(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    (tmp_path / "desktop.json").write_text(json.dumps({"mode": "remote", "profile_id": "lab"}))
    profiles = tmp_path / "remote/profiles.json"
    profiles.parent.mkdir()
    saved = '[{"id":"lab","host":"lab.example","username":"scientist","mode":"managed"}]'
    profiles.write_text(saved)
    window = MagicMock()
    webview = SimpleNamespace(settings={}, create_window=MagicMock(return_value=window),
                              start=lambda callback, **kwargs: callback())
    monkeypatch.setitem(sys.modules, "webview", webview)
    monkeypatch.setitem(sys.modules, "webview.menu", SimpleNamespace(
        Menu=MagicMock(), MenuAction=MagicMock(), MenuSeparator=MagicMock()))
    monkeypatch.setattr(sys, "argv", ["cira-desktop", "--support-dir", str(tmp_path), "--no-worker"])
    from cira.remote import RemoteManager
    monkeypatch.setattr(RemoteManager, "connect", lambda self, profile: {"url": "http://127.0.0.1:12345"})
    monkeypatch.setattr(native_app.Desktop, "_follow_setup", lambda *args: None)

    native_app.main()

    assert webview.create_window.call_count == 1
    assert webview.create_window.call_args.args[0] == native_app.DISPLAY_NAME
    window.load_url.assert_called_once()
    assert json.loads((tmp_path / "desktop.json").read_text())["mode"] == "remote"
    assert profiles.read_text() == saved


@pytest.mark.parametrize("completion", ["existing", "during_setup", "on_exit"])
def test_remote_setup_completion_is_remembered_locally(tmp_path, completion):
    import threading
    from types import SimpleNamespace
    from cira.config import Settings
    from cira.personas import ONBOARDING_COMPLETE, onboarding

    config = native_app.bootstrap(tmp_path / "local")
    settings = Settings.load(config)
    onboarding(settings, {"step": 1, "status": "in_progress"})
    server = native_app.LocalRuntime(native_app.bootstrap(tmp_path / "server"), start_worker=False)
    desktop = native_app.Desktop(tmp_path / "local", config, start_worker=False)
    desktop.runtime = SimpleNamespace(settings=settings, stop=lambda: None)
    try:
        desktop.url = server.start()
        if completion == "existing":
            onboarding(server.settings, {"step": 3, "status": "ready_with_pending_capabilities"})
        desktop._handoff_setup(desktop.url)
        if completion == "during_setup":
            assert onboarding(server.settings)["step"] == 2
            watcher = threading.Thread(target=desktop._follow_setup, args=(desktop.url, settings))
            watcher.start()
            onboarding(server.settings, {"step": 3, "status": "ready_with_pending_capabilities"})
            watcher.join(timeout=4)
            assert not watcher.is_alive()
        elif completion == "on_exit":
            onboarding(server.settings, {"step": 3, "status": "ready_with_pending_capabilities"})
            desktop.preference = {"mode": "remote"}
            desktop.stop()
        assert onboarding(Settings.load(config))["status"] in ONBOARDING_COMPLETE
        assert onboarding(server.settings)["status"] in ONBOARDING_COMPLETE
    finally:
        desktop.stopped = True
        server.stop()
