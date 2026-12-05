"""Optional HTTP adapter checked against Hindsight OpenAPI 1.1.0 (2026-10-30).

Live service/extraction acceptance is distinct from these wire contracts.
"""
import json
import os
import asyncio
from urllib.parse import quote
import httpx
from .providers import MemoryEvent, MemoryQuery

API_CONTRACT='1.1.0'


class HindsightProvider:
    def __init__(self,endpoint,bank,*,key='',client=None,allowed_classes=('synthetic_public','approved_external'),timeouts=None):
        self.endpoint=endpoint.rstrip('/')
        self.bank=bank
        self.client=client or httpx.Client()
        self.timeouts=timeouts or {'recall':2,'retain':10,'reconcile':5,'reflect':20,'health':2}
        self.headers={'Authorization':'Bearer '+key} if key else {}
        self.allowed_classes=set(allowed_classes)

    @classmethod
    def from_settings(cls,settings):
        return cls(os.environ.get(settings.memory_endpoint_env,''),settings.memory_bank,
                   key=os.environ.get(settings.memory_credential_env,''),allowed_classes=settings.memory_external_classes,timeouts=settings.memory_timeouts)

    def path(self,suffix=''):
        return '/v1/default/banks/'+quote(self.bank,safe='')+suffix

    def scoped(self, project, data_class):
        """A configured namespace contains distinct project and data-class banks."""
        return self.in_bank(f'{self.bank}--{project}--{data_class}')

    def in_bank(self, bank):
        provider = HindsightProvider(self.endpoint, bank, client=self.client, allowed_classes=self.allowed_classes,timeouts=self.timeouts)
        provider.headers = self.headers
        return provider

    async def request(self,method,path,**kwargs):
        if not self.endpoint:raise RuntimeError('Hindsight endpoint is not configured; local memory remains available')
        operation='recall' if path.endswith('/recall') else 'reflect' if path.endswith('/reflect') else 'health' if path=='/version' else 'retain' if method=='POST' else 'reconcile'
        kwargs.update(headers=self.headers,timeout=self.timeouts[operation])
        if isinstance(self.client,httpx.AsyncClient):
            response=await self.client.request(method,self.endpoint+path,**kwargs)
        else:
            response=await asyncio.to_thread(self.client.request,method,self.endpoint+path,**kwargs)
        response.raise_for_status()
        return response.json() if response.content else {}

    async def retain(self,event):
        event=MemoryEvent.model_validate(event)
        if event.data_class not in self.allowed_classes:raise PermissionError('Memory source is not approved for this endpoint')
        item={'content':json.dumps({'facts':event.facts,'references':event.references,'conditions':event.conditions},ensure_ascii=False),
              'document_id':event.document_id,'metadata':{'source_event_id':event.source_event_id,'source_revision':str(event.source_revision),
              'study_id':event.study_id,'project_id':event.project_id or '', 'data_class':event.data_class},'tags':[f'{k}:{v}' for k,v in event.conditions.items()],
              'observation_scopes':'combined','update_mode':'replace'}
        receipt=await self.request('POST',self.path('/memories'),json={'items':[item],'async':True})
        return {'status':'submitted','document_id':event.document_id,'provider':'hindsight',**receipt}

    async def reconcile(self,document_id,receipt=None):
        operation=(receipt or {}).get('operation_id')
        if operation:
            status=await self.request('GET',self.path('/operations/'+quote(operation,safe='')))
            if status['status']=='failed':raise RuntimeError(status.get('error_message') or 'Hindsight indexing failed')
            if status['status']!='completed':return {'status':'submitted',**(receipt or {})}
        try:
            document=await self.request('GET',self.path('/documents/'+quote(document_id,safe='')))
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code==404:return {'status':'missing'}
            raise
        # Document existence alone is not indexing completion after an uncertain request.
        ready=bool(operation) or document.get('memory_unit_count',0)>0
        return {'status':'indexed' if ready else 'submitted','document_id':document_id,'provider':'hindsight',
                'consolidation_status':'unknown','document':document}

    async def recall(self,query):
        query=MemoryQuery.model_validate(query)
        result=await self.request('POST',self.path('/memories/recall'),json={'query':query.query,'max_tokens':query.max_tokens,
            'budget':'low','tags':[f'{k}:{v}' for k,v in query.conditions.items()],'tags_match':'all_strict'})
        return {'provider':'hindsight','facts':result['results'],'status':'searchable'}

    async def reflect(self,request):
        request=MemoryQuery.model_validate(request)
        value=await self.request('POST',self.path('/reflect'),json={'query':request.query,'max_tokens':request.max_tokens,
            'budget':'low','tags':[f'{k}:{v}' for k,v in request.conditions.items()],'tags_match':'all_strict'})
        return {'status':'draft','review_status':'candidate','provider':'hindsight',**value}

    async def revise(self,change):
        if change.get('withdraw'):
            try:
                return await self.request('DELETE',self.path('/documents/'+quote(change['document_id'],safe='')))
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code!=404:raise
                return {'status':'missing'}
        return await self.retain(change['event'])

    async def health(self):
        version=await self.request('GET','/version')
        return {'provider':'hindsight','status':'ready','contract':API_CONTRACT,**version}


