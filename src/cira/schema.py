"""Workspace schema and additive migrations, applied once per database generation."""
import json
import sqlite3
import time

SCHEMA_VERSION = 7

RESEARCH_TABLES = """
CREATE TABLE IF NOT EXISTS studies (
  study_id TEXT PRIMARY KEY, spec TEXT NOT NULL, state TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS jobs (
  job_id TEXT PRIMARY KEY, run_id TEXT UNIQUE NOT NULL, study_id TEXT NOT NULL,
  spec TEXT NOT NULL, status TEXT NOT NULL, pid INTEGER, process_started REAL,
  created REAL NOT NULL, started REAL, result TEXT,
  FOREIGN KEY(study_id) REFERENCES studies(study_id)
);
CREATE TABLE IF NOT EXISTS experience (card_id TEXT PRIMARY KEY, card TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS desktop_actions (
  action_id TEXT PRIMARY KEY, study_id TEXT NOT NULL, kind TEXT NOT NULL,
  payload TEXT NOT NULL, status TEXT NOT NULL, created REAL NOT NULL,
  pid INTEGER, process_started REAL, response TEXT, error TEXT,
  FOREIGN KEY(study_id) REFERENCES studies(study_id)
);
CREATE TABLE IF NOT EXISTS watches (
  watch_id TEXT PRIMARY KEY, run_id TEXT UNIQUE NOT NULL, study_id TEXT NOT NULL,
  session_id TEXT NOT NULL, turn_id TEXT, status TEXT NOT NULL DEFAULT 'active',
  created REAL NOT NULL, last_checked_at REAL, next_check_at REAL NOT NULL,
  interval_seconds REAL NOT NULL, healthy_count INTEGER NOT NULL DEFAULT 0,
  last_progress_seq INTEGER, last_progress_at REAL, phase TEXT NOT NULL DEFAULT 'queued',
  progress TEXT NOT NULL DEFAULT '{}', eta TEXT NOT NULL DEFAULT '{}',
  cursor TEXT NOT NULL DEFAULT '{}', anomaly TEXT NOT NULL DEFAULT '{}',
  episode INTEGER NOT NULL DEFAULT 0, notification_policy TEXT NOT NULL DEFAULT 'important',
  reason TEXT NOT NULL DEFAULT 'new_job', final_handoff TEXT NOT NULL DEFAULT 'pending',
  receipt TEXT, check_count INTEGER NOT NULL DEFAULT 0,
  FOREIGN KEY(run_id) REFERENCES jobs(run_id)
);
CREATE TABLE IF NOT EXISTS watch_events (
  event_id TEXT PRIMARY KEY, watch_id TEXT NOT NULL, run_id TEXT NOT NULL,
  study_id TEXT NOT NULL, session_id TEXT NOT NULL, kind TEXT NOT NULL,
  severity TEXT NOT NULL, payload TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
  created REAL NOT NULL, handled_at REAL, turn_id TEXT,
  analysis_status TEXT NOT NULL DEFAULT 'not_required', analysis_reason TEXT,
  continuation_status TEXT NOT NULL DEFAULT 'not_required',
  FOREIGN KEY(watch_id) REFERENCES watches(watch_id)
);
CREATE TABLE IF NOT EXISTS experiment_budget (
  reservation_id TEXT PRIMARY KEY, study_id TEXT NOT NULL, run_id TEXT UNIQUE,
  ledger_version TEXT NOT NULL, reserved_runs INTEGER NOT NULL,
  reserved_seconds REAL NOT NULL, spent_runs INTEGER NOT NULL DEFAULT 0,
  spent_seconds REAL NOT NULL DEFAULT 0, released_seconds REAL NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'reserved',
  FOREIGN KEY(study_id) REFERENCES studies(study_id)
);
CREATE INDEX IF NOT EXISTS watch_due ON watches(status,next_check_at);
CREATE INDEX IF NOT EXISTS watch_event_pending ON watch_events(status,created);
CREATE TABLE IF NOT EXISTS research_analyses(
        analysis_id TEXT PRIMARY KEY, study_id TEXT NOT NULL, trigger TEXT NOT NULL,
        mode TEXT NOT NULL, status TEXT NOT NULL, created REAL NOT NULL, updated REAL NOT NULL,
        packet TEXT, decision TEXT, source TEXT, error TEXT, pid INTEGER, process_started REAL,
        turn_id TEXT, UNIQUE(study_id,trigger));
CREATE TABLE IF NOT EXISTS desktop_revisions(study_id TEXT PRIMARY KEY,revision INTEGER NOT NULL,body TEXT NOT NULL);
"""

