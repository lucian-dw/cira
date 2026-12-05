"""Connection lifecycle and serialized workspace initialization."""
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path

from .filelock import lock_file, unlock_file

_initialized = {}
_schema_lock = threading.RLock()


def _identity(path):
    try:
        info = path.stat()
        return (info.st_dev, info.st_ino) if info.st_size else None
    except FileNotFoundError:
        return None


@contextmanager
def _connection(path):
    db = sqlite3.connect(path, timeout=15)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA busy_timeout=15000')
    db.execute('PRAGMA synchronous=NORMAL')
    db.execute('PRAGMA foreign_keys=ON')
    try:
        with db:
            yield db
    finally:
        db.close()


def initialize(path):
    path = Path(path).resolve()
    with _schema_lock:
        identity = _identity(path)
        if identity is not None and _initialized.get(path) == identity:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        with (path.parent / 'schema.lock').open('a') as handle:
            lock_file(handle)
            try:
                with _connection(path) as db:
                    db.execute('PRAGMA journal_mode=WAL')
                    from .schema import initialize as initialize_schema
                    initialize_schema(db, path)
                _initialized[path] = _identity(path)
            finally:
                unlock_file(handle)


@contextmanager
def database(path):
    initialize(path)
    with _connection(path) as db:
        yield db
