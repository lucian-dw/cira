import io
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
from types import SimpleNamespace
import zipfile

import paramiko
import pytest

from cira import remote, remote_bootstrap


@pytest.fixture
def server_key():
    return paramiko.RSAKey.generate(1024)


class Transport:
    def __init__(self, key, accept_key=False):
        self.key = key
        self.accept_key = accept_key
        self.authenticated = False
        self.closed = False
        self.auth_calls = []

    def get_remote_server_key(self):
        return self.key

    def auth_publickey(self, username, key):
        self.auth_calls.append(("key", username))
        if not self.accept_key:
            raise paramiko.AuthenticationException("key rejected")
        self.authenticated = True

    def auth_password(self, username, password, fallback=False):
        self.auth_calls.append(("password", username))
        assert password == "one-use-password"
        self.authenticated = True

    def is_authenticated(self):
        return self.authenticated

    def is_active(self):
        return not self.closed

    def close(self):
        self.closed = True


def test_probe_only_handshakes_and_unknown_host_requires_confirmation(tmp_path, monkeypatch, server_key):
    manager = remote.RemoteManager(tmp_path)
    transport = Transport(server_key)
    monkeypatch.setattr(manager, "_open_transport", lambda config: transport)
    result = manager.probe({"host": "server", "username": "scientist", "password": "secret"})
    assert result["ok"] and result["requires_confirmation"] and not result["known"]
    assert result["fingerprint"].startswith("SHA256:")
    assert transport.auth_calls == [] and transport.closed
    assert list(manager.directory.iterdir()) == []
    assert "secret" not in json.dumps(manager.snapshot())


def test_host_pin_is_required_and_changed_known_key_is_never_accepted(tmp_path, server_key):
    manager = remote.RemoteManager(tmp_path)
    config = remote.normalize_config({"host": "server", "port": 2200, "username": "scientist"})
    with pytest.raises(remote.RemoteError, match="确认"):
        manager._check_host(config, server_key, save=True)
    assert not (manager.directory / "known_hosts").exists()
    manager._check_host(config, server_key, remote.fingerprint(server_key), save=True)
    assert manager._check_host(config, server_key)
    changed = paramiko.RSAKey.generate(1024)
    with pytest.raises(remote.RemoteError, match="已变更"):
        manager._check_host(config, changed, remote.fingerprint(changed), save=True)
    with pytest.raises(remote.RemoteError, match="刚才"):
        manager._check_host(config, server_key, remote.fingerprint(changed))
    assert "[server]:2200" in (manager.directory / "known_hosts").read_text()


def test_password_installs_application_key_then_verifies_fresh_key_login(tmp_path, monkeypatch, server_key):
    manager = remote.RemoteManager(tmp_path)
    attempts = [Transport(server_key), Transport(server_key), Transport(server_key, accept_key=True)]
    pending = iter(attempts)
    monkeypatch.setattr(manager, "_open_transport", lambda config: next(pending))
    installed = []
    monkeypatch.setattr(manager, "_install_key", lambda connection, public: installed.append((connection, public)))
    config = remote.normalize_config({"host": "server", "username": "scientist"})
    result = manager._authenticate(config, "one-use-password", remote.fingerprint(server_key))
    assert result is attempts[2] and result.is_authenticated()
    assert attempts[0].closed and attempts[1].closed
    assert attempts[0].auth_calls == [("key", "scientist")]
    assert attempts[1].auth_calls == [("password", "scientist")]
    assert attempts[2].auth_calls == [("key", "scientist")]
    assert installed[0][0] is attempts[1] and installed[0][1].startswith("ssh-ed25519 ")
    private = manager.directory / "id_ed25519"
    if os.name != "nt":
        assert private.stat().st_mode & 0o777 == 0o600
        assert manager.directory.stat().st_mode & 0o777 == 0o700
    assert "one-use-password" not in "".join(path.read_text() for path in manager.directory.iterdir())
    assert manager.snapshot()["profiles"] == []


