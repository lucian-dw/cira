"""Small stdlib-only program sent to the SSH server, before the package exists."""

# Official release archive, extracted as data; no downloaded installer script is run.
PYTHON_BOOTSTRAP = r'''
set -eu
umask 077
fail() { printf '%s\n' "$1" >&2; exit 1; }
[ "$(uname -s)" = Linux ] || fail '自动部署只支持 Linux 服务器'
root=$1
requested=$2
case "$root" in '~/'*) root="$HOME/${root#\~/}" ;; /*) ;; *) fail '部署目录必须为绝对路径或以 ~/ 开头' ;; esac
case "$requested" in '~/'*) requested="$HOME/${requested#\~/}" ;; esac
if "$requested" -c 'import sys, venv, ensurepip; assert sys.version_info >= (3, 11)' >/dev/null 2>&1; then
    "$requested" -c 'import json,sys; print(json.dumps({"ok":True,"python":sys.executable}))'
    exit 0
fi
mkdir -p "$root"
root=$(cd "$root" && pwd -P)
[ "$root" != / ] && [ "$root" != "$HOME" ] || fail '请选择独立部署目录，不能使用根目录或整个用户目录'
if [ -x "$root/tools/bootstrap/bin/python" ]; then
    "$root/tools/bootstrap/bin/python" -c 'import json,sys; print(json.dumps({"ok":True,"python":sys.executable}))'
    exit 0
fi
arch=$(uname -m)
case "$arch" in x86_64|aarch64) ;; *) fail '自动安装 Python 仅支持 Linux x86_64 / aarch64；请在高级设置指定 Python 3.11+' ;; esac
command -v timeout >/dev/null 2>&1 || fail '缺少 timeout 命令；请在高级设置指定 Python 3.11+，或请管理员安装 coreutils'
mkdir -p "$root/tools" "$root/cache" "$root/python"
uv="$root/tools/uv"
if [ ! -x "$uv" ]; then
    printf 'CIRA_SETUP 正在下载环境安装工具…\n' >&2
    name="uv-$arch-unknown-linux-gnu"
    url="https://github.com/astral-sh/uv/releases/download/0.13.6/$name.tar.gz"
    archive="$root/tools/.uv-download.tar.gz"
    if command -v curl >/dev/null 2>&1; then
        curl --fail --location --proto '=https' --proto-redir '=https' --tlsv1.2 --connect-timeout 10 --max-time 120 --retry 0 --output "$archive" "$url" || fail '无法下载官方 uv；请检查服务器访问 GitHub 的网络、校园网或 VPN，或指定已安装的 Python 3.11+'
    elif command -v wget >/dev/null 2>&1; then
        timeout 120 wget --https-only --timeout=30 --tries=1 -O "$archive" "$url" || fail '无法下载官方 uv；请检查服务器访问 GitHub 的网络，或指定已安装的 Python 3.11+'
    else
        fail '服务器缺少 curl/wget；请在高级设置指定已安装的 Python 3.11+'
    fi
    tar -xzf "$archive" -C "$root/tools" --strip-components=1 "$name/uv"
    chmod 700 "$uv"
    rm -f "$archive"
fi
export UV_PYTHON_INSTALL_DIR="$root/python" UV_PYTHON_BIN_DIR="$root/tools/bin"
export UV_CACHE_DIR="$root/cache" UV_PYTHON_CACHE_DIR="$root/cache/python"
export UV_PYTHON_INSTALL_BIN=false UV_NO_MODIFY_PATH=1 UV_HTTP_TIMEOUT=30 UV_HTTP_RETRIES=0
printf 'CIRA_SETUP 正在安装 Python 3.12…\n' >&2
timeout 300 "$uv" --no-config python install 3.12 || fail 'Python 3.12 安装失败或超时；请检查服务器访问 GitHub 的网络，或指定已安装的 Python 3.11+'
printf 'CIRA_SETUP 正在创建基础环境…\n' >&2
timeout 90 "$uv" --no-config venv --python 3.12 "$root/tools/bootstrap" || fail '无法创建应用专用 Python 环境；请检查部署目录权限和可用磁盘空间'
"$root/tools/bootstrap/bin/python" -c 'import json,sys; print(json.dumps({"ok":True,"python":sys.executable}))'
'''

