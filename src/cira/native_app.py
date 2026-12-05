"""Cross-platform native desktop with a capability-gated inline SSH setup.

The research window has no Python bridge. The exact local root document gets an
ephemeral HTTP capability; remote pages never do. Legacy bundled setup retains
its isolated Python API. Workers outlive windows.
"""

import argparse
import html
import json
import logging
import os
import platform
import secrets
import subprocess
from pathlib import Path
import shutil
import socket
import sys
import threading
import time
from urllib.parse import urlsplit
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener, Request

from .branding import DISPLAY_NAME
from .config import Settings, write_json
from .runtime import dispatch_module


def support_directory() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "CIRA"
    if sys.platform == "win32":
        return (
            Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
            / "CIRA"
        )
    return (
        Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
        / "CIRA"
    )


def renderer() -> str:
    return (
        "cocoa"
        if sys.platform == "darwin"
        else "edgechromium"
        if sys.platform == "win32"
        else "qt"
    )


def startup_error(loading: str, error: Exception) -> str:
    detail = html.escape("无法打开工作空间：" + str(error))
    return loading.replace("</main>", '<p role="alert" style="max-width:640px;padding:0 24px;line-height:1.6">' + detail + "</p></main>")


def seed_directory() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS) / "cira_seed" / "knowledge"
    return Path(__file__).resolve().parents[2] / "knowledge"


def bootstrap(support: Path) -> Path:
    """Initialize only absent files. An existing config/workspace always wins."""
    support.mkdir(parents=True, exist_ok=True)
    (support / "data").mkdir(exist_ok=True)
    knowledge = support / "knowledge"
    knowledge.mkdir(exist_ok=True)
    source = seed_directory()
    if not source.is_dir():
        raise FileNotFoundError(f"Bundled knowledge seed is missing: {source}")
    for path in source.rglob("*"):
        if not path.is_file() or path.name.startswith("."):
            continue
        target = knowledge / path.relative_to(source)
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            with target.open("xb") as destination, path.open("rb") as incoming:
                shutil.copyfileobj(incoming, destination)
        except FileExistsError:
            pass
    config = support / "config.json"
    try:
        with config.open("x", encoding="utf-8") as handle:
            handle.write(
                (
                    Path(__file__).parent / "resources" / "desktop-default.json"
                ).read_text(encoding="utf-8")
            )
    except FileExistsError:
        pass
    Settings.load(config)
    return config


def connection_url(value: str) -> str:
    """The existing HTTP service is loopback-only; remote hosts use an SSH tunnel."""
    parsed = urlsplit(value.strip())
    if (
        parsed.scheme not in {"http", "https"}
        or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or parsed.path not in {"", "/"}
    ):
        raise ValueError(
            "Use a loopback server URL, for example http://127.0.0.1:8791. Forward remote servers with SSH first."
        )
    parsed.port  # Reject malformed/out-of-range ports before persisting a preference.
    return value.strip().rstrip("/")


def inspect_server(url: str) -> dict:
    with build_opener(ProxyHandler({})).open(
        url + "/api/system", timeout=3
    ) as response:
        result = json.loads(response.read(65536))
    if result.get("runtime") != "owned-python":
        raise ValueError(f"This address is not a {DISPLAY_NAME} Python harness server")
    return result


class LocalRuntime:
    def __init__(self, config: Path, *, start_worker: bool = True):
        self.settings = Settings.load(config)
        self.start_worker = start_worker
        self.server = None
        self.thread = None
        self.socket = None
        self.app = None
        self.native_token = secrets.token_urlsafe(32)

    def start(self) -> str:
        import uvicorn
        from .desktop import create_app, ensure_worker

        app = self.app = create_app(self.settings)
        app.state.native_picker_token = self.native_token
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.socket.bind(("127.0.0.1", 0))
        self.socket.listen(128)
        port = self.socket.getsockname()[1]
        self.server = uvicorn.Server(
            uvicorn.Config(
                app,
                host="127.0.0.1",
                port=port,
                log_config=None,
                access_log=False,
                loop="asyncio",
                http="h11",
            )
        )
        self.thread = threading.Thread(
            target=self.server.run,
            kwargs={"sockets": [self.socket]},
            name="cira-local-http",
            daemon=True,
        )
        self.thread.start()
        url = f"http://127.0.0.1:{port}"
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if not self.thread.is_alive():
                raise RuntimeError(
                    "Local service stopped during startup; see native.log"
                )
            if self.server.started:
                inspect_server(url)
                if self.start_worker:
                    ensure_worker(self.settings)
                return url
            time.sleep(0.05)
        self.stop()
        raise RuntimeError("Local service did not become ready; see native.log")

    def stop(self):
        if self.server:
            self.server.should_exit = True
        if self.thread:
            self.thread.join(timeout=5)
        if self.socket:
            self.socket.close()