def test_key_setup_preserves_existing_authorizations_and_deduplicates(tmp_path, monkeypatch):
    home = tmp_path / "remote-home"
    folder = home / ".ssh"
    folder.mkdir(parents=True)
    authorized = folder / "authorized_keys"
    original = 'restrict ssh-rsa existing-key old comment\n# keep this note'
    authorized.write_text(original)

    class File:
        def __init__(self, path):
            self.handle = open(path, "a+b")
        def __enter__(self):
            return self
        def __exit__(self, *args):
            self.handle.close()
        def seek(self, offset):
            self.handle.seek(offset)
        def read(self):
            return self.handle.read()
        def write(self, value):
            return self.handle.write(value.encode())

    class SFTP:
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def normalize(self, value):
            return str(home)
        def stat(self, path):
            return os.stat(path)
        def chmod(self, path, mode):
            os.chmod(path, mode)
        def open(self, path, mode):
            return File(path)

    monkeypatch.setattr(paramiko.SFTPClient, "from_transport", lambda transport: SFTP())
    manager = remote.RemoteManager(tmp_path / "local")
    public = "ssh-ed25519 application-key cira-desktop"
    manager._install_key(None, public)
    manager._install_key(None, public)
    assert authorized.read_text() == original + "\n" + public + "\n"
    if os.name != "nt":
        assert authorized.stat().st_mode & 0o777 == 0o600


def test_connect_saves_only_successful_safe_profile_and_disconnect_keeps_service(tmp_path, monkeypatch, server_key):
    manager = remote.RemoteManager(tmp_path)
    transport = Transport(server_key, accept_key=True)
    system = {"runtime": "owned-python", "workspace": "/home/user/research"}
    forward = SimpleNamespace(url="http://127.0.0.1:12345", close=lambda: None)
    monkeypatch.setattr(manager, "_authenticate", lambda *args: transport)
    monkeypatch.setattr(manager, "_prepare", lambda *args: {"python": "python3", "config": "/home/user/config.json"})
    monkeypatch.setattr(manager, "_run", lambda *args, **kwargs: {"system": system, "service_port": 45678})
    monkeypatch.setattr(remote, "_Forwarder", lambda *args: forward)
    monkeypatch.setattr(manager, "_start_monitor", lambda system: None)
    monkeypatch.setattr(remote, "build_opener", lambda *args: SimpleNamespace(open=lambda *args, **kwargs: io.BytesIO(json.dumps(system).encode())))
    monkeypatch.setattr(manager, "_command", lambda *args, **kwargs: (0, b"server", b""))
    result = manager.connect({"mode": "managed", "host": "server", "username": "scientist", "name": "科研服务器", "password": "never-store", "token": "hidden"})
    stored = (manager.directory / "profiles.json").read_text(encoding="utf-8")
    assert "never-store" not in stored and "password" not in stored and "hidden" not in stored
    assert manager.snapshot()["profiles"][0]["id"] == result["profile_id"]
    assert manager.snapshot()["profiles"][0]["name"] == "科研服务器"
    assert result["service_port"] == 45678 and manager.status()["connected"]
    manager.disconnect()
    assert transport.closed and not manager.status()["connected"]
    assert len(manager.snapshot()["profiles"]) == 1


def test_reconnect_preserves_forwarding_address_and_never_redeploys(tmp_path, monkeypatch, server_key):
    manager = remote.RemoteManager(tmp_path)
    original, replacement = Transport(server_key), Transport(server_key, accept_key=True)
    forwarder = SimpleNamespace(transport=original, url="http://127.0.0.1:12345", close=lambda: None)
    manager._transport, manager._forwarder = original, forwarder
    manager._config = remote.normalize_config({"host": "server", "username": "scientist"})
    manager._state["hostname"] = "im2"
    calls = []
    def authenticate(config, password, confirmed):
        assert password == "" and confirmed is None
        calls.append("key login")
        return replacement
    monkeypatch.setattr(manager, "_authenticate", authenticate)
    monkeypatch.setattr(manager, "_inspect_service", lambda transport: calls.append("check service"))
    monkeypatch.setattr(manager, "_prepare", lambda *args: pytest.fail("Reconnect must not deploy"))
    assert manager._restore_connection(forwarder)
    assert manager._forwarder is forwarder and forwarder.url == "http://127.0.0.1:12345"
    assert forwarder.transport is replacement and original.closed
    assert manager.status()["connected"] and calls == ["key login", "check service"]
    manager.disconnect()
    assert not manager._restore_connection(forwarder)
    assert len(calls) == 2 and replacement.closed


