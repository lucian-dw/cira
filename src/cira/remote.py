"""SSH setup and loopback forwarding owned by the desktop application.

Only host keys, an application-specific private key, and successful connection
profiles are persisted. Passwords are used only by the current authentication.
"""
import base64
import errno
import hashlib
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import select
import shlex
import socket
import socketserver
import threading
import time
from urllib.request import ProxyHandler, build_opener
import uuid

import paramiko
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from .remote_bootstrap import PYTHON_BOOTSTRAP, SCRIPT


class RemoteError(RuntimeError):
    """An actionable error safe to show in the connection window."""


def fingerprint(key) -> str:
    return "SHA256:" + base64.b64encode(hashlib.sha256(key.asbytes()).digest()).decode().rstrip("=")


def normalize_config(config: dict) -> dict:
    """Whitelist public profile fields; credentials never enter persisted state."""
    config=dict(config)
    address=str(config.get('host','')).strip()
    if '@' in address:
        user,address=address.rsplit('@',1)
        config['host']=address
        config.setdefault('username',user)
        if not config['username']:config['username']=user
    ssh_config=Path.home()/'.ssh/config'
    if address and ssh_config.is_file():
        with ssh_config.open(encoding='utf-8') as handle:alias=paramiko.SSHConfig.from_file(handle).lookup(address)
        if alias.get('hostname',address)!=address or alias.get('user'):
            config['ssh_alias']=address;config['host']=alias.get('hostname',address)
            config['username']=config.get('username') or alias.get('user','')
            if config.get('port') in (None,'',22,'22'):config['port']=alias.get('port',22)
            config['identity_file']=config.get('identity_file') or next(iter(alias.get('identityfile',[])),'')
            config['proxy_jump']=config.get('proxy_jump') or alias.get('proxyjump','')
    result = {}
    defaults = {"host": "", "username": "", "name": "", "mode": "managed",
                "remote_root": "~/.local/share/cira", "config_path": "", "python": "python3",
                'ssh_alias':'','identity_file':'','proxy_jump':''}
    for name, default in defaults.items():
        value = str(config.get(name) or default).strip()
        if len(value) > 4096 or any(ord(char) < 32 for char in value):
            raise RemoteError(f"连接参数 {name} 包含无效字符")
        result[name] = value
    result["host"] = result["host"].removeprefix("[").removesuffix("]")
    if not result["host"] or any(char.isspace() for char in result["host"]):
        raise RemoteError("请填写服务器地址，例如 gpu.example.edu")
    if not result["username"] or any(char.isspace() for char in result["username"]):
        raise RemoteError("请填写 SSH 用户名")
    if result["mode"] not in {"compute", "managed", "existing"}:
        raise RemoteError("请选择远端算力或远程工作台模式")
    if result["mode"] == "existing" and not result["config_path"]:
        raise RemoteError("连接已有服务时，请填写远程 config.json 的路径")
    for name, default in (("port", 22), ("service_port", 8791)):
        try:
            result[name] = int(config.get(name) or default)
        except (TypeError, ValueError):
            raise RemoteError(f"{name} 必须为 1–65535 的端口号") from None
        if not 1 <= result[name] <= 65535:
            raise RemoteError(f"{name} 必须为 1–65535 的端口号")
    result["name"] = result["name"] or f'{result["username"]}@{result["host"]}'
    result["auto_port"] = result["mode"] == "managed" and bool(config.get("auto_port", not config.get("service_port")))
    result["auto_python"] = result["mode"] == "managed" and bool(config.get("auto_python", True))
    result['upgrade_runtime']=bool(config.get('upgrade_runtime',False))
    return result


