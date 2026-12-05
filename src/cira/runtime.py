"""Commands for owned Python processes, in a checkout or a frozen desktop app."""
import json
import runpy
import sqlite3
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path


def _code_identity():
    from . import __version__
    root = Path(sys.executable if getattr(sys, 'frozen', False) else __file__).resolve()
    files = [root] if getattr(sys, 'frozen', False) else [
        *root.parent.rglob('*.py'), *root.parent.joinpath('resources').rglob('*'),
        root.parent / 'web/app/index.html']
    stamps = [p.stat() for p in files if p.is_file()
              and '__pycache__' not in p.parts and p.suffix not in {'.pyc', '.pyo'}]
    return {'version': __version__, 'source': str(root.parent),
            'generation': max(s.st_ctime_ns for s in stamps),
            'modified': max(s.st_mtime_ns for s in stamps)}


# Capture once, before loading the runtime. Reading the disk again would label an
# old interpreter with the files installed over it during an upgrade.
CODE_IDENTITY = _code_identity()


class UpgradePending(RuntimeError):
    pass


def retire_process(process, timeout=10):
    """Wait for an owned process to exit, including an unreaped POSIX child."""
    import psutil

    try:
        process.terminate()
        deadline = time.monotonic() + timeout
        while process.is_running() and process.status() != psutil.STATUS_ZOMBIE:
            if time.monotonic() >= deadline:
                raise UpgradePending('旧进程正在结束请求；请稍后重试更新，任务状态已保留。')
            time.sleep(.05)
    except psutil.NoSuchProcess:
        pass


@contextmanager
def upgrade_guard(settings):
    """Hold admissions while retiring an idle process; leave active work intact."""
    from .filelock import lock_file

    with (settings.workspace / 'ssh-jobs.lock').open('a') as admissions:
        lock_file(admissions)
        path = settings.workspace / 'research.sqlite3'
        db = sqlite3.connect(path, timeout=5) if path.exists() else None
        try:
            if db:
                db.execute('BEGIN IMMEDIATE')
                tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                checks = {
                    'jobs': "status IN ('queued','running','cancelling','unknown')",
                    'agent_turns': 'finish_reason IS NULL',
                    'research_analyses': "status='running'",
                    'desktop_actions': "status='running'",
                    'scientific_records': "kind='workflow' AND json_extract(body,'$.status') NOT IN "
                        "('completed','completed_with_failures','failed','cancelled') "
                        "AND NOT coalesce(json_extract(body,'$.paused'),0)",
                }
                for table, condition in checks.items():
                    if table in tables and db.execute(f'SELECT 1 FROM {table} WHERE {condition} LIMIT 1').fetchone():
                        raise UpgradePending('后台正在执行任务；请等待完成或暂停／停止任务后，重试更新后台。任务状态已保留。')
            for namespace in ('host-jobs', 'command-jobs', 'ssh-jobs'):
                for receipt in (settings.workspace / namespace).glob('*/*.json'):
                    if json.loads(receipt.read_text(encoding='utf-8')).get('status') not in {'completed', 'failed', 'cancelled', 'timed_out'}:
                        raise UpgradePending('后台命令或安装正在运行；请等待完成或停止作业后重试更新。作业记录已保留。')
            yield
        finally:
            if db:
                db.rollback()
                db.close()


OWNED_MODULES = frozenset({
    "cira.cli",
    "cira.desktop_actions",
    "cira.analysis",
    "cira.experiments.runner",
    "cira.ssh_remote",
    'cira.library_installer',
})


def detached_process():
    """Keep owned workers alive when the window or launching terminal closes."""
    if sys.platform == 'win32':
        return {'creationflags': subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP}
    return {'start_new_session': True}


def python_command(module: str, *arguments: object) -> list[str]:
    if module not in OWNED_MODULES:
        raise ValueError(f"Not an owned runtime entry point: {module}")
    flag = "--module" if getattr(sys, "frozen", False) else "-m"
    return [sys.executable, flag, module, *(str(value) for value in arguments)]


def dispatch_module(arguments: list[str]) -> bool:
    """Run before importing the GUI, so workers never create application windows."""
    if not arguments or arguments[0] != "--module":
        return False
    if len(arguments) < 2 or arguments[1] not in OWNED_MODULES:
        raise SystemExit("Unknown owned runtime module")
    sys.argv = [arguments[1], *arguments[2:]]
    runpy.run_module(arguments[1], run_name="__main__")
    return True