def test_reconnect_cancellation_discards_late_authentication(tmp_path, monkeypatch, server_key):
    manager = remote.RemoteManager(tmp_path)
    replacement = Transport(server_key, accept_key=True)
    forwarder = SimpleNamespace(close=lambda: None)
    manager._forwarder = forwarder
    manager._config = {"host": "server"}
    def authenticate(*args):
        manager.disconnect()
        return replacement
    monkeypatch.setattr(manager, "_authenticate", authenticate)
    monkeypatch.setattr(manager, "_inspect_service", lambda transport: None)
    assert not manager._restore_connection(forwarder)
    assert replacement.closed and manager._forwarder is None
    assert manager.status()["phase"] == "disconnected"


def test_failed_auth_is_distinct_from_network_and_never_saves_profile(tmp_path, monkeypatch):
    manager = remote.RemoteManager(tmp_path)
    def reject(*args):
        raise paramiko.AuthenticationException("rejected")
    monkeypatch.setattr(manager, "_authenticate", reject)
    with pytest.raises(remote.RemoteError, match="认证失败"):
        manager.connect({"host": "server", "username": "scientist"}, "not-recorded")
    assert manager.snapshot()["profiles"] == []
    assert "校园网" not in manager.status()["message"]
    assert "校园网" in str(manager._error(TimeoutError("timed out")))


@pytest.mark.skipif(sys.platform == "win32", reason="Remote Linux deployment uses POSIX venv symlinks")
def test_bootstrap_install_preserves_config_and_knowledge_and_reuses_venv_symlink(tmp_path):
    namespace = {}
    exec(remote_bootstrap.SCRIPT[:remote_bootstrap.SCRIPT.rindex("\ntry:\n")], namespace)
    root = tmp_path / "owned"
    root.mkdir()
    (root / "config.json").write_text('{"workspace":"existing-research"}')
    (root / "knowledge").mkdir()
    (root / "knowledge/card.json").write_text("researcher's revision")
    archive = root / "payload.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr("pyproject.toml", "[project]\nname='cira'\n")
        bundle.writestr("src/cira/__init__.py", "")
        bundle.writestr("knowledge/card.json", "seed")
    stages = []
    namespace["progress"] = stages.append
    calls = []
    def run(argv, timeout):
        calls.append(argv)
        if "venv" in argv:
            executable = Path(argv[-1]) / "bin/python"
            executable.parent.mkdir(parents=True)
            executable.symlink_to(namespace["sys"].executable)
    namespace["run"] = run
    result = namespace["install"]({"root": str(root), "archive": str(archive)})
    assert (root / "config.json").read_text() == '{"workspace":"existing-research"}'
    assert (root / "knowledge/card.json").read_text() == "researcher's revision"
    assert len(calls) == 2 and "install" in calls[1]
    assert "--no-compile" in calls[1]
    assert stages == ["正在展开工作台安装包…", "正在创建独立运行环境…", "正在下载与安装依赖…", "正在保存工作台配置…"]
    namespace["platform"] = SimpleNamespace(system=lambda: "Linux")
    reused = namespace["prepare"]({"mode": "managed", "remote_root": str(root)})
    assert not reused["needs_install"] and reused["python"] == result["python"]


def test_bootstrap_legacy_environment_requests_code_upgrade_before_touching_service(monkeypatch):
    from cira import runtime
    namespace = {}
    exec(remote_bootstrap.SCRIPT[:remote_bootstrap.SCRIPT.rindex("\ntry:\n")], namespace)
    monkeypatch.delattr(runtime, 'CODE_IDENTITY')
    with pytest.raises(ValueError, match='更新远程工作台.*当前任务保留'):
        namespace['start']({})


