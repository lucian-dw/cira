"""Persisted UI revision cursors; publish only invalidated component names."""
import asyncio
import json
from starlette.concurrency import run_in_threadpool
from starlette.responses import StreamingResponse
from .agent.session import SessionStore


def revision(store,study_id):
    with store.connect() as db:
        sid='research-'+study_id
        components={
            'study':[tuple(r) for r in db.execute('SELECT spec,state FROM studies WHERE study_id=?',(study_id,))],
            'jobs':[tuple(r) for r in db.execute('SELECT run_id,status,LENGTH(result) FROM jobs WHERE study_id=? ORDER BY run_id',(study_id,))],
            'session':[tuple(r) for r in db.execute('SELECT MAX(seq) FROM agent_events WHERE session_id=?',(sid,))],
            'actions':[tuple(r) for r in db.execute('SELECT action_id,status FROM desktop_actions WHERE study_id=? ORDER BY created',(study_id,))],
            'memory':[tuple(r) for r in db.execute('SELECT MAX(created) FROM experience_versions')],
        }
        components['session'] += [tuple(r) for r in db.execute('SELECT s.active_turn,t.finish_reason,t.ended FROM agent_sessions s LEFT JOIN agent_turns t ON t.turn_id=(SELECT turn_id FROM agent_turns WHERE session_id=s.session_id ORDER BY started DESC LIMIT 1) WHERE s.session_id=?',(sid,))]
        serialized={k:json.dumps(v) for k,v in components.items()}
        previous=db.execute('SELECT revision,body FROM desktop_revisions WHERE study_id=?',(study_id,)).fetchone()
        old=json.loads(previous['body']) if previous else {}
        changed=[key for key,value in serialized.items() if old.get(key)!=value]
        value=(previous['revision'] if previous else 0)+bool(changed)
        if changed:db.execute('INSERT INTO desktop_revisions VALUES(?,?,?) ON CONFLICT(study_id) DO UPDATE SET revision=excluded.revision,body=excluded.body',(study_id,value,json.dumps(serialized)))
    return {'cursor':value,'components':changed}


async def updates(request,service):
    study_id=request.path_params['study_id'];service.store.spec(study_id);SessionStore(service.store.workspace)
    async def changes():
        cursor=int(request.headers.get('last-event-id') or request.query_params.get('after',0));first=True;idle=0
        while not await request.is_disconnected():
            current=await run_in_threadpool(revision,service.store,study_id)
            if current['cursor']!=cursor or first:
                if first:current['components']=['study','jobs','session','actions','memory']
                if cursor>current['cursor']:current['reset']=True
                yield 'id: '+str(current['cursor'])+'\ndata: '+json.dumps(current)+'\n\n'
                cursor=current['cursor'];first=False;idle=0
            else:
                idle+=1
                if idle>=60:yield ': keepalive\n\n';idle=0
            await asyncio.sleep(.25)
    return StreamingResponse(changes(),media_type='text/event-stream',headers={'Cache-Control':'no-cache','X-Accel-Buffering':'no'})
