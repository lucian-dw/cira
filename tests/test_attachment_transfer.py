"""Project input copies: real receiver bytes, SSH protocol and existing action policy."""

import asyncio
import gzip
import io
from pathlib import Path
import shlex
import subprocess
import sys

import pytest

from cira.action_policy import ActionPolicy
from cira.agent.attachments import AttachmentStore
from cira.agent.attachment_files import fingerprint, receive
from cira.agent.attachment_transfer import AttachmentTransfer
from cira.agent.messages import ToolCall
from cira.agent.workspace_tools import Workspace, workspace_registry
from cira.config import Settings, SSHHost
from cira.experiments.service import ExperimentService
from cira.projects import Projects


@pytest.fixture
def context(tmp_path, request, monkeypatch):
    root = tmp_path / 'project with spaces'
    root.mkdir()
    settings = Settings(workspace=tmp_path / 'state', data_root=tmp_path / 'assets',
                        knowledge_root=tmp_path / 'knowledge')
    executor = getattr(request, 'param', 'local')
    if executor != 'local':
        from cira.agent.workspace_io import operate
        settings.ssh_hosts[executor] = SSHHost(destination='research@compute', config_file='/ssh/config with spaces')
        monkeypatch.setattr('cira.agent.workspace_tools.remote_operation',
                            lambda settings, host, root, operation, args: operate(root, operation, args))
    projects = Projects(settings)
    project = projects.open(str(root), trusted=True, executor_id=executor)
    sid = projects.create_session(project['id'])['id']
    store = AttachmentStore(settings.workspace, sid)

    async def chunks():
        yield gzip.compress(b'research data\n')

    saved = asyncio.run(store.upload('CT 测试 $(literal).gz', chunks()))
    return settings, projects, project, sid, store, saved


def test_paths_reach_agent_and_same_host_can_extract_original(context):
    settings, projects, project, sid, store, saved = context
    assert saved['path_scope'] == 'harness_host'
    source = Path(saved['source_path'])
    assert source.is_absolute() and source == store.original(saved['attachment_id'])[0]
    assert source.parent == settings.workspace / 'attachments'
    output = Path(project['root_uri']) / 'data' / 'attachments' / saved['attachment_id'] / 'expanded.txt'
    code = ('import gzip,pathlib; p=pathlib.Path(' + repr(str(output)) + '); '
            'p.parent.mkdir(parents=True,exist_ok=True); p.write_bytes(gzip.open(' + repr(str(source)) + ',"rb").read())')
    subprocess.run([sys.executable, '-c', code], cwd=project['root_uri'], check=True)
    assert output.read_bytes() == b'research data\n'
    assert source.exists()


def test_local_copy_reuse_and_no_overwrite(context):
    settings, projects, project, sid, store, saved = context
    transfer = AttachmentTransfer(Workspace(settings, sid))
    first = transfer.transfer(saved['attachment_id'])
    path = Path(first['path'])
    assert path.relative_to(project['root_uri']).as_posix() == first['relative_path']
    assert first['executor_id'] == 'local' and first['original_preserved']
    assert path.read_bytes() == Path(saved['source_path']).read_bytes()
    assert not first['reused']
    before = path.stat().st_mtime_ns
    assert transfer.transfer(saved['attachment_id'])['reused']
    assert path.stat().st_mtime_ns == before
    path.write_bytes(b'changed independently')
    with pytest.raises(ValueError, match='refusing to overwrite'):
        transfer.transfer(saved['attachment_id'])
    assert path.read_bytes() == b'changed independently'


def test_other_session_and_untrusted_project_cannot_transfer(context):
    settings, projects, project, sid, store, saved = context
    other = projects.create_session(project['id'])['id']
    with pytest.raises(ValueError, match='not published'):
        AttachmentTransfer(Workspace(settings, other)).transfer(saved['attachment_id'])
    projects.update(project['id'], {'trusted': False})
    with pytest.raises(PermissionError, match='trust'):
        AttachmentTransfer(Workspace(settings, sid)).transfer(saved['attachment_id'])
    assert not (Path(project['root_uri']) / 'data').exists()