@pytest.mark.skipif(sys.platform == "win32", reason="Remote Linux bootstrap requires a POSIX shell")
def test_python_bootstrap_uses_existing_interpreter_without_download(tmp_path):
    # Only uname is simulated here; the shell script and interpreter check run.
    commands = tmp_path / "commands"
    commands.mkdir()
    uname = commands / "uname"
    uname.write_text("#!/bin/sh\nprintf 'Linux\\n'\n")
    uname.chmod(0o700)
    root = tmp_path / "path with spaces"
    result = subprocess.run(["sh", "-s", "--", str(root), sys.executable],
        input=remote_bootstrap.PYTHON_BOOTSTRAP, text=True, capture_output=True,
        env={**os.environ, "PATH": str(commands) + ":" + os.environ["PATH"]}, timeout=10)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["python"] == sys.executable
    assert not root.exists()
    assert not remote.normalize_config({"host": "server", "username": "user", "mode": "existing", "config_path": "/config.json"})["auto_python"]


@pytest.mark.skipif(sys.platform == "win32", reason="Remote Linux bootstrap requires a POSIX shell")
def test_python_bootstrap_fallback_keeps_python_and_cache_in_private_root(tmp_path):
    commands = tmp_path / "commands"
    commands.mkdir()
    for name, source in {
        "uname": "#!/bin/sh\nif [ \"$1\" = -s ]; then echo Linux; else echo x86_64; fi\n",
        "timeout": '#!/bin/sh\nshift\nexec "$@"\n',
    }.items():
        path = commands / name
        path.write_text(source)
        path.chmod(0o700)
    root = tmp_path / "owned environment"
    (root / "tools").mkdir(parents=True)
    uv = root / "tools/uv"
    uv.write_text('#!/bin/sh\n'
        'printf "%s|%s|%s\\n" "$*" "$UV_PYTHON_INSTALL_DIR" "$UV_CACHE_DIR" >> "$UV_CACHE_DIR/commands.log"\n'
        'if [ "$2" = venv ]; then\nfor destination; do :; done\n'
        + shlex.quote(sys.executable) + ' -m venv --without-pip "$destination"\nfi\n')
    uv.chmod(0o700)
    result = subprocess.run(["sh", "-s", "--", str(root), "/missing/python"],
        input=remote_bootstrap.PYTHON_BOOTSTRAP, text=True, capture_output=True,
        env={**os.environ, "PATH": str(commands) + ":" + os.environ["PATH"]}, timeout=15)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["python"] == str(root / "tools/bootstrap/bin/python")
    commands = (root / "cache/commands.log").read_text()
    assert "--no-config python install 3.12" in commands
    assert str(root / "python") in commands and str(root / "cache") in commands


def test_compute_registers_native_tools_and_keeps_ssh_when_check_fails(tmp_path, monkeypatch, server_key):
    from cira.config import Settings
    from cira.ssh_remote import ssh_options

    manager = remote.RemoteManager(tmp_path / "support")
    transport = Transport(server_key, accept_key=True)
    monkeypatch.setattr(manager, "_authenticate", lambda *args: transport)
    monkeypatch.setattr(manager, "_prepare", lambda *args: pytest.fail("Compute mode must never deploy Harness"))
    gpu_ready = False
    def command(_transport, command, *args, **kwargs):
        if command == "hostname":
            return 0, b"im2", b""
        # Authentication is already visible while checks are still running.
        assert manager.status()["connected"]
        if command.endswith("--version"):
            return 0, b"Python 3.12.1", b""
        return (0, b"A100, 80000 MiB", b"") if gpu_ready else (127, b"", b"nvidia-smi: command not found")
    monkeypatch.setattr(manager, "_command", command)
    result = manager.connect({"host": "server", "username": "scientist", "mode": "compute"})
    assert result["mode"] == "compute" and "url" not in result
    assert manager.status()["connected"] and not transport.closed
    assert manager.status()["hostname"] == "im2"
    assert manager.status()["checks"][-1]["detail"] == "nvidia-smi: command not found"
    settings = Settings(workspace=tmp_path/"workspace", data_root=tmp_path/"data", knowledge_root=tmp_path/"knowledge")
    name = manager.register_compute(settings)
    assert name == "im2"
    restored = settings.model_copy(update={"ssh_hosts": {}}).refresh_ssh()
    host = restored.ssh_hosts[name]
    assert ssh_options(host.config_file)[:2] == ["-F", host.config_file]
    text = Path(host.config_file).read_text()
    assert "IdentityFile" in text and "UserKnownHostsFile" in text
    assert "HostName" in text and "server" in text
    gpu_ready = True
    manager.check_environment()
    assert all(check["status"] == "ready" for check in manager.status()["checks"])
    assert manager.register_compute(settings) == name and len(settings.ssh_hosts) == 1


