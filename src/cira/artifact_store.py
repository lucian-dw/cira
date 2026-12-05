"""File first, reference second: bounded streaming writes with atomic publication."""
import json
import os
from pathlib import Path
import time
import uuid


def atomic_write(path, chunks):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name('.' + path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        with temporary.open('xb') as stream:
            for chunk in chunks:
                stream.write(chunk.encode('utf-8') if isinstance(chunk, str) else chunk)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        if os.name == 'posix':
            directory = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
    finally:
        temporary.unlink(missing_ok=True)
    return path


class ArtifactStore:
    def __init__(self, store):
        self.store = store
        self.root = store.workspace / 'artifacts'

    def write(self, study_id, chunks, *, run_id=None, media_type='text/plain', data_class='synthetic_public'):
        artifact_id = 'artifact-' + uuid.uuid4().hex
        path = atomic_write(self.root / artifact_id, chunks)
        with self.store.connect() as db:
            db.execute('INSERT INTO artifact_records VALUES(?,?,?,?,?,?,?,?)',
                       (artifact_id, study_id, run_id, str(path), media_type, path.stat().st_size, data_class, time.time()))
        return artifact_id

    def read(self, artifact_id, study_id, *, offset=0, limit=8192, allowed_classes=('synthetic_public', 'approved_external', 'local_sensitive')):
        with self.store.connect() as db:
            row = db.execute('SELECT * FROM artifact_records WHERE artifact_id=? AND study_id=?', (artifact_id, study_id)).fetchone()
        if row is None:
            raise KeyError(artifact_id)
        if row['data_class'] not in allowed_classes:
            raise PermissionError('Artifact visibility does not allow this audience')
        if offset < 0 or not 1 <= limit <= 65536:
            raise ValueError('Read requires nonnegative byte offset and limit <= 65536')
        path = Path(row['path']).resolve()
        if not path.is_relative_to(self.root.resolve()):
            raise ValueError('Artifact path escapes its store')
        with path.open('rb') as stream:
            stream.seek(offset)
            content = stream.read(limit)
        return {**dict(row), 'content': content.decode('utf-8', errors='replace'), 'offset': offset,
                'offset_unit': 'bytes', 'next_offset': offset + len(content), 'has_more': offset + len(content) < row['bytes']}

    def collect_orphans(self, *, grace_seconds=86400):
        with self.store.connect() as db:
            registered = {Path(row[0]) for row in db.execute('SELECT path FROM artifact_records')}
        removed = []
        for path in self.root.glob('*'):
            if path.is_file() and path not in registered and path.stat().st_mtime < time.time() - grace_seconds:
                path.unlink()
                removed.append(str(path))
        return removed
