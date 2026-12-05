"""Retryable projections of committed facts. Scientific execution never waits here."""
import asyncio
import httpx
from concurrent.futures import ThreadPoolExecutor
import json
import time
from .providers import LocalProvider, MemoryEvent, provider_for


class Outbox:
    def __init__(self,service,provider=None):
        self.service,self.store=service,service.store
        self.provider=provider or provider_for(service)

    def snapshot(self):
        with self.store.connect() as db:
            return [dict(row) for row in db.execute('SELECT document_id,status,attempts,error,updated FROM outbox ORDER BY updated')]

    def replay(self,document_id):
        with self.store.connect() as db:
            db.execute("UPDATE outbox SET status='pending',attempts=0,available_at=?,error=NULL WHERE document_id=?",(time.time(),document_id))

    async def once(self):
        now=time.time()
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute("SELECT * FROM outbox WHERE ((status IN ('pending','retry_wait','submitted') AND available_at<=?) OR (status='leased' AND lease_until<?)) ORDER BY updated LIMIT 1",(now,now)).fetchone()
            if row is None:return None
            row=dict(row)
            db.execute("UPDATE outbox SET status='leased',lease_until=?,updated=? WHERE document_id=?",(now+30,now,row['document_id']))
        payload=json.loads(row['payload']); spec=payload.get('spec',{})
        data_class=payload.get('data_class') or spec.get('inputs',{}).get('data_class','synthetic_public')
        if spec.get('evaluation',{}).get('partition')=='private_test':data_class='private_test'
        conditions=payload.get('conditions',{})
        if spec:
            conditions={k:str(spec[k]) for k in ('backend','algorithm','case_id')}
            conditions.update(partition=spec['evaluation']['partition'],units=spec['evaluation']['units'])
        event=MemoryEvent(document_id=row['document_id'],source_event_id=row['source_event_id'],source_revision=row['source_revision'],
            study_id=payload.get('study_id') or '',data_class=data_class,facts=payload,conditions=conditions,
            references=[{'kind':'run','id':payload['run_id']}] if payload.get('run_id') else payload.get('references',[]))
        if not event.study_id and payload.get('card'):
            for ref in payload['card'].get('references',[]):
                if ref.get('kind')=='run':
                    event.study_id=self.store.job(ref['id'])['study_id']
                    break
        provider = self.provider
        if hasattr(provider,'scoped'):
            from ..provenance import read_contract
            contract = read_contract(self.store,event.study_id) if event.study_id else {}
            from .cards import study_project
            owner = payload.get('card',{}).get('conditions',{}).get('project_id') or study_project(self.store.workspace,event.study_id)
            project = contract.get('authorization',{}).get('memory_project',owner if owner != 'legacy' else event.study_id or 'shared-reviewed')
            event.project_id = project
            provider = provider.in_bank(row['bank_id']) if row['bank_id']!='local' else provider.scoped(project,event.data_class)
            with self.store.connect() as db:
                db.execute('UPDATE outbox SET bank_id=? WHERE document_id=?',(provider.bank,row['document_id']))
        try:
            # Local overlay is immediate and idempotent, even while external indexing is down.
            local=await LocalProvider(self.service).retain(event)
            if local.get('card_id'):
                from .cards import Knowledge
                event.conditions=Knowledge(self.store,self.service.settings).read(local['card_id'])['conditions']
            if payload.get('kind')=='memory.revised' and hasattr(provider,'reconcile'):
                # A revised local card wins immediately. Remove superseded remote
                # documents before publishing its replacement; retries are safe.
                with self.store.connect() as db:
                    previous=db.execute("SELECT document_id,payload,bank_id FROM outbox WHERE document_id!=? AND status!='withdrawn'",(row['document_id'],)).fetchall()
                for old in previous:
                    body=json.loads(old['payload'])
                    if body.get('card',{}).get('card_id')==payload['card']['card_id'] or body.get('kind')=='evaluation.completed' and 'evaluation:'+str(body.get('run_id'))==payload.get('previous_source_event'):
                        target=provider.in_bank(old['bank_id']) if hasattr(provider,'in_bank') and old['bank_id']!='local' else provider
                        await target.revise({'withdraw':True,'document_id':old['document_id']})
                        with self.store.connect() as db:
                            db.execute("UPDATE outbox SET status='withdrawn' WHERE document_id=?",(old['document_id'],))
            if self.service.settings.memory_provider=='local' and isinstance(provider,LocalProvider):
                receipt=local
            elif payload.get('withdraw'):
                receipt={'status':'withdrawn','document_id':event.document_id}
            elif hasattr(provider,'reconcile'):
                receipt=await provider.reconcile(event.document_id,json.loads(row['receipt']) if row['receipt'] else None)
                if receipt['status']=='missing':receipt=await provider.retain(event)
            else:
                receipt=await provider.retain(event)
            status=receipt['status']
            with self.store.connect() as db:
                db.execute('UPDATE outbox SET status=?,receipt=?,lease_until=NULL,available_at=?,updated=?,error=NULL WHERE document_id=?',
                           (status,json.dumps(receipt),time.time()+2,time.time(),row['document_id']))
            return receipt
        except Exception as exc:
            attempts=row['attempts']+1
            status='quarantined' if attempts>=5 or isinstance(exc,PermissionError) else 'retry_wait'
            with self.store.connect() as db:
                db.execute('UPDATE outbox SET status=?,attempts=?,error=?,available_at=?,lease_until=NULL,updated=? WHERE document_id=?',
                    (status,attempts,f'{type(exc).__name__}: {str(exc)[:500]}',now+min(300,2**attempts),time.time(),row['document_id']))
            return {'status':status,'document_id':row['document_id'],'saved_locally':True}


class MemoryPump:
    """At most one bounded background request; no network in the supervisor tick."""
    def __init__(self,service):
        self.outbox=Outbox(service)
        self.pool=ThreadPoolExecutor(max_workers=1,thread_name_prefix='memory-projection')
        self.pending=None
        self.next_poll=0

    def tick(self):
        if time.monotonic()<self.next_poll or self.pending and not self.pending.done():return
        self.next_poll=time.monotonic()+1
        self.pending=self.pool.submit(lambda:asyncio.run(self.outbox.once()))

    def close(self):
        self.pool.shutdown(wait=True)
        client=getattr(self.outbox.provider,'client',None)
        if client is not None and not isinstance(client,httpx.AsyncClient):client.close()