class _Forwarder:
    def __init__(self, transport, remote_port):
        self.transport = transport
        self.failed = threading.Event()
        forwarder = self
        class Server(socketserver.ThreadingTCPServer):
            daemon_threads = True
            allow_reuse_address = False

        class Handler(socketserver.BaseRequestHandler):
            def handle(self):
                channel = None
                transport = forwarder.transport
                try:
                    channel = transport.open_channel("direct-tcpip", ("127.0.0.1", remote_port), self.client_address, timeout=10)
                    if channel is None:
                        return
                    while transport.is_active():
                        ready, _, _ = select.select([self.request, channel], [], [], 1)
                        for source, destination in ((self.request, channel), (channel, self.request)):
                            if source in ready:
                                data = source.recv(65536)
                                if not data:
                                    return
                                destination.sendall(data)
                except (OSError, EOFError, paramiko.SSHException):
                    forwarder.failed.set()
                    return
                finally:
                    if channel is not None:
                        channel.close()

        self.server = Server(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True)
        self.thread.start()

    def close(self):
        self.failed.set()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)


class RemoteManager:
    def __init__(self, support: Path, payload: Path | None = None):
        self.support = Path(support)
        self.directory = self.support / "remote"
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.directory.chmod(0o700)
        self.payload = Path(payload) if payload else None
        self._lock = threading.RLock()
        self._operation = threading.Lock()
        self._cancel = threading.Event()
        self._pending_transport = None
        self._transport = None
        self._forwarder = None
        self._config = None
        self._watcher = None
        self._state = {"phase": "idle", "message": "尚未连接远程服务器", "busy": False, "connected": False}

    def _update(self, phase, message, **fields):
        with self._lock:
            self._state.update(phase=phase, message=message, **fields)

    def status(self) -> dict:
        with self._lock:
            if self._transport and not self._transport.is_active() and self._state["connected"]:
                if self._forwarder:
                    self._state.update(phase="reconnecting", connected=False,
                        message="SSH 连接中断，正在重新连接…")
                    self._forwarder.failed.set()
                else:
                    self._state.update(phase="disconnected", connected=False,
                        message="SSH 连接已断开，请重新连接服务器")
            return dict(self._state)

    def _inspect_service(self, transport):
        """A bounded round trip detects half-open SSH connections after network sleep."""
        connection = HTTPConnection("127.0.0.1", self._config["service_port"], timeout=8)
        try:
            connection.sock = transport.open_channel(
                "direct-tcpip", ("127.0.0.1", self._config["service_port"]), ("127.0.0.1", 0), timeout=8)
            connection.sock.settimeout(8)
            connection.request("GET", "/api/system")
            response = connection.getresponse()
            if response.status != 200:
                raise RemoteError(f"工作台暂不可用（HTTP {response.status}）")
            system = json.loads(response.read(65536))
            if system.get("runtime") != "owned-python" or system.get("workspace") != self._system["workspace"]:
                raise RemoteError("远端工作空间已变更，请重新选择连接")
        finally:
            connection.close()

    def _restore_connection(self, forwarder):
        """Reconnect authentication/forwarding only; installation and jobs stay untouched."""
        if not self._operation.acquire(blocking=False):
            return False
        transport = None
        try:
            self._check_cancelled()
            if self._forwarder is not forwarder:
                return False
            self._update("reconnecting", "正在重新连接服务器…", connected=False, busy=True)
            transport = self._authenticate(self._config, "", None)
            self._inspect_service(transport)
            with self._lock:
                self._check_cancelled()
                if self._forwarder is not forwarder:
                    return False
                previous = self._transport
                self._transport = forwarder.transport = transport
                transport = None
                if previous:
                    previous.close()
                self._update("connected", f"SSH 已连接 · {self._state['hostname']}", connected=True, busy=False)
            return True
        except Exception as error:
            if not self._cancel.is_set():
                self._update("reconnecting", str(self._error(error)), connected=False, busy=False)
            return False
        finally:
            if transport:
                transport.close()
            if self._pending_transport and self._pending_transport is not self._transport:
                self._pending_transport.close()
            self._pending_transport = None
            self._operation.release()

    def _start_monitor(self, system):
        self._system = system
        forwarder = self._forwarder

        def watch():
            delay = 15
            while self._forwarder is forwarder:
                forwarder.failed.wait(delay)
                forwarder.failed.clear()
                if self._cancel.is_set() or self._forwarder is not forwarder:
                    return
                try:
                    self._inspect_service(self._transport)
                    delay = 15
                except Exception:
                    if self._restore_connection(forwarder):
                        delay = 15
                    else:
                        delay = min(30, delay * 2)

        self._watcher = threading.Thread(target=watch, name="cira-ssh-reconnect", daemon=True)
        self._watcher.start()

    def _profiles(self):
        path = self.directory / "profiles.json"
        if not path.exists():
            return []
        try:
            values = json.loads(path.read_text(encoding="utf-8"))
            return [{**normalize_config(value), "id": value["id"], "profile_id": value["id"]} for value in values]
        except (ValueError, KeyError, TypeError) as error:
            raise RemoteError("远程连接配置无法读取，请检查应用目录中的 remote/profiles.json") from error

    def snapshot(self) -> dict:
        return {"profiles": self._profiles(), "status": self.status()}

    def _host_name(self, config):
        return config["host"] if config["port"] == 22 else f'[{config["host"]}]:{config["port"]}'

    def _known_hosts(self):
        hosts = paramiko.HostKeys()
        path = self.directory / "known_hosts"
        if path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                if not line.strip() or line.lstrip().startswith("#"):
                    continue
                entry = paramiko.hostkeys.HostKeyEntry.from_line(line)
                if entry and entry.key:
                    for name in entry.hostnames:
                        hosts.add(name, entry.key.get_name(), entry.key)
        return hosts

    def _open_transport(self, config):
        connection = paramiko.ProxyCommand(shlex.join(['ssh','-W',f"{config['host']}:{config['port']}",config['proxy_jump']])) if config.get('proxy_jump') else socket.create_connection((config["host"], config["port"]), timeout=10)
        transport = paramiko.Transport(connection)
        transport.banner_timeout = 10
        transport.auth_timeout = 15
        transport.set_keepalive(20)
        try:
            known = self._known_hosts().lookup(self._host_name(config))
            if known:
                options = transport.get_security_options()
                # Prefer the previously accepted algorithm on repeat handshakes.
                options.key_types = tuple(key for key in options.key_types if key in known) + tuple(key for key in options.key_types if key not in known)
            transport.start_client(timeout=10)
            if not transport.is_active():
                raise RemoteError("SSH 握手未完成；请检查 SSH 端口和校园网或 VPN")
            return transport
        except BaseException:
            transport.close()
            raise

    def _check_host(self, config, key, confirmed=None, *, save=False):
        hosts = self._known_hosts()
        name = self._host_name(config)
        known = hosts.lookup(name)
        current = fingerprint(key)
        if known:
            if not hosts.check(name, key):
                raise RemoteError("服务器主机密钥已变更，已拒绝连接。请先向管理员核对；应用不会自动替换已保存的指纹。当前指纹：" + current)
            if confirmed and confirmed != current:
                raise RemoteError("服务器指纹与刚才检查的结果不同，已拒绝连接；请重新检查服务器身份")
            return True
        if save:
            if not confirmed or confirmed != current:
                raise RemoteError("请先核对并确认本次服务器指纹；未确认前不会发送密码或安装文件")
            hosts.add(name, key.get_name(), key)
            temporary = self.directory / "known_hosts.tmp"
            lines = [paramiko.hostkeys.HostKeyEntry([host], entry).to_line()
                     for host, entries in hosts.items() for entry in entries.values()]
            temporary.write_text("".join(line for line in lines if line), encoding="utf-8")
            temporary.chmod(0o600)
            temporary.replace(self.directory / "known_hosts")
        return False

    def _error(self, error):
        if isinstance(error, RemoteError):
            return error
        if isinstance(error, paramiko.AuthenticationException):
            return RemoteError("SSH 认证失败：请核对用户名和密码，以及服务器是否允许密码或公钥登录")
        if (isinstance(error, (socket.timeout, TimeoutError, ConnectionError, socket.gaierror))
                or isinstance(error, OSError) and error.errno in {errno.ENETUNREACH, errno.EHOSTUNREACH, errno.ETIMEDOUT}):
            return RemoteError("无法连接 SSH 服务器或连接超时：请核对地址、端口、校园网或 VPN")
        return RemoteError("远程连接失败：请检查服务器设置后重试")

    def probe(self, config: dict) -> dict:
        if not self._operation.acquire(blocking=False):
            return {"ok": False, "message": "正在处理另一个远程连接，请稍候"}
        transport = None
        try:
            self._cancel.clear()
            self._check_cancelled()
            config = normalize_config(config)
            self._update("probing", "正在检查 SSH 主机指纹…", busy=True)
            transport = self._pending(config)
            key = transport.get_remote_server_key()
            known = self._check_host(config, key)
            message = "服务器指纹与已保存记录一致" if known else "首次连接，请与服务器管理员提供的指纹核对后确认"
            self._update("probed" if known else "confirmation", message, busy=False)
            return {"ok": True, "fingerprint": fingerprint(key), "key_type": key.get_name(),
                    "known": known, "requires_confirmation": not known, "message": message}
        except Exception as error:
            message = str(self._error(error))
            self._update("error", message, busy=False)
            return {"ok": False, "message": message, "requires_confirmation": False}
        finally:
            if transport:
                transport.close()
            self._pending_transport = None
            self._operation.release()

    def set_cancel_event(self, event):
        # Desktop operation epoch: cannot be reset by a late worker start.
        self._external_cancel = event

    def _check_cancelled(self):
        if self._cancel.is_set() or getattr(self, "_external_cancel", None) and self._external_cancel.is_set():
            raise RemoteError("远程连接已取消")

    def _pending(self, config):
        self._check_cancelled()
        transport = self._open_transport(config)
        with self._lock:
            if self._cancel.is_set():
                transport.close()
                raise RemoteError("远程连接已取消")
            self._pending_transport = transport
        return transport

    def _key(self):
        path = self.directory / "id_ed25519"
        if not path.exists():
            key = Ed25519PrivateKey.generate()
            private = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH,
                                        serialization.NoEncryption())
            with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as handle:
                handle.write(private)
        path.chmod(0o600)
        key = paramiko.Ed25519Key.from_private_key_file(str(path))
        public = key.get_name() + " " + key.get_base64() + " cira-desktop"
        (self.directory / "id_ed25519.pub").write_text(public + "\n", encoding="utf-8")
        return key, public

    def _install_key(self, transport, public):
        with paramiko.SFTPClient.from_transport(transport) as sftp:
            home = sftp.normalize(".")
            folder = home.rstrip("/") + "/.ssh"
            try:
                sftp.stat(folder)
            except FileNotFoundError:
                sftp.mkdir(folder, mode=0o700)
            sftp.chmod(folder, 0o700)
            path = folder + "/authorized_keys"
            with sftp.open(path, "a+") as handle:
                sftp.chmod(path, 0o600)
                handle.seek(0)
                content = handle.read().decode("utf-8", errors="replace")
                kind, value = public.split()[:2]
                present = any(any(parts[i:i + 2] == [kind, value] for i in range(len(parts) - 1))
                              for parts in (line.split() for line in content.splitlines()) if parts and not parts[0].startswith("#"))
                if not present:
                    handle.write(("" if not content or content.endswith("\n") else "\n") + public + "\n")

    def _authenticate(self, config, password, confirmed):
        transport = self._pending(config)
        server_key = transport.get_remote_server_key()
        self._check_host(config, server_key, confirmed, save=True)
        # Every subsequent connection must match this same handshake, too.
        confirmed = fingerprint(server_key)
        if config.get('ssh_alias') or config.get('identity_file'):
            agent=paramiko.Agent()
            try:
                keys=list(agent.get_keys())
                if config.get('identity_file'):
                    try:keys.insert(0,paramiko.PKey.from_path(Path(config['identity_file']).expanduser()))
                    except (paramiko.SSHException,OSError):pass
                for candidate in keys:
                    try:
                        transport.auth_publickey(config['username'],candidate)
                        if transport.is_authenticated():return transport
                    except paramiko.AuthenticationException:continue
            finally:agent.close()
        self._check_cancelled()
        key, public = self._key()
        self._update("authenticating", "正在使用应用专用 SSH 密钥登录…", busy=True)
        try:
            transport.auth_publickey(config["username"], key)
            if transport.is_authenticated():
                return transport
        except paramiko.AuthenticationException:
            pass
        transport.close()
        if not password:
            raise RemoteError("服务器尚未接受应用密钥。首次连接请输入 SSH 密码，以安装应用专用公钥")
        transport = self._pending(config)
        self._check_host(config, transport.get_remote_server_key(), confirmed)
        self._update("authenticating", "正在验证 SSH 用户名和密码…", busy=True)
        transport.auth_password(config["username"], password, fallback=False)
        if not transport.is_authenticated():
            raise RemoteError("SSH 认证未完成；此向导支持密码或应用公钥登录")
        self._update("installing_key", "正在追加应用公钥，保留服务器已有 SSH 密钥…", busy=True)
        self._check_cancelled()
        self._install_key(transport, public)
        transport.close()
        transport = self._pending(config)
        self._check_host(config, transport.get_remote_server_key(), confirmed)
        try:
            transport.auth_publickey(config["username"], key)
        except paramiko.AuthenticationException as error:
            raise RemoteError("公钥已追加，但独立公钥登录验证失败；请检查服务器的公钥登录策略及 .ssh 权限") from error
        if not transport.is_authenticated():
            raise RemoteError("应用公钥登录未完成，尚未部署远程服务")
        return transport

    def _command(self, transport, command, data, timeout, on_progress=None):
        self._check_cancelled()
        channel = transport.open_session(timeout=10)
        stdout, stderr = bytearray(), bytearray()
        progress_offset = 0
        deadline = time.monotonic() + timeout
        try:
            channel.settimeout(15)
            channel.exec_command(command)
            channel.sendall(data)
            channel.shutdown_write()
            while True:
                self._check_cancelled()
                if time.monotonic() > deadline:
                    raise RemoteError("远程步骤超时；请检查服务器环境、软件源及校园网或 VPN")
                for target, ready, receive in ((stdout, channel.recv_ready, channel.recv),
                                               (stderr, channel.recv_stderr_ready, channel.recv_stderr)):
                    if ready():
                        target.extend(receive(65536))
                        if len(target) > 1024 * 1024:
                            raise RemoteError("远程命令返回过多输出，请检查指定的 Python 解释器")
                if on_progress:
                    while (end := stderr.find(b"\n", progress_offset)) >= 0:
                        line = stderr[progress_offset:end]
                        progress_offset = end + 1
                        if line.startswith(b"CIRA_SETUP "):
                            on_progress(line[len(b"CIRA_SETUP "):].decode("utf-8"))
                if channel.exit_status_ready() and not channel.recv_ready() and not channel.recv_stderr_ready():
                    break
                time.sleep(0.05)
            return channel.recv_exit_status(), stdout, stderr
        finally:
            channel.close()

    def _run(self, transport, python, request, timeout=60):
        executable = '"$HOME"/' + shlex.quote(python[2:]) if python.startswith("~/") else shlex.quote(python)
        progress = (lambda message: self._update("installing", message, busy=True, setup_step=4)) if request["action"] == "install" else None
        code, stdout, stderr = self._command(transport, executable + " -c " + shlex.quote(SCRIPT),
                                             json.dumps(request).encode(), timeout, on_progress=progress)
        if not transport.is_active():
            raise RemoteError("SSH 连接已断开；请检查校园网或 VPN 后重新连接")
        try:
            result = json.loads(stdout)
        except (ValueError, UnicodeDecodeError):
            detail = stderr.decode("utf-8", errors="replace")[-1500:]
            raise RemoteError("远程 Python 启动失败，请核对解释器路径。" + detail) from None
        if code or not result.get("ok"):
            raise RemoteError(result.get("message", "远程命令执行失败"))
        return result

    def _managed_python(self, transport, config):
        self._update("deploying", "正在准备 Python 环境…", busy=True, setup_step=2)
        command = "sh -s -- " + shlex.quote(config["remote_root"]) + " " + shlex.quote(config["python"])
        code, stdout, stderr = self._command(transport, command, PYTHON_BOOTSTRAP.encode(), timeout=540,
            on_progress=lambda message: self._update("deploying", message, busy=True, setup_step=2))
        if code:
            raise RemoteError("应用专用 Python 准备失败：" + stderr.decode("utf-8", errors="replace")[-1800:])
        try:
            return json.loads(stdout)["python"]
        except (ValueError, KeyError):
            raise RemoteError("无法读取远程 Python 安装结果；请检查高级设置中的解释器路径") from None

    def _prepare(self, transport, config):
        self._update("deploying", "正在检查远程 Python 和已有工作台…", busy=True, setup_step=2)
        python = self._managed_python(transport, config) if config["auto_python"] else config["python"]
        deployment = self._run(transport, python, {"action": "prepare", **config})
        if deployment["needs_install"]:
            self._check_cancelled()
            if self.payload is None:
                from .deployment_payload import payload_path
                self._update("deploying", "正在准备工作台安装包…", busy=True, setup_step=3)
                self.payload = payload_path(self.support / "deployment")
            if not self.payload.is_file():
                raise RemoteError("应用缺少远程部署包，请重新安装完整应用")
            archive = deployment["root"] + "/.payload-" + uuid.uuid4().hex[:12] + ".zip"
            self._upload(transport, self.payload, archive)
            self._update("installing", "正在安装工作台…", busy=True, setup_step=4)
            deployment = self._run(transport, python,
                {"action": "install", "root": deployment["root"], "archive": archive}, timeout=570)
        return deployment

    def _upload(self, transport, payload, archive):
        """Publish a complete pipelined SFTP upload before starting installation."""
        self._update("uploading", "正在传输工作台…", busy=True, setup_step=3)
        def progress(_transferred, _total):
            self._check_cancelled()
        try:
            with paramiko.SFTPClient.from_transport(transport) as sftp:
                sftp.get_channel().settimeout(30)
                partial = archive + ".partial"
                sftp.put(str(payload), partial, callback=progress)
                sftp.chmod(partial, 0o600)
                # put confirms the remote size; rename makes the installer see complete files only.
                sftp.rename(partial, archive)
        except (OSError, EOFError, paramiko.SSHException) as error:
            raise RemoteError(f"工作台传输失败：{type(error).__name__}: {error}。请重试环境准备。") from error

    def _inspect_compute(self):
        """Read-only checks; remote command jobs need only an existing Python."""
        transport, config = self._transport, self._config
        checks = []
        for key, label, command in (
            ("python", "Python", shlex.quote(config["python"]) + " --version"),
            ("gpu", "GPU", "nvidia-smi --query-gpu=name,memory.free --format=csv,noheader"),
        ):
            self._update("checking", f"正在检查 {label}…", checks=[*checks, {"id": key, "label": label, "status": "checking"}])
            try:
                code, out, err = self._command(transport, command, b"", timeout=15)
                detail = (out if code == 0 else err or out).decode("utf-8", errors="replace").strip()
                checks.append({"id": key, "label": label, "status": "ready" if code == 0 else "error",
                               "detail": detail or f"命令退出码 {code}"})
            except (RemoteError, OSError, EOFError, paramiko.SSHException) as error:
                self._check_cancelled()
                checks.append({"id": key, "label": label, "status": "error", "detail": str(self._error(error))})
        return checks

    def check_environment(self):
        """Retry environment work on the authenticated transport, without re-enrolling keys."""
        if not self._operation.acquire(blocking=False):
            raise RemoteError("正在处理另一个远程连接，请稍候")
        try:
            self._check_cancelled()
            if not self._transport or not self._transport.is_active():
                raise RemoteError("SSH 已断开，请重新连接服务器")
            self._update("checking", "正在重新检查远端环境…", setup_started_at=time.time())
            return self._finish_connection()
        finally:
            self._operation.release()

    def _finish_connection(self):
        config, transport = self._config, self._transport
        profile_id = self._state["profile_id"]
        result = {"ok": True, "mode": config["mode"], "profile_id": profile_id}
        self._update("checking", "正在检查远端环境…", busy=True, checks=[], setup_step=2,
                     setup_started_at=self._state.get("setup_started_at", time.time()))
        try:
            if config["mode"] == "compute":
                checks = self._inspect_compute()
            else:
                deployment = self._prepare(transport, config)
                self._update("starting", "正在启动远程工作台…", busy=True, setup_step=5)
                started = self._run(transport, deployment["python"], {"action": "start", "config": deployment["config"],
                    "service_port": config["service_port"], "auto_port": config["auto_port"],
                    "root": deployment.get("root"), "upgrade_runtime": config["upgrade_runtime"]}, timeout=45)
                config["service_port"] = started["service_port"]
                self._update("forwarding", "正在验证连接并打开工作台…", busy=True, setup_step=5)
                forwarder = _Forwarder(transport, config["service_port"])
                try:
                    with build_opener(ProxyHandler({})).open(forwarder.url + "/api/system", timeout=10) as response:
                        system = json.loads(response.read(65536))
                    if system.get("runtime") != "owned-python" or system.get("workspace") != started["system"]["workspace"]:
                        raise RemoteError("转发地址的服务身份不符，已拒绝连接")
                    if system.get('code_identity') != started['system'].get('code_identity'):
                        raise RemoteError('转发后的代码版本与启动回执不一致；请重新连接工作台')
                except Exception:
                    forwarder.close()
                    raise
                self._check_cancelled()
                self._forwarder = forwarder
                self._save_profile(config)
                result.update(url=forwarder.url, system=system, service_port=config["service_port"])
                checks = [{"id": "harness", "label": "远程工作台", "status": "ready", "detail": "已启动"}]
        except Exception as error:
            self._check_cancelled()
            checks = [{"id": "environment", "label": "远端环境" if config["mode"] == "compute" else "远程工作台",
                       "status": "error", "detail": str(self._error(error))}]
        self._update("connected", f"SSH 已连接 · {self._state['hostname']}", busy=False, checks=checks)
        if result.get("url"):
            self._start_monitor(system)
        return result

    def register_compute(self, settings):
        """Give existing native tools an app-owned OpenSSH profile, keeping user config intact."""
        from .config import SSHHost, write_json
        profile_id = self._state["profile_id"]
        config = self._config
        alias = "cira-" + profile_id
        path = self.directory / (alias + ".conf")
        def quoted(value):
            return '"' + str(value).replace('\\', '\\\\').replace('"', '\\"') + '"'
        lines = [f"Host {alias}", f"  HostName {quoted(config['host'])}",
                 f"  User {quoted(config['username'])}", f"  Port {config['port']}",
                 f"  IdentityFile {quoted(self.directory / 'id_ed25519')}",
                 f"  UserKnownHostsFile {quoted(self.directory / 'known_hosts')}", "  IdentitiesOnly no"]
        if config.get("identity_file"):
            lines.append(f"  IdentityFile {quoted(config['identity_file'])}")
        if config.get("proxy_jump"):
            lines.append(f"  ProxyJump {quoted(config['proxy_jump'])}")
        lines.append(f"Include {quoted(Path.home() / '.ssh/config')}")
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        path.chmod(0o600)
        settings.refresh_ssh()
        existing = next((name for name, host in settings.ssh_hosts.items() if host.config_file == str(path)), None)
        name = existing or config["name"]
        if name in settings.ssh_hosts and not existing:
            name += f" ({config['host']}:{config['port']})"
        previous = settings.ssh_hosts.get(name)
        settings.ssh_hosts[name] = previous.model_copy(update={"destination": alias, "config_file": str(path)}) if previous else SSHHost(
            destination=alias, config_file=str(path), python=config["python"])
        write_json(settings.workspace / "ssh-hosts.json", {key: host.model_dump() for key, host in settings.ssh_hosts.items()})
        self._update(self._state["phase"], self._state["message"], executor=name)
        return name

    def _save_profile(self, config):
        profiles = self._profiles()
        identity = ("host", "port", "username", "mode", "remote_root", "config_path")
        current = next((value for value in profiles if all(value[key] == config[key] for key in identity)), None)
        profile_id = current["id"] if current else uuid.uuid4().hex[:12]
        profiles = [value for value in profiles if value["id"] != profile_id]
        profiles.append({**config, "id": profile_id, "profile_id": profile_id})
        temporary = self.directory / "profiles.json.tmp"
        temporary.write_text(json.dumps(profiles, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temporary.chmod(0o600)
        temporary.replace(self.directory / "profiles.json")
        return profile_id

    def connect(self, config: dict, password: str = "", fingerprint: str | None = None) -> dict:
        if not self._operation.acquire(blocking=False):
            raise RemoteError("正在处理另一个远程连接，请稍候")
        transport = None
        secret = password
        try:
            self._cancel.clear()
            self._check_cancelled()
            config = normalize_config(config)
            self._update("authenticating", "正在连接 SSH 服务器…", busy=True, connected=False, checks=[],
                         mode=config["mode"], setup_step=1, setup_started_at=time.time())
            transport = self._authenticate(config, password, fingerprint)
            password = ""
            with self._lock:
                self._check_cancelled()
                old_transport, old_forwarder = self._transport, self._forwarder
                self._transport, self._forwarder = transport, None
                self._pending_transport = None
                self._config = config
                profile_id = self._save_profile(config)
                self._update("connected", f"SSH 已连接 · {config['host']}", busy=True,
                             connected=True, hostname=config["host"], mode=config["mode"],
                             profile_id=profile_id, checks=[])
            if old_forwarder:
                old_forwarder.close()
            if old_transport:
                old_transport.close()
            try:
                code, stdout, _ = self._command(transport, "hostname", b"", timeout=10)
                if code == 0 and stdout.strip():
                    hostname = stdout.decode("utf-8", errors="replace").strip()
                    self._update("connected", f"SSH 已连接 · {hostname}", hostname=hostname)
                    if config["name"] == f"{config['username']}@{config['host']}":
                        config["name"] = hostname
                        self._save_profile(config)
            except (RemoteError, OSError, EOFError, paramiko.SSHException):
                self._check_cancelled()
            return self._finish_connection()
        except Exception as error:
            if transport:
                transport.close()
            if self._pending_transport:
                self._pending_transport.close()
            failure = self._error(error)
            if secret:
                failure = RemoteError(str(failure).replace(secret, "[已隐藏]"))
            self._update("disconnected" if self._cancel.is_set() else "error",
                         str(failure), busy=False, connected=False)
            raise failure from None
        finally:
            password = secret = ""
            self._pending_transport = None
            self._operation.release()

    def disconnect(self):
        with self._lock:
            self._cancel.set()
            transport, forwarder = self._transport, self._forwarder
            self._transport = self._forwarder = None
            if self._pending_transport:
                self._pending_transport.close()
            self._state = {"phase": "disconnected", "message": "已断开 SSH 通道；远程服务与实验继续运行",
                           "busy": False, "connected": False}
        if transport:
            transport.close()
        if forwarder:
            forwarder.close()