class ConnectionAPI:
    """Capability guarded API, attached only to the bundled setup window."""

    def __init__(self, desktop, token):
        self._desktop = desktop
        self._token = token
        self._window = None
        self._closed = False
        self._document_started = False

    def _authorize(self, token):
        if (
            self._closed
            or not isinstance(token, str)
            or not secrets.compare_digest(token, self._token)
        ):
            raise PermissionError("Connection setup is no longer available")
        if self._window and not self._trusted_url(self._window.get_current_url()):
            raise PermissionError("Connection setup requires the bundled local page")

    @staticmethod
    def _trusted_url(url):
        # load_html uses about:blank on Cocoa/Qt and about:blank or a data document
        # on WebView2. No file/http URL is ever a trusted bridge destination.
        return url is None or url == "about:blank" or url.startswith("data:text/html")

    def _guard_navigation(self):
        # The first document is exactly the bundled html passed to create_window.
        # Revoke on *every* subsequent load before pywebview injects its API.
        # get_current_url waits for loaded, so must not be called in before_load.
        if self._document_started:
            self._closed = True
            self._window._js_api = None
        self._document_started = True

    def _close_untrusted(self):
        # Wait for pywebview's non-sensitive bootstrap to finish before destroying
        # its native view, otherwise a renderer callback can remain blocked.
        if self._closed:
            self._window.destroy()

    def snapshot(self, token):
        self._authorize(token)
        return self._desktop.snapshot()

    def probe(self, token, config):
        self._authorize(token)
        return self._desktop.begin("probe", config=config)

    def connect(self, token, config, password="", fingerprint=None):
        self._authorize(token)
        return self._desktop.begin(
            "connect", config=config, password=password, fingerprint=fingerprint
        )

    def local(self, token):
        self._authorize(token)
        return self._desktop.begin("local")

    def check(self, token):
        self._authorize(token)
        return self._desktop.begin("check")

    def disconnect(self, token):
        self._authorize(token)
        return self._desktop.begin("disconnect")