SESSION_TABLES = """
CREATE TABLE IF NOT EXISTS agent_sessions(
  session_id TEXT PRIMARY KEY, study_id TEXT, active_turn TEXT,
  stop_requested INTEGER NOT NULL DEFAULT 0, revision INTEGER NOT NULL DEFAULT 0,
  compacted_through INTEGER NOT NULL DEFAULT 0, summary TEXT NOT NULL DEFAULT '{}');
CREATE TABLE IF NOT EXISTS agent_tool_loads(
  load_id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL, name TEXT NOT NULL,
  UNIQUE(session_id,name), FOREIGN KEY(session_id) REFERENCES agent_sessions(session_id) ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS agent_turns(
  turn_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, provider TEXT NOT NULL,
  model TEXT NOT NULL, started REAL NOT NULL, ended REAL, finish_reason TEXT,
  steps INTEGER NOT NULL DEFAULT 0, partial_text TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS agent_messages(
  seq INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL, turn_id TEXT,
  group_id TEXT NOT NULL, message TEXT NOT NULL, external_id TEXT UNIQUE,
  created REAL NOT NULL);
CREATE INDEX IF NOT EXISTS agent_messages_session ON agent_messages(session_id,seq);
CREATE TABLE IF NOT EXISTS agent_events(
  seq INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL,
  turn_id TEXT, group_id TEXT, event TEXT NOT NULL, created REAL NOT NULL);
CREATE INDEX IF NOT EXISTS agent_events_session ON agent_events(session_id,seq);
CREATE TABLE IF NOT EXISTS agent_intents(
  intent_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, turn_id TEXT NOT NULL,
  group_id TEXT NOT NULL, call_id TEXT NOT NULL, tool TEXT NOT NULL, arguments TEXT NOT NULL,
  status TEXT NOT NULL, result TEXT, created REAL NOT NULL, owner_pid INTEGER, owner_started REAL,
  UNIQUE(turn_id,call_id));
CREATE TABLE IF NOT EXISTS agent_requests(
  request_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, turn_id TEXT NOT NULL,
  reserved_tokens INTEGER NOT NULL, input_tokens INTEGER, output_tokens INTEGER,
  status TEXT NOT NULL, cost REAL);
CREATE TABLE IF NOT EXISTS agent_artifacts(
  artifact_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, study_id TEXT NOT NULL,
  run_id TEXT, media_type TEXT NOT NULL, path TEXT NOT NULL, bytes INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS agent_context_metrics(
  request_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, measurement TEXT NOT NULL, calibration TEXT);
CREATE INDEX IF NOT EXISTS context_calibration_scope ON agent_context_metrics(
  json_extract(measurement,'$.provider'),json_extract(measurement,'$.model'),
  json_extract(measurement,'$.role'),json_extract(measurement,'$.image_mode'));
CREATE TABLE IF NOT EXISTS context_observations(
  session_id TEXT NOT NULL, seq INTEGER NOT NULL, message TEXT NOT NULL,
  PRIMARY KEY(session_id,seq));
CREATE TABLE IF NOT EXISTS agent_continuations(
  session_id TEXT PRIMARY KEY, checkpoint TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS agent_request_details(
  request_id TEXT PRIMARY KEY, body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS archived_ref_index(session_id TEXT,seq INTEGER,task_id TEXT,PRIMARY KEY(session_id,seq));
CREATE TABLE IF NOT EXISTS context_epochs(
  epoch_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, created REAL NOT NULL, body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS schema_migrations(version INTEGER PRIMARY KEY, applied REAL NOT NULL);
INSERT OR IGNORE INTO schema_migrations VALUES(2,strftime('%s','now'));
"""

