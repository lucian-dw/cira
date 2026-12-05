"""Offline migration safety tests; run alongside the presentation contracts."""
import importlib.util
import json
from pathlib import Path
import sqlite3
import pytest

path=Path(__file__).parents[1]/'scripts/refresh_personas.py'
spec=importlib.util.spec_from_file_location('refresh_personas_tool',path)
tool=importlib.util.module_from_spec(spec);spec.loader.exec_module(tool)


def database(tmp_path):
    p=tmp_path/'research.sqlite3'
    with sqlite3.connect(p) as db:
        db.executescript('CREATE TABLE sessions(id TEXT PRIMARY KEY,settings TEXT,settings_revision INTEGER);CREATE TABLE agent_sessions(session_id TEXT,active_turn TEXT);CREATE TABLE agent_intents(status TEXT);')
        db.execute('INSERT INTO sessions VALUES(?,?,?)',('s',json.dumps({'persona_id':'researcher','persona_revision':'persona-v1','persona_prompt':'Old','permission_mode':'ask_me','working_window_tokens':131072}),4))
    return p


def test_dry_run_preserves_database(tmp_path):
    p=database(tmp_path);before=p.read_bytes()
    result=tool.refresh(p)
    assert result['mode']=='dry_run' and len(result['sessions'])==1
    assert p.read_bytes()==before


def test_explicit_migration_has_backup_and_preserves_permissions(tmp_path):
    p=database(tmp_path);result=tool.refresh(p,apply=True,service_stopped=True)
    assert Path(result['backup']).exists()
    with sqlite3.connect(p) as db:
        raw,version=db.execute('SELECT settings,settings_revision FROM sessions').fetchone()
    value=json.loads(raw)
    assert value['persona_revision']==tool.REVISION and value['permission_mode']=='ask_me'
    assert value['working_window_tokens']==131072 and version==5
    assert tool.refresh(p)['sessions']==[]


def test_apply_requires_stopped_service_flag(tmp_path):
    with pytest.raises(ValueError,match='Stop the service'):tool.refresh(database(tmp_path),apply=True)


def test_busy_turn_blocks_migration(tmp_path):
    p=database(tmp_path)
    with sqlite3.connect(p) as db:db.execute('INSERT INTO agent_sessions VALUES(?,?)',('s','running'))
    with pytest.raises(ValueError,match='Active turns'):tool.refresh(p)


def test_pending_approval_blocks_migration(tmp_path):
    p=database(tmp_path)
    with sqlite3.connect(p) as db:db.execute('INSERT INTO agent_intents VALUES(?)',('waiting_approval',))
    with pytest.raises(ValueError,match='Resolve pending'):tool.refresh(p)


def test_selected_session_only(tmp_path):
    p=database(tmp_path)
    assert tool.refresh(p,session_ids=['other'])['sessions']==[]
