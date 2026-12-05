"""Durable domain events and their memory projections share the source transaction."""
import json
import time


def commit_event(db, event_id, kind, payload, *, study_id=None, run_id=None,
                 session_id=None, turn_id=None, correlation_id=None, causation_id=None,
                 project_memory=False, revision=1, bank_id='local'):
    body = json.dumps(payload, ensure_ascii=False, allow_nan=False)
    now = time.time()
    inserted = db.execute('INSERT OR IGNORE INTO lifecycle_events(event_id,study_id,session_id,turn_id,run_id,correlation_id,causation_id,kind,occurred_at,payload) VALUES(?,?,?,?,?,?,?,?,?,?)',
        (event_id, study_id, session_id, turn_id, run_id, correlation_id or run_id or study_id, causation_id, kind, now, body)).rowcount
    if project_memory:
        document_id = f'{event_id}:v{revision}:p1:{bank_id}'
        db.execute('INSERT OR IGNORE INTO outbox(document_id,source_event_id,source_revision,projection_version,bank_id,payload,status,available_at,updated) VALUES(?,?,?,?,?,?,?,?,?)',
            (document_id, event_id, revision, 1, bank_id,
             json.dumps({'kind': kind, 'study_id': study_id, 'run_id': run_id, **payload}, ensure_ascii=False), 'pending', now, now))
    return bool(inserted)


def read_events(store, study_id, *, after=0, limit=200):
    with store.connect() as db:
        rows = db.execute('SELECT * FROM lifecycle_events WHERE study_id=? AND sequence>? ORDER BY sequence LIMIT ?',
                          (study_id, after, min(limit, 1000))).fetchall()
    return [{**dict(row), 'payload': json.loads(row['payload'])} for row in rows]