PROJECT_TABLES = """
CREATE TABLE IF NOT EXISTS projects(id TEXT PRIMARY KEY,body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sessions(id TEXT PRIMARY KEY,project_id TEXT NOT NULL,title TEXT NOT NULL,title_origin TEXT NOT NULL DEFAULT 'temporary',title_revision INTEGER NOT NULL DEFAULT 0,settings TEXT NOT NULL,settings_revision INTEGER NOT NULL DEFAULT 1,archived INTEGER NOT NULL DEFAULT 0,active_task_id TEXT,created REAL NOT NULL,updated REAL NOT NULL);
CREATE INDEX IF NOT EXISTS sessions_project ON sessions(project_id,updated);
CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY,session_id TEXT NOT NULL,goal TEXT NOT NULL,status TEXT NOT NULL,created REAL NOT NULL,updated REAL NOT NULL);
CREATE TABLE IF NOT EXISTS session_studies(study_id TEXT PRIMARY KEY,project_id TEXT NOT NULL,owner_session_id TEXT NOT NULL,task_id TEXT);
CREATE TABLE IF NOT EXISTS session_inbox(id TEXT PRIMARY KEY,session_id TEXT NOT NULL,task_id TEXT,kind TEXT NOT NULL,body TEXT NOT NULL,created REAL NOT NULL,consumed INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS task_changes(id TEXT PRIMARY KEY,task_id TEXT NOT NULL,session_id TEXT NOT NULL,path TEXT NOT NULL,before_text TEXT,after_text TEXT,body TEXT NOT NULL,created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS task_reports(task_id TEXT PRIMARY KEY,revision INTEGER NOT NULL,body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS task_turns(turn_id TEXT PRIMARY KEY,task_id TEXT NOT NULL,profile TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS turn_submissions(session_id TEXT NOT NULL,request_id TEXT NOT NULL,body TEXT NOT NULL,task_id TEXT,turn_id TEXT,status TEXT NOT NULL,error TEXT,created REAL NOT NULL,updated REAL NOT NULL,PRIMARY KEY(session_id,request_id));
CREATE TABLE IF NOT EXISTS session_titles(session_id TEXT PRIMARY KEY,expected_revision INTEGER NOT NULL,status TEXT NOT NULL);
"""

ACTION_TABLES = """
CREATE TABLE IF NOT EXISTS action_approvals(id TEXT PRIMARY KEY,session_id TEXT NOT NULL,intent_id TEXT UNIQUE NOT NULL,status TEXT NOT NULL,body TEXT NOT NULL,review TEXT,decision TEXT,scope TEXT,created REAL NOT NULL,updated REAL NOT NULL);
CREATE TABLE IF NOT EXISTS action_grants(id TEXT PRIMARY KEY,project_id TEXT NOT NULL,session_id TEXT,body TEXT NOT NULL,expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS approval_history(sequence INTEGER PRIMARY KEY AUTOINCREMENT,approval_id TEXT NOT NULL,status TEXT NOT NULL,body TEXT NOT NULL,review TEXT,decision TEXT,created REAL NOT NULL);
"""

SCIENTIFIC_TABLES = """
CREATE TABLE IF NOT EXISTS scientific_records(
    kind TEXT, id TEXT, revision INTEGER NOT NULL, body TEXT NOT NULL,
    PRIMARY KEY(kind,id));
CREATE INDEX IF NOT EXISTS scientific_records_session
    ON scientific_records(kind,json_extract(body,'$.session_id'));
CREATE TABLE IF NOT EXISTS workflow_events(
    sequence INTEGER PRIMARY KEY AUTOINCREMENT, workflow_id TEXT NOT NULL,
    body TEXT NOT NULL);
"""


KNOWLEDGE_TABLES = """
CREATE TABLE IF NOT EXISTS experience_versions (
  card_id TEXT NOT NULL, version INTEGER NOT NULL, card TEXT NOT NULL,
  created REAL NOT NULL, reason TEXT NOT NULL,
  PRIMARY KEY(card_id, version));
CREATE TABLE IF NOT EXISTS experience_events (
  source_event TEXT PRIMARY KEY, card_id TEXT NOT NULL, version INTEGER NOT NULL,
  FOREIGN KEY(card_id, version) REFERENCES experience_versions(card_id, version));
CREATE TABLE IF NOT EXISTS recall_snapshots(snapshot_id TEXT PRIMARY KEY,study_id TEXT NOT NULL,scope TEXT NOT NULL,result TEXT NOT NULL,created REAL NOT NULL,expires REAL NOT NULL);
CREATE INDEX IF NOT EXISTS recall_snapshot_scope ON recall_snapshots(study_id,scope,expires);
CREATE TABLE IF NOT EXISTS playbook_executions(execution_id TEXT PRIMARY KEY,study_id TEXT,playbook_id TEXT,version INTEGER,next_step INTEGER,status TEXT,results TEXT,variables TEXT);

"""

