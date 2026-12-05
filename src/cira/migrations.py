"""Additive migrations. Existing spec/result JSON and budget rows stay untouched."""
import sqlite3
import time

SCHEMA_VERSION = 3
TABLES = (
    'CREATE TABLE IF NOT EXISTS schema_migrations(version INTEGER PRIMARY KEY, applied REAL NOT NULL)',
    'CREATE TABLE IF NOT EXISTS research_contracts(contract_id TEXT, revision INTEGER, study_id TEXT NOT NULL, body TEXT NOT NULL, created REAL NOT NULL, PRIMARY KEY(contract_id,revision))',
    'CREATE TABLE IF NOT EXISTS manifests(manifest_id TEXT PRIMARY KEY, run_id TEXT UNIQUE NOT NULL, body TEXT NOT NULL, created REAL NOT NULL)',
    'CREATE TABLE IF NOT EXISTS lifecycle_events(sequence INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT UNIQUE NOT NULL, study_id TEXT, session_id TEXT, turn_id TEXT, run_id TEXT, correlation_id TEXT, causation_id TEXT, kind TEXT NOT NULL, occurred_at REAL NOT NULL, payload TEXT NOT NULL, schema_version INTEGER NOT NULL DEFAULT 1)',
    'CREATE TABLE IF NOT EXISTS artifact_records(artifact_id TEXT PRIMARY KEY, study_id TEXT NOT NULL, run_id TEXT, path TEXT NOT NULL, media_type TEXT, bytes INTEGER NOT NULL, data_class TEXT NOT NULL, created REAL NOT NULL)',
    'CREATE TABLE IF NOT EXISTS outbox(document_id TEXT PRIMARY KEY, source_event_id TEXT NOT NULL, source_revision INTEGER NOT NULL, projection_version INTEGER NOT NULL, bank_id TEXT NOT NULL, payload TEXT NOT NULL, status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, available_at REAL NOT NULL, lease_until REAL, receipt TEXT, error TEXT, updated REAL NOT NULL)',
    'CREATE TABLE IF NOT EXISTS resource_leases(run_id TEXT PRIMARY KEY, resources TEXT NOT NULL, devices TEXT NOT NULL, status TEXT NOT NULL, heartbeat REAL NOT NULL, receipt TEXT)',
    'CREATE TABLE IF NOT EXISTS study_approvals(study_id TEXT, revision INTEGER, body TEXT NOT NULL, created REAL NOT NULL, PRIMARY KEY(study_id,revision))',
    'CREATE TABLE IF NOT EXISTS candidate_revisions(candidate_id TEXT, revision INTEGER, study_id TEXT NOT NULL, status TEXT NOT NULL, body TEXT NOT NULL, PRIMARY KEY(candidate_id,revision))',
    'CREATE TABLE IF NOT EXISTS playbooks(playbook_id TEXT, version INTEGER, body TEXT NOT NULL, PRIMARY KEY(playbook_id,version))',
    'CREATE TABLE IF NOT EXISTS benchmark_suites(suite_id TEXT PRIMARY KEY, body TEXT NOT NULL, created REAL NOT NULL)',
    'CREATE TABLE IF NOT EXISTS evaluation_revisions(record_id TEXT PRIMARY KEY, run_id TEXT NOT NULL, revision INTEGER NOT NULL, body TEXT NOT NULL, UNIQUE(run_id,revision))',
    'CREATE INDEX IF NOT EXISTS outbox_due ON outbox(status,available_at)',
    'CREATE INDEX IF NOT EXISTS lifecycle_study ON lifecycle_events(study_id,sequence)',
)


def migrate(db):
    for statement in TABLES:
        db.execute(statement)
    db.execute('CREATE TABLE IF NOT EXISTS memory_state(id INTEGER PRIMARY KEY,revision INTEGER NOT NULL)')
    db.execute('INSERT OR IGNORE INTO memory_state VALUES(1,0)')
    # One workspace memory generation covers shared cards and cross-study evidence.
    for table, columns in {
        'experience': ('card',), 'studies': ('spec','state'),
        'jobs': ('status','result'), 'playbooks': ('body',),
        'research_contracts': ('body',), 'evaluation_revisions': ('body',),
    }.items():
        for operation in ('INSERT','DELETE','UPDATE'):
            changed = (' WHEN ' + ' OR '.join(f'old.{c} IS NOT new.{c}' for c in columns)) if operation == 'UPDATE' else ''
            db.execute(f'''CREATE TRIGGER IF NOT EXISTS memory_{table}_{operation.lower()}
                AFTER {operation} ON {table}{changed}
                BEGIN UPDATE memory_state SET revision=revision+1 WHERE id=1; END''')
    db.execute('INSERT OR IGNORE INTO schema_migrations VALUES(?,?)', (SCHEMA_VERSION, time.time()))


def backup(store, destination):
    """SQLite online backup includes committed WAL content without copying live files."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        raise FileExistsError(destination)
    with sqlite3.connect(store.path) as source, sqlite3.connect(destination) as target:
        source.backup(target)
    return destination