SCRIPT = r'''
import http.client
import json
import os
from pathlib import Path
import platform
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
import zipfile

def absolute(value):
    path = Path(value).expanduser()
    if not path.is_absolute():
        raise ValueError("远程路径必须为绝对路径或以 ~/ 开头")
    return path.resolve()

def run(argv, timeout):
    env = dict(os.environ, PIP_NO_INPUT="1", PIP_DEFAULT_TIMEOUT="20", PIP_RETRIES="0")
    result = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, env=env)
    if result.returncode:
        detail = (result.stderr or result.stdout)[-1800:]
        raise RuntimeError("命令执行失败：" + detail)

def progress(message):
    print("CIRA_SETUP " + message, file=sys.stderr, flush=True)

def prepare(request):
    if platform.system() != "Linux":
        raise ValueError("远程托管服务需要 Linux 服务器")
    if sys.version_info < (3, 11):
        raise ValueError("远程服务需要 Python 3.11 或更新版本；请在高级设置指定解释器")
    if request["mode"] == "existing":
        config = absolute(request["config_path"])
        if not config.is_file():
            raise ValueError("找不到已有配置：" + str(config))
        return {"config": str(config), "python": sys.executable, "needs_install": False}
    root = absolute(request["remote_root"])
    if root in (Path("/"), Path.home().resolve()):
        raise ValueError("请选择独立的远程部署目录，不能使用根目录或整个用户目录")
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    manifest = root / "runtime.json"
    config = root / "config.json"
    if manifest.exists():
        values = json.loads(manifest.read_text(encoding="utf-8"))
        # Keep the venv's symlink spelling: resolving it would select base Python.
        python = Path(values["python"]).expanduser().absolute()
        if not python.is_relative_to(root) or not python.is_file() or not config.is_file():
            raise ValueError("已有部署的解释器或配置缺失；请检查 runtime.json，或选择新的部署目录")
        if request.get('upgrade_runtime'):
            return {'root':str(root),'needs_install':True}
        return {"root": str(root), "config": str(config), "python": str(python), "needs_install": False}
    return {"root": str(root), "needs_install": True}

def install(request):
    root = absolute(request["root"])
    archive = absolute(request["archive"])
    release = root / "releases" / uuid.uuid4().hex[:12]
    release.mkdir(parents=True, mode=0o700)
    source = release / "source"
    source.mkdir()
    progress("正在展开工作台安装包…")
    with zipfile.ZipFile(archive) as bundle:
        for member in bundle.infolist():
            target = (source / member.filename).resolve()
            if not target.is_relative_to(source) or (member.external_attr >> 16) & 0o170000 == 0o120000:
                raise ValueError("部署包包含不允许的路径")
        bundle.extractall(source)
    if not (source / "pyproject.toml").is_file() or not (source / "src/cira").is_dir():
        raise ValueError("部署包缺少 pyproject.toml 或 src/cira")
    venv = release / "venv"
    progress("正在创建独立运行环境…")
    run([sys.executable, "-m", "venv", str(venv)], 90)
    python = venv / "bin/python"
    progress("正在下载与安装依赖…")
    # Reuse pip's download cache and compile imported modules on demand.
    run([str(python), "-m", "pip", "--disable-pip-version-check", "install", "--no-compile", str(source)], 420)
    progress("正在保存工作台配置…")
    for name in ("workspace", "data", "knowledge"):
        (root / name).mkdir(exist_ok=True, mode=0o700)
    for incoming in (source / "knowledge").rglob("*"):
        if incoming.is_file():
            target = root / "knowledge" / incoming.relative_to(source / "knowledge")
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                with target.open("xb") as handle:
                    handle.write(incoming.read_bytes())
            except FileExistsError:
                pass
    config = root / "config.json"
    try:
        with config.open("x", encoding="utf-8") as handle:
            json.dump({"workspace": "workspace", "data_root": "data", "knowledge_root": "knowledge",
                "backend_roots": {}, "cases": {}, "max_concurrent": 1,
                "execution": "linux-bwrap" if shutil.which("bwrap") else "development",
                "provider": "deepseek-official", "model": "deepseek-flash", "api_enabled": False}, handle, indent=2)
        config.chmod(0o600)
    except FileExistsError:
        pass
    manifest = root / "runtime.json"
    temporary = root / "runtime.json.tmp"
    temporary.write_text(json.dumps({"python": str(python), "source": str(source), 'protocol':'scientific-workflow-v1'}, indent=2), encoding="utf-8")
    temporary.replace(manifest)
    archive.unlink()
    return {"root": str(root), "config": str(config), "python": str(python), "needs_install": False}

def start(request):
    from cira.config import Settings
    try:
        from cira.runtime import CODE_IDENTITY, upgrade_guard, UpgradePending, retire_process
    except ImportError:
        raise ValueError('远程 Python 环境中的工作台代码待更新；请在连接设置启用「更新远程工作台」后重试，或更新已有源码环境。当前任务保留。') from None
    import psutil
    config = absolute(request["config"])
    settings = Settings.load(config)
    port = request["service_port"]
    receipt = absolute(request["root"]) / "service.json" if request.get("root") else None
    auto_port = bool(receipt and request.get("auto_port"))
    if auto_port and receipt.exists():
        port = int(json.loads(receipt.read_text(encoding="utf-8"))["port"])
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    def inspect():
        url = "http://127.0.0.1:" + str(port) + "/api/system"
        with opener.open(url, timeout=2) as response:
            result = json.loads(response.read(65536))
        if result.get("runtime") != "owned-python" or result.get("workspace") != str(settings.workspace):
            raise ValueError("该端口已被其他服务或其他科研工作区占用；请修改远程服务端口")
        return result
    def complete(system, reused):
        if receipt:
            temporary = receipt.with_suffix(".tmp")
            temporary.write_text(json.dumps({"port": port, "config": str(config), "code_identity": system.get("code_identity"), "process": system.get("process")}), encoding="utf-8")
            temporary.replace(receipt)
        return {"system": system, "reused": reused, "service_port": port}
    def retire(system):
        identity = system.get('process')
        if identity:
            process = psutil.Process(identity['pid'])
            if abs(process.create_time() - identity['process_started']) >= .01:
                raise ValueError('旧服务进程身份已变化；请重新连接后重试更新')
        else:
            # Legacy services expose no PID. Find the actual listener and verify
            # its owned command/config rather than stopping a guessed process.
            listeners = [c.pid for c in psutil.net_connections(kind='tcp')
                         if c.laddr.port == port and c.status == 'LISTEN' and c.pid]
            if len(set(listeners)) != 1:
                raise ValueError('无法确认旧服务进程；请在服务器停止此工作区的旧服务后重试，实验记录保留')
            process = psutil.Process(listeners[0])
        args = process.cmdline()
        if ('cira.cli' not in args or 'desktop' not in args or '--config' not in args
                or absolute(args[args.index('--config') + 1]) != config):
            raise ValueError('无法确认该监听进程属于此工作区；请手动停止旧服务后重试')
        with upgrade_guard(settings):
            progress('正在更新空闲工作台服务…')
            retire_process(process)

    try:
        system = inspect()
    except (urllib.error.URLError, ValueError, OSError, http.client.HTTPException):
        system = None
    if system is not None:
        if system.get('code_identity') == CODE_IDENTITY and system.get('protocol') == 'scientific-workflow-v1':
            from cira.desktop import ensure_worker
            worker = ensure_worker(settings)
            if worker.get('upgrade_pending'):
                raise UpgradePending(worker['message'])
            return complete(inspect(), True)
        retire(system)
    elif not auto_port:
        with socket.socket() as check:
            if check.connect_ex(('127.0.0.1', port)) == 0:
                raise ValueError('该端口已有其他服务或工作区；请修改远程服务端口')
    with socket.socket() as check:
        if check.connect_ex(("127.0.0.1", port)) == 0:
            with socket.socket() as available:
                available.bind(("127.0.0.1", 0))
                port = available.getsockname()[1]
    log_dir = Path.home() / ".local/state/cira"
    log_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    log = log_dir / ("desktop-" + str(port) + ".log")
    with log.open("ab") as output:
        process = subprocess.Popen([sys.executable, "-m", "cira.cli", "--config", str(config),
            "desktop", "--port", str(port)], cwd=config.parent, stdin=subprocess.DEVNULL,
            stdout=output, stderr=output, start_new_session=True, close_fds=True)
    deadline = time.monotonic() + 25
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError("服务启动退出，请检查远程日志：" + str(log))
        try:
            system = inspect()
            if system.get('code_identity') != CODE_IDENTITY:
                raise ValueError('新服务的代码身份与所选环境不一致；请检查运行环境后重试')
            if system.get('worker', {}).get('upgrade_required'):
                raise UpgradePending('Worker 正在执行任务；请等待完成或暂停任务后重试更新后台')
            return complete(system, False)
        except (urllib.error.URLError, OSError):
            time.sleep(0.25)
    raise RuntimeError("服务启动超时，请检查远程日志：" + str(log))

try:
    request = json.load(sys.stdin)
    result = {"prepare": prepare, "install": install, "start": start}[request.pop("action")](request)
    print(json.dumps({"ok": True, **result}, ensure_ascii=False), flush=True)
except Exception as error:
    print(json.dumps({"ok": False, "message": str(error)}, ensure_ascii=False), flush=True)
    sys.exit(1)
'''
