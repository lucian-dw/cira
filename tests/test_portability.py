import json
import subprocess
import sys

from cira.config import Settings, write_json
from cira.filelock import lock_file


def test_process_lock_releases_after_owner_exits(tmp_path):
    path = tmp_path / 'worker.lock'
    script = '''
import sys
from cira.filelock import lock_file
with open(sys.argv[1], 'a') as handle:
    try:
        lock_file(handle, blocking=False)
    except BlockingIOError:
        sys.exit(42)
'''
    command = [sys.executable, '-c', script, str(path)]
    with path.open('a') as handle:
        lock_file(handle)
        assert subprocess.run(command).returncode == 42
    assert subprocess.run(command).returncode == 0


def test_utf8_workspace_and_research_state(tmp_path):
    root = tmp_path / '反问题研究'
    root.mkdir()
    config = root / '设置.json'
    write_json(config, {'workspace': '实验', 'data_root': '数据', 'knowledge_root': '经验'})
    settings = Settings.load(config)
    record = settings.workspace / '研究.json'
    expected = {'发现': 'σ 降低；需要更多证据 🔬'}
    write_json(record, expected)
    assert json.loads(record.read_bytes().decode('utf-8')) == expected