@pytest.mark.parametrize('corruption', ['truncated', 'extra', 'changed'])
def test_receiver_rejects_incomplete_or_corrupted_bytes(tmp_path, corruption):
    original = tmp_path / 'source'
    original.write_bytes(b'original data')
    raw = {'truncated': b'original', 'extra': b'original data extra', 'changed': b'changed! data'}[corruption]
    relative = 'data/attachments/attachment-test/source.gz'
    with pytest.raises(ValueError, match='size|SHA-256'):
        receive(tmp_path, relative, io.BytesIO(raw), fingerprint(original))
    assert not (tmp_path / relative).exists()
    assert not list(tmp_path.rglob('*.partial'))


@pytest.mark.parametrize('redirect', ['outside', 'inside'])
def test_transfer_rejects_symlinked_input_directory(context, tmp_path, redirect):
    settings, projects, project, sid, store, saved = context
    root = Path(project['root_uri'])
    target = tmp_path / 'outside' if redirect == 'outside' else root / 'other'
    target.mkdir()
    (root / 'data').symlink_to(target, target_is_directory=True)
    with pytest.raises(ValueError, match='symbolic link|outside'):
        AttachmentTransfer(Workspace(settings, sid)).transfer(saved['attachment_id'])
    assert not list(target.iterdir())


@pytest.mark.parametrize('context', ['local', 'compute'], indirect=True)
def test_registry_uses_existing_permission_gate(context):
    settings, projects, project, sid, store, saved = context
    service = ExperimentService(settings)
    tool = workspace_registry(service, sid).snapshot()['transfer_attachment']
    args = tool.prepare({'attachment_id': saved['attachment_id']})
    item = {'spec': tool, 'args': args, 'call': ToolCall('transfer-call', tool.name, args), 'intent': 'transfer-intent'}
    gate = ActionPolicy(service, sid)
    envelope = gate.envelope(item)
    assert envelope.risk == 'R2' and envelope.effect == 'state'
    assert envelope.executor_id == project['executor_id']
    assert envelope.network == ([] if project['executor_id'] == 'local' else ['compute'])
    assert envelope.targets == [f"data/attachments/{saved['attachment_id']}/{saved['name']}"]
    assert envelope.file_versions[-1]['sha256'] == fingerprint(saved['source_path'])['sha256']
    assert gate.deterministic(envelope)[0] == 'ask'
    assert not (Path(project['root_uri']) / 'data').exists()
    projects.update(project['id'], {'grants': {'full_access': True}})
    projects.set_settings(sid, {'permission_mode': 'full_access'})
    assert gate.deterministic(gate.envelope(item))[0] == 'allow'
    projects.update(project['id'], {'trusted': False})
    assert gate.deterministic(envelope)[0] == 'deny'


@pytest.mark.parametrize('context', ['compute'], indirect=True)
def test_ssh_streaming_uses_config_and_reuses_remote_copy(context, monkeypatch):
    settings, projects, project, sid, store, saved = context
    workspace = Workspace(settings, sid)
    transfer = AttachmentTransfer(workspace)
    real_run = subprocess.run
    commands = []

    def loopback(command, **kwargs):
        commands.append(command)
        assert command[0] == 'ssh' and command[1:3] == ['-F', '/ssh/config with spaces']
        assert command[-2] == 'research@compute'
        python, *arguments = shlex.split(command[-1])
        return real_run([sys.executable, *arguments], **kwargs)

    monkeypatch.setattr('cira.agent.attachment_transfer.subprocess.run', loopback)
    first = transfer.transfer(saved['attachment_id'])
    assert first['executor_id'] == 'compute' and not first['reused']
    assert len(commands) == 2  # Probe followed by streaming bytes through stdin.
    assert Path(first['path']).read_bytes() == Path(saved['source_path']).read_bytes()
    assert transfer.transfer(saved['attachment_id'])['reused']
    assert len(commands) == 3  # Matching copies need only a probe.


@pytest.mark.parametrize('context', ['compute'], indirect=True)
def test_ssh_failure_is_reported_and_original_preserved(context, monkeypatch):
    settings, projects, project, sid, store, saved = context
    monkeypatch.setattr('cira.agent.attachment_transfer.subprocess.run',
                        lambda *a, **kw: subprocess.CompletedProcess(a[0], 255, b'', b'connection interrupted'))
    with pytest.raises(RuntimeError, match='connection interrupted'):
        AttachmentTransfer(Workspace(settings, sid)).transfer(saved['attachment_id'])
    assert Path(saved['source_path']).exists()
    assert not (Path(project['root_uri']) / 'data').exists()
