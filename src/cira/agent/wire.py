"""Explain final wire changes by direct comparison, without content hashes."""
import json
import os
import uuid
import sqlite3
import logging
from pathlib import Path
from .session import encode


def record_wire(sessions, session_id, request_id, payload, scope, *, role='main'):
    try:
        return _record_wire(sessions, session_id, request_id, payload, scope, role=role)
    except (OSError, ValueError, sqlite3.Error) as error:
        # Diagnostics are not authority: disk/corrupt-debug faults must not
        # suppress an otherwise valid provider request or expose its contents.
        logging.getLogger(__name__).warning("Wire diagnostics unavailable (%s)", type(error).__name__)
        return {"status":"unavailable", "error_type":type(error).__name__}


def _record_wire(sessions, session_id, request_id, payload, scope, *, role='main'):
    folder=sessions.workspace/'provider-state'; folder.mkdir(exist_ok=True)
    path=folder/(session_id+'_'+role+'.json')
    previous=json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    old=previous.get('payload',{}) if previous.get('scope')==scope else {}
    segments=[]; first=None
    for key, value in payload.items():
        common=0
        if isinstance(value,list) and isinstance(old.get(key),list):
            for left,right in zip(value,old[key]):
                if left!=right:break
                common+=1
        changed=value!=old.get(key)
        if changed and first is None:first=key
        segments.append({'name':key,'bytes':len(encode(value).encode()),'unchanged':not changed,'common_items':common})
    receipt={'segments':segments,'first_changed_segment':first,'endpoint_profile':scope,'comparison':'exact values; no digest'}
    with sessions.connect() as db:
        row=db.execute('SELECT body FROM agent_request_details WHERE request_id=?',(request_id,)).fetchone()
        body=json.loads(row[0]); body['wire']=receipt
        db.execute('UPDATE agent_request_details SET body=? WHERE request_id=?',(encode(body),request_id))
    temporary=path.with_name('.'+uuid.uuid4().hex+'.tmp')
    with os.fdopen(os.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600),'w',encoding='utf-8') as stream:
        stream.write(encode({'scope':scope,'payload':payload}))
    os.replace(temporary, path)
