"""Owned-process replacement: real worker, busy durable command, stable reuse."""
import json
import sqlite3
import subprocess
import sys
import time

import psutil
import pytest

from cira.config import Settings, write_json
from cira.desktop import ensure_worker, worker_status
from cira.host_jobs import HostJobs, command
from cira.runtime import CODE_IDENTITY, UpgradePending, upgrade_guard, retire_process


def test_code_identity_ignores_generated_resource_bytecode(tmp_path, monkeypatch):
    from cira import runtime
    source = tmp_path / 'runtime.py'
    source.write_text('# source')
    resources = tmp_path / 'resources'
    resources.mkdir()
    prompt = resources / 'prompt.md'
    prompt.write_text('prompt')
    monkeypatch.setattr(runtime, '__file__', str(source))
    original = runtime._code_identity()
    cache = resources / '__pycache__'
    cache.mkdir()
    (cache / 'probe.cpython-312.pyc').write_bytes(b'generated')
    assert runtime._code_identity() == original
    prompt.write_text('updated prompt')
    # Explicitly advance the timestamp: some filesystems coalesce rapid writes.
    import os
    stat = prompt.stat()
    os.utime(prompt, ns=(stat.st_atime_ns, original['modified'] + 1_000_000_000))
    assert runtime._code_identity() != original


def test_worker_reuses_current_generation_and_defers_busy_replacement(tmp_path):
    config = tmp_path / 'config.json'
    write_json(config, {'workspace': 'workspace', 'data_root': 'data', 'knowledge_root': 'knowledge'})
    settings = Settings.load(config)
    jobs = HostJobs(settings, 'upgrade')
    try:
        first = ensure_worker(settings)
        assert first['started'] and first['code_identity'] == CODE_IDENTITY
        current = ensure_worker(settings)
        assert not current['started'] and current['pid'] == first['pid']

        # Simulate an older startup receipt without weakening PID/start-time ownership.
        receipt = settings.workspace / 'worker.json'
        old = json.loads(receipt.read_text())
        old['code_identity'] = {**CODE_IDENTITY, 'generation': 0}
        write_json(receipt, old)
        busy = jobs.run('local', 'busy', command([sys.executable, '-c', 'import time; time.sleep(30)']), wait_seconds=0)
        assert busy['status'] == 'running'
        pending = ensure_worker(settings)
        assert pending['upgrade_pending'] and pending['pid'] == first['pid']
        assert '作业记录已保留' in pending['message']
        assert psutil.pid_exists(first['pid'])
        assert jobs.status('busy')['status'] == 'running'

        jobs.cancel('busy')
        deadline = time.monotonic() + 5
        while jobs.status('busy')['status'] == 'running' and time.monotonic() < deadline:
            time.sleep(.05)
        assert jobs.status('busy')['status'] == 'cancelled'
        updated = ensure_worker(settings)
        assert updated['started'] and updated['pid'] != first['pid']
        assert updated['code_identity'] == CODE_IDENTITY and not updated['upgrade_required']
        assert not ensure_worker(settings)['started']
    finally:
        if jobs._path('busy').exists():
            jobs.cancel('busy')
        status = worker_status(settings)
        if status['running']:
            process = psutil.Process(status['pid'])
            process.terminate()
            process.wait(timeout=5)


def test_upgrade_guard_preserves_active_turn_and_allows_finished_state(tmp_path):
    settings = Settings(workspace=tmp_path, data_root=tmp_path / 'data', knowledge_root=tmp_path / 'knowledge')
    with sqlite3.connect(tmp_path / 'research.sqlite3') as db:
        db.execute('CREATE TABLE agent_turns(finish_reason TEXT)')
        db.execute('INSERT INTO agent_turns VALUES(NULL)')
    with pytest.raises(UpgradePending, match='任务状态已保留'):
        with upgrade_guard(settings):
            pytest.fail('An active turn must not be retired')
    with sqlite3.connect(tmp_path / 'research.sqlite3') as db:
        assert db.execute('SELECT finish_reason FROM agent_turns').fetchone() == (None,)
        db.execute("UPDATE agent_turns SET finish_reason='completed'")
    with upgrade_guard(settings):
        pass


@pytest.mark.skipif(sys.platform == 'win32', reason='POSIX children can remain zombies until their owner reaps them')
def test_retiring_a_nonchild_accepts_exited_but_unreaped_process():
    code = ('import subprocess,sys,time; '
            'p=subprocess.Popen([sys.executable,"-c","import time; time.sleep(30)"]); '
            'print(p.pid,flush=True); time.sleep(30)')
    owner = subprocess.Popen([sys.executable, '-c', code], stdout=subprocess.PIPE, text=True)
    process = psutil.Process(int(owner.stdout.readline()))
    try:
        retire_process(process, timeout=2)
        assert not process.is_running() or process.status() == psutil.STATUS_ZOMBIE
    finally:
        owner.terminate()
        owner.wait(timeout=5)
        owner.stdout.close()