class Desktop:
    def __init__(
        self,
        support: Path,
        default_config: Path,
        *,
        start_worker: bool = True,
        remote=None,
    ):
        self.support = support
        self.default_config = default_config
        self.start_worker = start_worker
        self.window = None
        self.setup_window = None
        self.runtime = None
        self.url = None
        self.preference = {}
        self.lock = threading.RLock()
        self.operation_lock = threading.RLock()
        self.operation_cancel = threading.Event()
        self.connection_capability = None
        self.operation = {
            "busy": False,
            "kind": None,
            "result": None,
            "error": None,
            "id": 0,
        }
        self.stopped = False
        self._remote = remote
        try:
            self.preference = json.loads(
                (support / "desktop.json").read_text(encoding="utf-8")
            )
        except (OSError, ValueError):
            pass

    def _manager(self):
        if self._remote is None:
            from .remote import RemoteManager

            self._remote = RemoteManager(self.support)
        return self._remote

    def snapshot(self):
        remote = self._manager().snapshot()
        with self.operation_lock:
            operation = dict(self.operation)
        return {
            "profiles": remote.get("profiles", []),
            "status": remote.get("status", {}),
            "operation": operation,
            "workspace": dict(self.preference),
            "local_config": str(self.default_config),
        }

    def workspace_location(self):
        """Read-only UI label, separate from the privileged local connection bridge."""
        mode = self.preference.get("mode", "local")
        host = platform.node() if mode == "local" else (
            self._manager().snapshot()["status"].get("hostname") or urlsplit(self.url or "").hostname or "服务器"
        )
        return {"mode": mode, "host": host}

    def connect(self, preference: dict):
        """Open a local or explicitly forwarded HTTP workspace."""
        with self.lock:
            runtime = None
            try:
                if preference.get("mode") == "remote":
                    manager = self._manager()
                    profile = next((row for row in manager.snapshot()["profiles"]
                                    if row["id"] == preference["profile_id"]), None)
                    if profile is None:
                        raise ValueError("已保存的服务器连接不存在，请重新选择服务器")
                    result = manager.connect(profile)
                    if self.stopped:
                        manager.disconnect()
                        return
                    if not result.get("url"):
                        errors = [row["detail"] for row in manager.status().get("checks", []) if row["status"] == "error"]
                        raise RuntimeError("；".join(errors) or "请选择远程工作台连接")
                    self._handoff_setup(result["url"])
                    self.preference, self.url = preference, result["url"]
                    write_json(self.support / "desktop.json", preference)
                    self._show(self.url, f"{DISPLAY_NAME} · {manager.status().get('hostname', profile['name'])}")
                    return
                if preference.get("mode") == "server":
                    url = connection_url(preference["url"])
                    system=inspect_server(url)
                    if self.runtime and system.get('protocol')=='scientific-workflow-v1':
                        self._handoff_setup(url)
                    title = f"{DISPLAY_NAME} · 服务器 {urlsplit(url).netloc}"
                else:
                    config = (
                        Path(preference.get("config", self.default_config))
                        .expanduser()
                        .resolve()
                    )
                    if self.runtime and self.runtime.settings.config_path == config:
                        self.url = (
                            f"http://127.0.0.1:{self.runtime.socket.getsockname()[1]}"
                        )
                        self.preference = {"mode": "local", "config": str(config)}
                        write_json(self.support / "desktop.json", self.preference)
                        self._show(self.url, f"{DISPLAY_NAME} · 本地工作空间")
                        return
                    runtime = LocalRuntime(config, start_worker=self.start_worker)
                    url = runtime.start()
                    runtime.app.state.native_connection = self.connect_server
                    from .native_connection_api import NativeConnectionCapability
                    capability = NativeConnectionCapability(self, runtime)
                    runtime.app.router.routes[0:0] = capability.routes()
                    self.connection_capability = capability
                    system = inspect_server(url)
                    preference = {"mode": "local", "config": str(config)}
                    title = f"{DISPLAY_NAME} · 本地 — {Path(system['workspace']).name}"
                if self.stopped:
                    if runtime:
                        runtime.stop()
                    return
                previous = self.runtime
                self.runtime, self.url = runtime, url
                self.preference = preference
                if runtime:
                    runtime.app.state.native_folder_picker = lambda: (
                        self.choose_project_folder(runtime)
                    )
                write_json(self.support / "desktop.json", preference)
                self._show(url, title)
                if previous:
                    previous.stop()
            except Exception:
                if runtime and runtime is not self.runtime:
                    runtime.stop()
                raise

    def _show(self, url, title):
        if self.window and not self.stopped:
            logging.info("Loading workspace: %s", url)
            self.window.set_title(title)
            self.window.load_url(url)
            if self.preference.get("mode") in {"remote", "server"}:
                settings = self.runtime.settings if self.runtime else Settings.load(self.default_config)
                threading.Thread(target=self._follow_setup, args=(url, settings),
                                 name="cira-onboarding", daemon=True).start()

    def begin(self, kind, *, config=None, password="", fingerprint=None):
        """Queue one bounded operation; bridge callers never wait for SSH or pip."""
        with self.operation_lock:
            if self.operation["busy"] or self.stopped:
                return {"ok": False, "message": "请等待当前连接操作完成。"}
            if kind not in {"probe", "connect", "check", "local", "disconnect"}:
                return {"ok": False, "message": "未知连接操作。"}
            operation_id = self.operation["id"] + 1
            self.operation_cancel = threading.Event()
            manager = self._manager()
            if hasattr(manager, "set_cancel_event"):
                manager.set_cancel_event(self.operation_cancel)
            self.operation = {
                "id": operation_id,
                "kind": kind,
                "busy": True,
                "result": None,
                "error": None,
            }
        # Never put the password into instance state, persisted preferences or logs.
        threading.Thread(
            target=self._perform,
            args=(kind, config, password, fingerprint, operation_id, self.operation_cancel),
            name="cira-connection",
            daemon=True,
        ).start()
        return {"ok": True, "operation_id": operation_id}

    def cancel(self, operation_id):
        # Cancellation is deliberately not queued behind the busy operation.
        with self.operation_lock:
            if operation_id != self.operation["id"] or not self.operation["busy"]:
                return {"ok": False, "message": "此操作已结束。"}
            self.operation_cancel.set()
            self.operation["cancel_requested"] = True
            self._manager().disconnect()
        return {"ok": True, "operation_id": operation_id}

    def _perform(self, kind, config, password, fingerprint, operation_id, cancelled):
        result = None
        error = None
        try:
            manager = self._manager()
            if cancelled.is_set():
                return
            if kind == "probe":
                result = manager.probe(config)
            elif kind in {"connect", "check"}:
                result = manager.check_environment() if kind == "check" else manager.connect(
                    config, password=password, fingerprint=fingerprint
                )
                password = ""
                if self.stopped or cancelled.is_set():
                    manager.disconnect()
                    return
                if result.get("mode") == "compute":
                    settings = self.runtime.settings if self.runtime else Settings.load(self.default_config)
                    result["executor"] = manager.register_compute(settings)
                    return  # Keep the local runtime, API credentials and window in place.
                if not result.get("url"):
                    return  # SSH is connected; the environment card owns the retry.
                url = connection_url(result["url"])
                inspect_server(url)
                if cancelled.is_set():
                    manager.disconnect()
                    return
                self._handoff_setup(url, cancelled)
                with self.operation_lock, self.lock:
                    if cancelled.is_set() or self.stopped or self.operation["id"] != operation_id:
                        manager.disconnect()
                        return
                    self.preference = {
                        "mode": "remote",
                        "profile_id": result["profile_id"],
                    }
                    write_json(self.support / "desktop.json", self.preference)
                    self.url = url
                    self._show(
                        url, f"{DISPLAY_NAME} · {manager.snapshot()['status'].get('hostname', '远程工作台')}"
                    )
            elif kind in {"disconnect", "local"}:
                manager.disconnect()
                # An existing local runtime remains ready while a remote view is open.
                if self.runtime:
                    with self.lock:
                        url = f"http://127.0.0.1:{self.runtime.socket.getsockname()[1]}"
                        self.url = url
                        self.preference = {
                            "mode": "local",
                            "config": str(self.runtime.settings.config_path),
                        }
                        write_json(self.support / "desktop.json", self.preference)
                        self._show(url, f"{DISPLAY_NAME} · 本地工作空间")
                else:
                    self.connect({"mode": "local", "config": str(self.default_config)})
                result = {
                    "ok": True,
                    "message": "已返回本地。服务器上的研究任务继续运行。",
                }
            else:
                raise ValueError("Unknown connection operation")
        except Exception as exc:
            # Exception text is deliberately kept out of the log: SSH libraries may
            # include authentication arguments. The UI receives the manager's error.
            from .remote import RemoteError
            error = str(exc) if isinstance(exc, RemoteError) else "连接操作失败，请检查服务器设置后重试。"
            if password:
                error = error.replace(password, "[已隐藏]")
        finally:
            password = ""
            with self.operation_lock:
                if self.operation["id"] == operation_id:
                    if cancelled.is_set():
                        result, error = None, "连接操作已取消；服务器上已完成的配置不会回滚。"
                    self.operation.update(busy=False, result=result, error=error)

    def _handoff_setup(self, url, cancelled=None):
        """Transfer only non-secret onboarding choices after server verification."""
        if not self.runtime or cancelled and cancelled.is_set():
            return
        from .personas import ONBOARDING_COMPLETE, preference, onboarding
        state = onboarding(self.runtime.settings)
        if state['status'] in ONBOARDING_COMPLETE:
            return
        if self._remember_setup(url, self.runtime.settings):
            return
        selected = preference(self.runtime.settings)
        opener = build_opener(ProxyHandler({}))
        for path, body in (
            ('/api/preferences/persona', {key: selected[key] for key in ('persona_id', 'language')}),
            ('/api/onboarding', {'step': 2, 'status': 'in_progress'}),
        ):
            if cancelled and cancelled.is_set():
                return
            request = Request(url + path, data=json.dumps(body).encode(), method='PUT',
                              headers={'Content-Type': 'application/json', 'X-Research-Client': 'desktop'})
            with opener.open(request, timeout=5) as response:
                response.read(65536)

    @staticmethod
    def _remote_setup(url):
        with build_opener(ProxyHandler({})).open(url + '/api/onboarding', timeout=3) as response:
            return json.loads(response.read(65536))

    def _remember_setup(self, url, settings):
        from .personas import ONBOARDING_COMPLETE, onboarding
        if onboarding(settings)['status'] in ONBOARDING_COMPLETE:
            return True
        if self._remote_setup(url)['status'] not in ONBOARDING_COMPLETE:
            return False
        onboarding(settings, {'step': 3, 'status': 'ready_with_pending_capabilities'})
        return True

    def _follow_setup(self, url, settings):
        """Remember completion on this desktop while the verified remote view is open."""
        while not self.stopped and self.url == url:
            try:
                if self._remember_setup(url, settings):
                    return
            except (URLError, OSError, ValueError):
                return  # The next connection reads the saved remote state again.
            time.sleep(1)

    def attempt(self, preference: dict):
        try:
            self.connect(preference)
            if preference.get("mode") == "local" and self._remote:
                self._remote.disconnect()
        except Exception as exc:
            with self.operation_lock:
                self.operation.update(error=str(exc), busy=False)
            self.connect_server()

    def open_workspace(self):
        import webview

        selected = self.window.create_file_dialog(
            webview.FileDialog.OPEN,
            directory=str(self.support),
            allow_multiple=False,
            file_types=("Workspace configuration (*.json)",),
        )
        if selected:
            self.attempt({"mode": "local", "config": selected[0]})

    def choose_project_folder(self, runtime):
        import webview

        if self.runtime is not runtime or self.preference.get("mode") != "local":
            raise PermissionError("Folder picker is bound to the local desktop")
        current = urlsplit(self.window.get_current_url() or "")
        expected = urlsplit(self.url or "")
        if (current.scheme, current.netloc, current.path) != (
            expected.scheme,
            expected.netloc,
            "/",
        ) and (current.scheme, current.netloc, current.path) != (
            expected.scheme,
            expected.netloc,
            "",
        ):
            raise PermissionError("Untrusted desktop origin")
        selected = self.window.create_file_dialog(
            webview.FileDialog.FOLDER, allow_multiple=False
        )
        if not selected:
            return {"path": None}
        path = Path(selected[0]).resolve()
        if path not in runtime.settings.project_roots:
            runtime.settings.project_roots.append(path)
        return {"path": str(path)}

    def connect_server(self):
        import webview

        with self.lock:
            if self.setup_window:
                self.setup_window.show()
                self.setup_window.restore()
                return
            token = secrets.token_urlsafe(32)
            api = ConnectionAPI(self, token)
            page = (
                Path(__file__).parent / "resources" / "server-connect.html"
            ).read_text(encoding="utf-8")
            page = page.replace("__CONNECTION_TOKEN__", token)
            window = webview.create_window(
                f"{DISPLAY_NAME} · 本地与服务器连接",
                html=page,
                js_api=api,
                width=940,
                height=820,
                min_size=(560, 620),
                background_color="#f3f6f4",
                text_select=True,
            )
            self.setup_window = window
            api._window = window
            # Runs before pywebview injects its API. Any unexpected navigation
            # permanently revokes the capability and closes this setup window.
            window.events.before_load += api._guard_navigation
            window.events.loaded += api._close_untrusted

            def closed():
                api._closed = True
                with self.lock:
                    if self.setup_window is window:
                        self.setup_window = None

            window.events.closed += closed

    def show_support(self):
        if sys.platform == "win32":
            os.startfile(str(self.support))
        else:
            subprocess.Popen(
                ["open" if sys.platform == "darwin" else "xdg-open", str(self.support)]
            )

    def stop(self):
        if self.stopped:
            return
        self.stopped = True
        if self.url and self.preference.get("mode") in {"remote", "server"}:
            # Capture a completion immediately followed by closing the window.
            settings = self.runtime.settings if self.runtime else Settings.load(self.default_config)
            try:
                self._remember_setup(self.url, settings)
            except (URLError, OSError, ValueError):
                pass
        self.operation_cancel.set()
        if self.connection_capability:
            self.connection_capability.revoke()
        if self._remote:
            self._remote.disconnect()
        with self.lock:
            setup_window, self.setup_window = self.setup_window, None
        if setup_window:
            try:
                setup_window.destroy()
            except Exception:
                logging.debug("Setup window already closed during shutdown", exc_info=True)
        if self.runtime:
            self.runtime.stop()


