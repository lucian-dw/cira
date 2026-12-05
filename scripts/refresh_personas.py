#!/usr/bin/env python3
"""Explicit offline upgrade of frozen persona snapshots; preserves history and permissions.

Default is a dry run. Stop the application, then add --apply --service-stopped.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from cira.personas import snapshot, REVISION


def refresh(db_path: Path, *, apply=False, session_ids=(), service_stopped=False):
    db_path=db_path.expanduser().resolve()
    if not db_path.is_file(): raise ValueError('SQLite file must exist')
    if apply and not service_stopped: raise ValueError('Stop the service and pass --service-stopped')
    db=sqlite3.connect(f'file:{db_path.as_posix()}?mode=rw',uri=True,timeout=5)
    db.row_factory=sqlite3.Row
    try:
        tables={row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if 'sessions' not in tables: raise ValueError('sessions table is required')
        if 'agent_sessions' in tables:
            active=db.execute('SELECT session_id FROM agent_sessions WHERE active_turn IS NOT NULL').fetchall()
            if active: raise ValueError('Active turns detected; complete or stop them before migration')
        if 'agent_intents' in tables and db.execute("SELECT 1 FROM agent_intents WHERE status IN ('waiting_approval','inflight_after_cancel','running') LIMIT 1").fetchone():
            raise ValueError('Resolve pending execution or approval before migration')
        rows=db.execute('SELECT id,settings,settings_revision FROM sessions').fetchall()
        changes=[]
        for row in rows:
            if session_ids and row['id'] not in session_ids:continue
            old=json.loads(row['settings']);persona=old.get('persona_id','researcher')
            new={**old,**snapshot(persona)}
            if old==new:continue
            changes.append((row,old,new))
        receipt={'mode':'apply' if apply else 'dry_run','target_revision':REVISION,'sessions':[{'id':r['id'],'old_revision':old.get('persona_revision'),
            'old_prompt_sha256':hashlib.sha256(old.get('persona_prompt','').encode()).hexdigest(),
            'new_prompt_sha256':hashlib.sha256(new['persona_prompt'].encode()).hexdigest()} for r,old,new in changes]}
        if apply and changes:
            stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
            backup=db_path.with_name(db_path.name+f'.persona-backup-{stamp}')
            with sqlite3.connect(backup) as target: db.backup(target)
            os.chmod(backup,0o600)
            db.execute('BEGIN IMMEDIATE')
            try:
                for row,old,new in changes:
                    updated=db.execute('UPDATE sessions SET settings=?,settings_revision=settings_revision+1 WHERE id=? AND settings_revision=?',
                        (json.dumps(new,ensure_ascii=False),row['id'],row['settings_revision'])).rowcount
                    if updated != 1:raise ValueError('Session changed during migration')
                db.commit()
            except Exception:db.rollback();raise
            receipt['backup']=str(backup)
        return receipt
    finally:db.close()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db',required=True,type=Path)
    parser.add_argument('--session',action='append',default=[])
    parser.add_argument('--apply',action='store_true')
    parser.add_argument('--service-stopped',action='store_true')
    args=parser.parse_args()
    print(json.dumps(refresh(args.db,apply=args.apply,session_ids=args.session,service_stopped=args.service_stopped),ensure_ascii=False,indent=2))

if __name__=='__main__':
    try:main()
    except (ValueError,sqlite3.Error,OSError) as exc:raise SystemExit(str(exc))
