"""Historical workspace migration preserves records and backups."""
import json
import sqlite3
from cira.state import Store
from cira.models import StudySpec, RunSpec
from cira.migrations import backup
from cira.research_contracts import ResearchDecision


def test_additive_migration_and_backup(tmp_path):
    store = Store(tmp_path / 'source')
    spec = StudySpec.model_validate(json.loads(open('examples/fake-study.json').read()))
    store.create_study(spec)
    with store.connect() as db:
        before = tuple(db.execute('SELECT spec,state FROM studies').fetchone())
        ledger = list(map(tuple, db.execute('SELECT * FROM experiment_budget')))
    snapshot = backup(store, tmp_path / 'before.sqlite3')
    Store(store.workspace)
    with store.connect() as db, sqlite3.connect(snapshot) as old:
        assert tuple(db.execute('SELECT spec,state FROM studies').fetchone()) == before
        assert list(map(tuple, db.execute('SELECT * FROM experiment_budget'))) == ledger
        assert old.execute('SELECT spec,state FROM studies').fetchone() == before
        from cira.schema import SCHEMA_VERSION
        assert db.execute("SELECT 1 FROM schema_migrations WHERE version=?", (SCHEMA_VERSION,)).fetchone()
    assert store.spec(spec.study_id).contract_revision is None
    decision = ResearchDecision(action='stop', rationale='No new evidence', evidence=[{'kind':'source','id':'protocol'}])
    assert decision.design is None  # Historical external decisions remain readable.


def test_saved_context_preference_survives_product_setting_rename(tmp_path):
    from cira.config import Settings

    old = Settings(workspace=tmp_path, data_root=tmp_path, knowledge_root=tmp_path,
                   rc2_context=False, rc2_workbench=False)
    assert old.context_memory_enabled is False
    assert 'rc2_context' not in old.model_dump()
    assert 'rc2_workbench' not in old.model_dump()