def main():
    if dispatch_module(sys.argv[1:]):
        return
    parser = argparse.ArgumentParser(description=f"{DISPLAY_NAME} native research desktop")
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument(
        "--config", type=Path, help="Open an existing workspace configuration"
    )
    choice.add_argument(
        "--connect", help="Connect to an existing loopback HTTP service"
    )
    parser.add_argument("--support-dir", type=Path, default=support_directory())
    parser.add_argument(
        "--no-worker",
        action="store_true",
        help="Do not start a worker (inspection/testing)",
    )
    parser.add_argument(
        "--smoke-test",
        type=Path,
        help="Write a rendered-window receipt and close (testing)",
    )
    parser.add_argument(
        "--connection-smoke-test",
        type=Path,
        help="Inspect the trusted connection window and close",
    )
    parser.add_argument("--ssh-profile", help="Open a saved SSH workspace by profile ID")
    args = parser.parse_args()
    support = args.support_dir.expanduser().resolve()
    default_config = bootstrap(support)
    logging.basicConfig(
        filename=support / "native.log",
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    import webview
    from webview.menu import Menu, MenuAction, MenuSeparator

    webview.settings["ALLOW_FILE_URLS"] = False
    webview.settings["ALLOW_DOWNLOADS"] = True  # Use the native Save dialog for result files.
    webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
    desktop = Desktop(support, default_config, start_worker=not args.no_worker)
    preference = (
        {"mode": "remote", "profile_id": args.ssh_profile}
        if args.ssh_profile
        else
        {"mode": "server", "url": args.connect}
        if args.connect
        else {"mode": "local", "config": str(args.config.resolve())}
        if args.config
        else desktop.preference
        if desktop.preference
        else {"mode": "local", "config": str(default_config)}
    )
    loading = (Path(__file__).parent / "resources" / "startup.html").read_text(encoding="utf-8")
    # Deliberately no js_api: this window may display a remote server's HTML.
    desktop.window = webview.create_window(
        DISPLAY_NAME,
        html=loading,
        width=1440,
        height=940,
        min_size=(960, 660),
        background_color="#f3f6f4",
        text_select=True,
    )

    def on_loaded():
        current = urlsplit(desktop.window.get_current_url() or "")
        expected = urlsplit(desktop.url or "")
        if (
            not desktop.url
            or (current.scheme, current.netloc) != (expected.scheme, expected.netloc)
            or current.path not in {"", "/"}
        ):
            return
        logging.info("Workspace document loaded: %s", desktop.url)
        startup_failure = desktop.window.evaluate_js("window.ciraStartupError || null")
        if startup_failure:
            logging.error("Frontend startup failed: %s", startup_failure)
        if desktop.runtime and desktop.preference.get("mode") == "local":
            token = json.dumps(desktop.runtime.native_token)
            desktop.window.evaluate_js(
                "window.ciraNative={chooseFolder:async()=>{const r=await fetch('/api/native/folder',{method:'POST',headers:{'Content-Type':'application/json','X-Research-Client':'desktop','X-Cira-Native':"
                + token
                + "},body:'{}'});const v=await r.json();if(!r.ok)throw new Error(v.error);return v.path;},openConnection:async()=>{await fetch('/api/native/connection',{method:'POST',headers:{'Content-Type':'application/json','X-Research-Client':'desktop','X-Cira-Native':"
                + token + "},body:'{}'});}};"
            )
            if desktop.connection_capability:
                try:
                    capability = desktop.connection_capability
                    token = capability.activate(desktop.window.get_current_url())
                    desktop.window.evaluate_js(capability.script(token))
                except PermissionError:
                    pass
        desktop.window.evaluate_js(
            "window.ciraWorkspace=" + json.dumps(desktop.workspace_location())
            + ";window.dispatchEvent(new Event('cira-native-ready'));"
        )
        desktop.window.evaluate_js("""document.addEventListener('click', function(e) {
          const a=e.target.closest('a[href]'); if(!a)return;
          const u=new URL(a.href,location.href);
          if(!['http:','https:','mailto:'].includes(u.protocol)){e.preventDefault();return;}
          if(u.origin!==location.origin){a.target='_blank';a.rel='noopener noreferrer';}
        }, true);""")
        if args.smoke_test:
            try:
                deadline = time.monotonic() + 10
                state = {}
                while time.monotonic() < deadline:
                    state = desktop.window.evaluate_js("""({title:document.title,
                        text:document.body.innerText, ready:document.readyState,
                        loading: document.querySelector('#root') ? document.querySelector('.app-shell')?.dataset.ready!=='true' : !document.querySelector('#loading')?.hidden,
                        nativeFolderPicker: typeof window.ciraNative?.chooseFolder==='function',
                        workspaceLocation: window.ciraWorkspace,
                        bridge: Object.keys(window.pywebview?.api || {}),
                        error: document.querySelector('#toast')?.hidden === false
                            ? document.querySelector('#toast').textContent : ''})""")
                    if state.get("ready") == "complete" and not state.get("loading"):
                        break
                    time.sleep(0.1)
                ok = (
                    state.get("ready") == "complete"
                    and not state.get("loading")
                    and not state.get("error")
                    and not state.get("bridge")
                )
                write_json(
                    args.smoke_test,
                    {
                        "ok": ok,
                        "renderer": renderer(),
                        "url": desktop.url,
                        "system": inspect_server(desktop.url),
                        "document": state,
                    },
                )
            finally:
                desktop.window.destroy()

    def on_before_load():
        if desktop.connection_capability:
            desktop.connection_capability.revoke()

    desktop.window.events.before_load += on_before_load
    desktop.window.events.loaded += on_loaded
    desktop.window.events.closed += desktop.stop
    menu = [
        Menu(
            "工作空间",
            [
                MenuAction("本地 / 服务器连接…", desktop.connect_server),
                MenuSeparator(),
                MenuAction("打开本地工作空间…", desktop.open_workspace),
                MenuAction("返回本地工作空间", lambda: desktop.begin("local")),
                MenuAction("断开服务器连接", lambda: desktop.begin("disconnect")),
                MenuSeparator(),
                MenuAction("显示应用文件", desktop.show_support),
            ],
        )
    ]

    def start():
        try:
            if sys.platform == "win32" and getattr(desktop.window, "native", None) is not None:
                try:
                    ico = Path(__file__).parent / "web" / "cira-icon.ico"
                    if ico.is_file():
                        from System.Drawing import Icon
                        desktop.window.native.Icon = Icon(str(ico))
                except Exception:
                    pass
            desktop.connect(preference)
            if args.connection_smoke_test:
                desktop.connect_server()
                window = desktop.setup_window
                window.events.loaded.wait(15)
                deadline = time.monotonic() + 10
                state = {}
                while time.monotonic() < deadline:
                    state = window.evaluate_js("""({title:document.title,ready:document.readyState,
                        text:document.body.innerText, bridge:Object.keys(window.pywebview?.api || {}),
                        password:document.querySelector('#password').value,
                        localConfig:document.querySelector('#local-config').textContent,
                        error:document.querySelector('#error').hidden ? '' : document.querySelector('#error').textContent,
                        bridgeReady:document.body.dataset.native === 'true'})""")
                    if state.get("localConfig") == str(default_config):
                        break
                    time.sleep(0.1)
                ok = (
                    state.get("bridgeReady")
                    and state.get("password") == ""
                    and "connect" in state.get("bridge", [])
                    and not state.get("error")
                    and state.get("localConfig") == str(default_config)
                )
                write_json(
                    args.connection_smoke_test,
                    {"ok": bool(ok), "renderer": renderer(), "document": state},
                )
                window.destroy()
                desktop.window.destroy()
        except Exception as exc:
            logging.exception("Native desktop startup failed")
            desktop.window.load_html(startup_error(loading, exc))
            receipt = args.smoke_test or args.connection_smoke_test
            if receipt:
                write_json(receipt, {"error": str(exc)})
                desktop.window.destroy()

    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("org.cira.desktop")
        except Exception:
            pass
    start_kwargs = {"gui": renderer(), "menu": menu, "private_mode": True}
    if sys.platform.startswith("linux"):
        icon_png = Path(__file__).parent / "web" / "cira-icon.png"
        if icon_png.is_file():
            start_kwargs["icon"] = str(icon_png)
    try:
        webview.start(start, **start_kwargs)
    finally:
        desktop.stop()
        # Window-close callbacks are asynchronous; finish joining before Python exits.
        if desktop.runtime:
            desktop.runtime.stop()
    receipt = args.smoke_test or args.connection_smoke_test
    if receipt and not json.loads(receipt.read_text(encoding="utf-8")).get("ok"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
