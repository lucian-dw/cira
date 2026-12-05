"""Workspace initialization, replacement, projection and cancellation contracts."""
import asyncio
import sqlite3
import threading

from cira.agent.messages import Message
from cira.agent.provider import wire_message
from cira.agent.session import SessionStore
from cira.database import database
from cira.state import Store


def test_schema_initializes_once_and_recovers_replaced_file(tmp_path, monkeypatch):
    from cira import schema
    initialize = schema.initialize
    calls = []
    def counted(db, path):
        calls.append(path)
        initialize(db, path)
    monkeypatch.setattr(schema, 'initialize', counted)
    store = SessionStore(tmp_path)
    store.ensure('one')
    SessionStore(tmp_path)
    Store(tmp_path)
    with database(store.path) as db:
        assert db.execute('SELECT COUNT(*) FROM agent_sessions').fetchone()[0] == 1
    assert len(calls) == 1
    statements = []
    connect = sqlite3.connect
    def traced(*args, **kwargs):
        db = connect(*args, **kwargs)
        db.set_trace_callback(statements.append)
        return db
    monkeypatch.setattr(sqlite3, 'connect', traced)
    from cira.action_policy import ActionPolicy
    from cira.agent.attachments import AttachmentStore
    from cira.config import Settings
    from cira.experiments.service import ExperimentService
    from cira.knowledge.cards import Knowledge
    from cira.knowledge.snapshots import RecallSnapshots
    from cira.knowledge.playbooks import Playbooks
    from cira.analysis import AnalysisQueue
    from cira.scientific_store import Records
    settings = Settings(workspace=tmp_path, data_root=tmp_path / 'data', knowledge_root=tmp_path / 'knowledge')
    service = ExperimentService(settings)
    ActionPolicy(service, 'one')
    AttachmentStore(tmp_path, 'one')
    Records(settings)
    Knowledge(service.store)
    RecallSnapshots(service)
    Playbooks(service)
    AnalysisQueue(service)
    assert not any(statement.upper().startswith(('CREATE ', 'ALTER ', 'PRAGMA TABLE_INFO')) for statement in statements)
    replacement = tmp_path / 'replacement.sqlite3'
    sqlite3.connect(replacement).close()
    replacement.replace(store.path)
    store.ensure('two')
    with store.connect() as db:
        assert [row[0] for row in db.execute('SELECT session_id FROM agent_sessions')] == ['two']
    assert len(calls) == 2


def test_legacy_session_migration_preserves_history_and_backup(tmp_path):
    path = tmp_path / 'research.sqlite3'
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE agent_sessions(session_id TEXT PRIMARY KEY,study_id TEXT NOT NULL,active_turn TEXT,stop_requested INTEGER NOT NULL DEFAULT 0,revision INTEGER NOT NULL DEFAULT 0,compacted_through INTEGER NOT NULL DEFAULT 0,summary TEXT NOT NULL DEFAULT '{}')")
        db.execute("INSERT INTO agent_sessions(session_id,study_id,summary) VALUES('old','study','{\"fact\":42}')")
    store = SessionStore(tmp_path)
    store.ensure('new')
    with store.connect() as db:
        assert db.execute("SELECT summary FROM agent_sessions WHERE session_id='old'").fetchone()[0] == '{"fact":42}'
    with sqlite3.connect(tmp_path / 'migrations' / 'before-rc3.sqlite3') as backup:
        assert backup.execute('SELECT COUNT(*) FROM agent_sessions').fetchone()[0] == 1


def test_ui_images_are_metadata_while_restored_model_images_are_complete(tmp_path):
    store = SessionStore(tmp_path)
    store.ensure('vision')
    image = {'type': 'image', 'reference': {'kind': 'attachment', 'id': 'original'},
             'name': 'figure.png', 'mime_type': 'image/png', 'data_url': 'data:image/png;base64,aW1hZ2U='}
    store.append('vision', None, 'input', Message('user', 'inspect', images=[image]))
    snapshot = store.snapshot('vision')
    public_image = snapshot['messages'][0]['message']['images'][0]
    assert public_image['reference'] == image['reference']
    assert public_image['mime_type'] == 'image/png' and 'data_url' not in public_image
    _, history = SessionStore(tmp_path).view('vision')
    restored = history[0]['message']
    assert restored.images == [image]
    assert wire_message(restored)['content'][1]['image_url']['url'] == image['data_url']


def test_stop_wakes_across_store_instances_without_fast_database_polling(tmp_path, monkeypatch):
    store = SessionStore(tmp_path)
    store.ensure('active')
    calls = []
    stopped = store.stopped
    def counted(sid):
        calls.append(sid)
        return stopped(sid)
    monkeypatch.setattr(store, 'stopped', counted)
    async def run():
        waiter = asyncio.create_task(store.wait_for_stop('active'))
        await asyncio.sleep(.15)
        assert len(calls) == 1
        thread = threading.Thread(target=lambda: SessionStore(tmp_path).request_stop('active'))
        thread.start()
        await asyncio.wait_for(waiter, .3)
        thread.join()
        assert len(calls) == 1
    asyncio.run(run())


def test_stop_detects_durable_request_without_local_signal(tmp_path):
    store = SessionStore(tmp_path)
    store.ensure('external')
    async def run():
        waiter = asyncio.create_task(store.wait_for_stop('external'))
        await asyncio.sleep(.01)
        with sqlite3.connect(store.path) as db:
            db.execute("UPDATE agent_sessions SET stop_requested=1 WHERE session_id='external'")
        await asyncio.wait_for(waiter, 1.5)
    asyncio.run(run())


def test_existing_schema_four_adds_memory_tables_without_resetting_state(tmp_path):
    from cira import schema
    path = tmp_path / 'research.sqlite3'
    with sqlite3.connect(path) as db:
        for script in (schema.RESEARCH_TABLES, schema.SESSION_TABLES,
                       schema.PROJECT_TABLES, schema.ACTION_TABLES, schema.SCIENTIFIC_TABLES):
            db.executescript(script)
        db.execute('INSERT INTO schema_migrations VALUES(4,1)')
        db.execute("INSERT INTO agent_sessions(session_id,summary) VALUES('existing','{\"retained\":true}')")
        assert not db.execute("SELECT 1 FROM sqlite_master WHERE name='experience_versions'").fetchone()
    store = Store(tmp_path)
    with store.connect() as db:
        assert db.execute("SELECT summary FROM agent_sessions WHERE session_id='existing'").fetchone()[0] == '{"retained":true}'
        assert db.execute("SELECT 1 FROM schema_migrations WHERE version=?", (schema.SCHEMA_VERSION,)).fetchone()
        assert db.execute('SELECT COUNT(*) FROM experience_versions').fetchone()[0] == 0
        assert db.execute('SELECT COUNT(*) FROM experience_events').fetchone()[0] == 0
        assert db.execute('SELECT COUNT(*) FROM recall_snapshots').fetchone()[0] == 0