def _backup(db, path):
    if path.exists():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as target:
        db.backup(target)
    path.chmod(0o600)


def initialize(db, path):
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if 'schema_migrations' in tables and db.execute(
        'SELECT 1 FROM schema_migrations WHERE version=?', (SCHEMA_VERSION,)
    ).fetchone():
        return
    workspace = path.parent
    if tables and 'turn_submissions' not in tables:
        _backup(db, workspace / 'backups' / 'before-turn-submissions-v6.sqlite3')
    nullable_study = 'agent_sessions' in tables and any(
        row[1] == 'study_id' and row[3] for row in db.execute('PRAGMA table_info(agent_sessions)')
    )
    if nullable_study:
        _backup(db, workspace / 'migrations' / 'before-rc3.sqlite3')
    scientific_ready = 'scientific_records' in tables and db.execute(
        "SELECT 1 FROM scientific_records WHERE kind='schema' AND id='workflow-v1'"
    ).fetchone()
    if not scientific_ready and any(
        table in tables and db.execute(f'SELECT 1 FROM {table} LIMIT 1').fetchone()
        for table in ('studies', 'sessions')
    ):
        _backup(db, workspace / 'backups' / 'before-scientific-workflows.sqlite3')
    db.execute('BEGIN IMMEDIATE')
    for script in (RESEARCH_TABLES, SESSION_TABLES, PROJECT_TABLES, ACTION_TABLES, SCIENTIFIC_TABLES, KNOWLEDGE_TABLES):
        for statement in script.split(';'):
            if statement.strip():
                db.execute(statement)
    db.execute('''CREATE TABLE IF NOT EXISTS agent_attachments(
        attachment_id TEXT PRIMARY KEY, study_id TEXT NOT NULL, name TEXT NOT NULL,
        path TEXT NOT NULL, bytes INTEGER NOT NULL, characters INTEGER NOT NULL,
        preview TEXT NOT NULL)''')
    columns = {row[1] for row in db.execute('PRAGMA table_info(agent_attachments)')}
    for name, declaration in {
        'kind': "TEXT NOT NULL DEFAULT 'text'",
        'mime_type': "TEXT NOT NULL DEFAULT 'text/plain'",
        'extraction_status': "TEXT NOT NULL DEFAULT 'ready'",
        'extracted_path': "TEXT NOT NULL DEFAULT ''",
        'warning': "TEXT NOT NULL DEFAULT ''",
        'extraction_truncated': 'INTEGER NOT NULL DEFAULT 0',
    }.items():
        if name not in columns:
            db.execute(f'ALTER TABLE agent_attachments ADD COLUMN {name} {declaration}')

    columns = {r[1] for r in db.execute("PRAGMA table_info(agent_intents)")}
    for name, kind in [
        ("owner_pid", "INTEGER"),
        ("owner_started", "REAL"),
        ("call_index", "INTEGER"),
    ]:
        if name not in columns:
            db.execute(f"ALTER TABLE agent_intents ADD COLUMN {name} {kind}")
    request_columns = {
        r[1] for r in db.execute("PRAGMA table_info(agent_requests)")
    }
    turn_columns = {r[1] for r in db.execute("PRAGMA table_info(agent_turns)")}
    for name, kind in [
        ("active_seconds", "REAL NOT NULL DEFAULT 0"),
        ("wait_seconds", "REAL NOT NULL DEFAULT 0"),
        ("wait_started", "REAL"),
    ]:
        if name not in turn_columns:
            db.execute(f"ALTER TABLE agent_turns ADD COLUMN {name} {kind}")
    if "source" not in request_columns:
        db.execute(
            "ALTER TABLE agent_requests ADD COLUMN source TEXT NOT NULL DEFAULT 'api'"
        )
        db.execute(
            "UPDATE agent_requests SET source=CASE (SELECT provider FROM agent_turns WHERE agent_turns.turn_id=agent_requests.turn_id) WHEN 'simulated' THEN 'simulated' WHEN 'external' THEN 'external' ELSE 'api' END"
        )
    if "study_id" not in request_columns:
        db.execute("ALTER TABLE agent_requests ADD COLUMN study_id TEXT")
        db.execute(
            "UPDATE agent_requests SET study_id=(SELECT study_id FROM agent_sessions s WHERE s.session_id=agent_requests.session_id)"
        )

    columns = {r[1] for r in db.execute("PRAGMA table_info(sessions)")}
    for name in ("pinned", "deleted"):
        if name not in columns:
            db.execute(
                f"ALTER TABLE sessions ADD COLUMN {name} INTEGER NOT NULL DEFAULT 0"
            )

    if nullable_study:
        db.execute("CREATE TABLE agent_sessions_rc3(session_id TEXT PRIMARY KEY,study_id TEXT,active_turn TEXT,stop_requested INTEGER NOT NULL DEFAULT 0,revision INTEGER NOT NULL DEFAULT 0,compacted_through INTEGER NOT NULL DEFAULT 0,summary TEXT NOT NULL DEFAULT '{}')")
        db.execute('INSERT INTO agent_sessions_rc3 SELECT * FROM agent_sessions')
        db.execute('DROP TABLE agent_sessions')
        db.execute('ALTER TABLE agent_sessions_rc3 RENAME TO agent_sessions')
    from .models import ExperienceCard, RunSpec, TERMINAL
    from .state import Store
    columns = {row[1] for row in db.execute("PRAGMA table_info(jobs)")}
    if "process_host" not in columns:
        db.execute("ALTER TABLE jobs ADD COLUMN process_host TEXT")
    # Additive migration: never rewrite historical specs, results or charging rules.
    for row in db.execute("SELECT * FROM jobs WHERE run_id NOT IN (SELECT run_id FROM experiment_budget WHERE run_id IS NOT NULL)").fetchall():
        run = RunSpec.model_validate_json(row["spec"])
        Store.reserve_run(db, run, "reserved-v1")
    for row in db.execute("SELECT * FROM jobs WHERE run_id NOT IN (SELECT run_id FROM watches)").fetchall():
        Store.create_watch(db, RunSpec.model_validate_json(row["spec"]), now=row["created"])
        if row["status"] in TERMINAL:
            db.execute("UPDATE watches SET status='historical',final_handoff='historical',reason='historical_receipt_preserved' WHERE run_id=?", (row["run_id"],))

    # Add history alongside legacy current rows without rewriting those rows.
    for row in db.execute("SELECT e.card FROM experience e WHERE NOT EXISTS (SELECT 1 FROM experience_versions v WHERE v.card_id=e.card_id)").fetchall():
        card = ExperienceCard.model_validate_json(row[0])
        db.execute("INSERT OR IGNORE INTO experience_versions VALUES(?,?,?,?,?)",
                   (card.card_id, card.version, card.model_dump_json(), time.time(),
                    card.revision_reason or "Imported legacy card; original evidence preserved"))
        if card.source_event:
            db.execute("INSERT OR IGNORE INTO experience_events VALUES(?,?,?)",
                       (card.source_event, card.card_id, card.version))


    from .migrations import migrate
    migrate(db)
    db.execute('INSERT OR IGNORE INTO scientific_records VALUES(?,?,?,?)',
               ('schema', 'workflow-v1', 1, json.dumps({'id': 'workflow-v1', 'revision': 1})))
    # Preserve fixed-plan ownership when resuming historical studies.
    for workflow in db.execute("SELECT id,body FROM scientific_records WHERE kind='workflow' ORDER BY rowid").fetchall():
        for study_id in json.loads(workflow['body']).get('study_ids', []):
            db.execute(
                "UPDATE studies SET state=json_set(state,'$.workflow_id',?) "
                "WHERE study_id=? AND json_extract(state,'$.workflow_id') IS NULL",
                (workflow['id'], study_id),
            )
    db.execute("INSERT INTO schema_migrations VALUES(?,strftime('%s','now'))", (SCHEMA_VERSION,))