def test_managed_deployment_failure_retains_authenticated_connection(tmp_path, monkeypatch, server_key):
    manager = remote.RemoteManager(tmp_path)
    transport = Transport(server_key, accept_key=True)
    monkeypatch.setattr(manager, "_authenticate", lambda *args: transport)
    monkeypatch.setattr(manager, "_command", lambda *args, **kwargs: (0, b"im2", b""))
    def fail(*args):
        raise remote.RemoteError("部署包上传失败：连接超时")
    monkeypatch.setattr(manager, "_prepare", fail)
    result = manager.connect({"host": "server", "username": "scientist", "mode": "managed"})
    assert result["ok"] and "url" not in result
    assert manager.status()["connected"] and not manager.status()["busy"]
    assert "上传失败" in manager.status()["checks"][0]["detail"]
    assert not transport.closed


@pytest.mark.parametrize("failed", [False, True])
def test_upload_publishes_complete_file_or_reports_progress(tmp_path, monkeypatch, failed):
    payload = tmp_path / "source.zip"
    payload.write_bytes(b"x" * 100000)
    renamed = []
    class SFTP:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def get_channel(self): return SimpleNamespace(settimeout=lambda _: None)
        def put(self, local, path, callback):
            assert path.endswith(".partial")
            callback(65536, 100000)
            if failed: raise OSError("remote write failed")
            callback(100000, 100000)
        def chmod(self, *args): pass
        def rename(self, source, target): renamed.append((source, target))
    monkeypatch.setattr(paramiko.SFTPClient, "from_transport", lambda _: SFTP())
    manager = remote.RemoteManager(tmp_path / "support")
    if failed:
        with pytest.raises(remote.RemoteError, match="工作台传输失败.*remote write failed"):
            manager._upload(None, payload, "/remote/source.zip")
        assert not renamed
    else:
        manager._upload(None, payload, "/remote/source.zip")
        assert renamed == [("/remote/source.zip.partial", "/remote/source.zip")]


def test_new_connections_default_to_remote_workspace():
    config = remote.normalize_config({"host": "server", "username": "scientist"})
    assert config["mode"] == "managed"
    assert config["auto_python"] and config["auto_port"]
    assert remote.normalize_config({**config, "mode": "compute"})["mode"] == "compute"


def test_upload_label_changes_before_waiting_for_install(tmp_path, monkeypatch):
    payload = tmp_path / "source.zip"
    payload.touch()
    manager = remote.RemoteManager(tmp_path / "support", payload=payload)
    monkeypatch.setattr(manager, "_upload", lambda *args: manager._update("uploading", "正在传输工作台…", setup_step=3))
    def run(_transport, _python, request, **kwargs):
        if request["action"] == "prepare":
            return {"needs_install": True, "root": "/remote"}
        assert manager.status()["phase"] == "installing"
        assert manager.status()["setup_step"] == 4
        assert "字节" not in manager.status()["message"]
        return {"needs_install": False}
    monkeypatch.setattr(manager, "_run", run)
    manager._prepare(None, {"auto_python": False, "python": "python3", "mode": "managed"})
