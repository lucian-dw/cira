"""Execution identities and bounded previews exercise their actual boundaries."""
import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace

import h5py
import numpy as np
import pytest
import struct

from cira.agent.workspace_io import operate
from cira.config import Settings
from cira.experiments.candidates import Candidates
from cira.libraries import Libraries
from cira.library_installer import export_source


def test_binding_freezes_dirty_checkout_and_keeps_older_source(tmp_path, monkeypatch):
    checkout = tmp_path/'checkout'
    (checkout/'src').mkdir(parents=True)
    solver = checkout/'src/solver.py'
    solver.write_text('VERSION=1\n')
    settings = Settings(workspace=tmp_path/'state', data_root=tmp_path/'data', knowledge_root=tmp_path/'knowledge')
    libraries = Libraries(settings)
    monkeypatch.setattr('cira.capability_catalog.generate', lambda binding: {
        'id': 'usct:' + binding['source_revision'] + ':v1',
        'provider_id': 'usct', 'source_revision': binding['source_revision'],
        'adapter_version': 'v1', 'algorithms': [],
    })
    first = libraries.freeze_binding({'library_id': 'usct', 'source_path': str(checkout)})
    stat = solver.stat()
    solver.write_text('VERSION=2\n')
    os.utime(solver, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    second = libraries.freeze_binding(first)
    assert first['source_revision'] != second['source_revision']
    assert (Path(first['source_path'])/'src/solver.py').read_text() == 'VERSION=1\n'
    assert (Path(second['source_path'])/'src/solver.py').read_text() == 'VERSION=2\n'


def test_preview_seeks_without_full_hash_but_actions_keep_content_identity(tmp_path, monkeypatch):
    path = tmp_path/'large.txt'
    with path.open('wb') as stream:
        stream.seek(20_000_000)
        stream.write('你好abc'.encode())
    def no_hash(*args, **kwargs):
        raise AssertionError('Preview must not hash the entire file')
    monkeypatch.setattr(hashlib, 'file_digest', no_hash)
    page = operate(tmp_path, 'read', {'path': path.name, 'offset': 20_000_000, 'limit': 2})
    assert page['text'] == '你好' and page['next_offset'] == 20_000_006
    assert operate(tmp_path, 'read', {'path': path.name, 'offset': page['next_offset'], 'limit': 3})['text'] == 'abc'
    assert 'sha256' not in page['version']
    monkeypatch.undo()
    path.write_text('first')
    before = operate(tmp_path, 'versions', {'paths': [path.name]})
    stat = path.stat()
    path.write_text('other')
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    assert operate(tmp_path, 'versions', {'paths': [path.name]}) != before
    assert operate(tmp_path, 'read', {'path': path.name})['text'] == 'other'


def test_scientific_previews_are_bounded_and_do_not_follow_external_data(tmp_path):
    array = np.arange(24).reshape(4, 6)
    np.save(tmp_path/'array.npy', array)
    preview = operate(tmp_path, 'read', {'path': 'array.npy', 'offset': 5, 'limit': 3})
    assert preview['datasets'][0]['shape'] == [4, 6] and preview['values'] == [5, 6, 7]
    with h5py.File(tmp_path/'array.h5', 'w') as handle:
        handle['field'] = array
        handle['external'] = h5py.ExternalLink('other.h5', '/secret')
    preview = operate(tmp_path, 'read', {'path': 'array.h5', 'dataset': 'field', 'offset': 5, 'limit': 3})
    assert preview['values'] == [5, 6, 7]
    with pytest.raises(ValueError, match='internal'):
        operate(tmp_path, 'read', {'path': 'array.h5', 'dataset': 'external'})
    def _write_mat5(path, name, arr):
        header = b'MATLAB 5.0 MAT-file'.ljust(116, b' ') + b'\x00' * 8 + struct.pack('<H', 0x0100) + b'IM'
        flags = struct.pack('<II', 6, 8) + struct.pack('<II', 6, 0)  # miUINT32, mxDOUBLE_CLASS
        dims_data = struct.pack(f'<{arr.ndim}i', *arr.shape)
        dims_pad = b'\x00' * ((8 - len(dims_data) % 8) % 8)
        dims = struct.pack('<II', 5, len(dims_data)) + dims_data + dims_pad
        name_bytes = name.encode('ascii')
        name_pad = b'\x00' * ((8 - len(name_bytes) % 8) % 8)
        name_elem = struct.pack('<II', 1, len(name_bytes)) + name_bytes + name_pad
        real_bytes = np.asfortranarray(arr, dtype='<f8').tobytes()
        real_pad = b'\x00' * ((8 - len(real_bytes) % 8) % 8)
        real_elem = struct.pack('<II', 9, len(real_bytes)) + real_bytes + real_pad
        body = flags + dims + name_elem + real_elem
        path.write_bytes(header + struct.pack('<II', 14, len(body)) + body)

    _write_mat5(tmp_path/'array.mat', 'field', array)
    preview = operate(tmp_path, 'read', {'path': 'array.mat'})
    assert preview['format'] == 'mat' and preview['datasets'][0]['shape'] == [4, 6]
    assert 'values' not in preview


def test_candidate_validates_frozen_bytes_and_rejects_later_source_changes(tmp_path, monkeypatch):
    work = tmp_path/'candidate/worktree'
    relative = 'src/usctbench/solvers/solver.py'
    (work/relative).parent.mkdir(parents=True)
    (work/relative).write_text('VERSION=1\n')
    (work/'src/support.py').write_text('BASE=True\n')
    base, _, manifest = export_source(work, tmp_path/'base', 'usct')
    (work/relative).write_text('VERSION=2\n')
    rows = {0: {'candidate_id': 'test', 'revision': 0, 'study_id': 'study', 'backend': 'usct',
                'worktree': str(work), 'base_root': str(base), 'base_manifest': manifest,
                'writable_paths': [relative], 'validation': None}}
    store = SimpleNamespace(spec=lambda _: SimpleNamespace(case_id='case', backend='usct', algorithm='other'))
    service = SimpleNamespace(store=store, settings=SimpleNamespace(execution='local-trusted', cases={}))
    candidates = Candidates(service)
    monkeypatch.setattr(candidates, 'read', lambda identifier, revision=None: rows[max(rows) if revision is None else revision])
    monkeypatch.setattr(candidates, '_save', lambda value: rows.setdefault(value['revision'], value))
    monkeypatch.setattr(candidates, '_writable', lambda _: None)
    def probe(argv, **kwargs):
        assert kwargs['cwd'] != work
        assert (kwargs['cwd']/relative).read_text() == 'VERSION=2\n'
        (work/relative).write_text('VERSION=3\n')
        return SimpleNamespace(stdout=json.dumps({'passed': True}))
    monkeypatch.setattr('cira.backends.command.run_command', probe)
    candidates.validate('test')
    with pytest.raises(ValueError, match='last edit'):
        candidates.freeze('test')
    (work/relative).write_text('VERSION=2\n')
    frozen = candidates.freeze('test')
    candidates.resolve('test:1')
    (Path(frozen['frozen_root'])/'src/support.py').write_text('BASE=False\n')
    with pytest.raises(ValueError, match='integrity'):
        candidates.resolve('test:1')


@pytest.mark.parametrize('installed_export', [False, True])
def test_legacy_candidate_workspace_preserves_edits_and_requires_revalidation(tmp_path, monkeypatch, installed_export):
    import shutil
    base = tmp_path/'base'
    relative = 'src/usctbench/solvers/solver.py'
    (base/relative).parent.mkdir(parents=True)
    (base/relative).write_text('VERSION=1\n')
    (base/'scripts').mkdir()
    (base/'scripts/helper.py').write_text('HELPER=True\n')
    (base/'pyproject.toml').write_text('[project]\nname="fixture"\n')
    if installed_export:
        base, _, _ = export_source(base, tmp_path/'installed', 'usct')
    work = tmp_path/'candidate/worktree'
    shutil.copytree(base/'src', work/'src')
    (work/relative).write_text('VERSION=2\n')
    candidate = {'candidate_id': 'legacy', 'revision': 0, 'study_id': 'study',
                 'backend': 'usct', 'base_root': str(base), 'worktree': str(work),
                 'writable_paths': [relative], 'validation': {'files': {'old': 'receipt'}}}
    candidates = Candidates(SimpleNamespace(store=SimpleNamespace()))
    monkeypatch.setattr(candidates, 'read', lambda *args: candidate)
    monkeypatch.setattr(candidates, '_save', lambda value: value)
    monkeypatch.setattr(candidates, '_writable', lambda _: None)
    with pytest.raises(ValueError, match='validation'):
        candidates.freeze('legacy')
    assert candidate['validation'] is None and candidate['base_manifest']['sha256']
    assert (work/relative).read_text() == 'VERSION=2\n'
    assert (work/'scripts/helper.py').read_text() == 'HELPER=True\n'
    assert [change['path'] for change in candidates.changes(candidate)] == [relative]
