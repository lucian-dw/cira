"""Small memory protocol: local scientific records remain authoritative."""
from typing import Any, Protocol
import asyncio
import httpx
from pydantic import Field
from ..models import Model


class MemoryEvent(Model):
    document_id: str
    source_event_id: str
    source_revision: int = 1
    study_id: str
    project_id: str | None = None
    data_class: str = 'synthetic_public'
    facts: dict[str, Any]
    references: list[dict] = Field(default_factory=list)
    conditions: dict[str, str] = Field(default_factory=dict)


class MemoryQuery(Model):
    query: str
    study_id: str | None = None
    project_id: str | None = None
    session_id: str | None = None
    conditions: dict[str, str] = Field(default_factory=dict)
    allowed_classes: list[str] = Field(default_factory=lambda: ['synthetic_public','approved_external','local_sensitive'])
    max_tokens: int = Field(default=4096,ge=0)
    limit: int = Field(default=5,ge=1,le=10)
    cutoff: float | None = None


class MemoryProvider(Protocol):
    async def retain(self, event: MemoryEvent) -> dict: ...
    async def recall(self, query: MemoryQuery) -> dict: ...
    async def reflect(self, request: MemoryQuery) -> dict: ...
    async def revise(self, change: dict) -> dict: ...
    async def health(self) -> dict: ...


class LocalProvider:
    def __init__(self, service):
        from .cards import Knowledge
        self.service=service
        self.knowledge=Knowledge(service.store,service.settings)

    async def retain(self,event):
        from .cards import retain_run
        event=MemoryEvent.model_validate(event)
        if event.facts.get('kind')=='evaluation.completed':
            card=retain_run(self.service,event.facts['run_id'])
        elif event.facts.get('card'):
            # The authoritative write precedes projection, including revisions.
            card=self.knowledge.read(event.facts['card']['card_id'])
        else:
            card=None  # Decision/correction cards are written by their owning transaction path.
        return {'status':'indexed','document_id':event.document_id,'card_id':card.get('card_id') if card else None,'provider':'local'}

    async def recall(self,query):
        return self.recall_now(query)

    def recall_now(self,query,*,preferred_sources=()):
        from ..agent.token_meter import TokenMeter
        from ..evidence import EvidenceResolver
        from .cards import SCIENTIFIC_SCOPE
        query=MemoryQuery.model_validate(query)
        conditions = {**query.conditions, **({'project_id':query.project_id} if query.project_id else {})}
        cards=self.knowledge.recall(query.query,conditions,10,cutoff=query.cutoff,preferred_sources=preferred_sources)
        selected=[]; used=0
        for card in cards:
            if card.get('data_class','synthetic_public') not in query.allowed_classes:continue
            # Reusable memory may cite its original study, but never bypass that
            # source's visibility or a withdrawn card/version.
            evidence=[]
            for ref in card.get('references',[]):
                sid=query.study_id
                if ref.get('kind')=='run':
                    try:sid=self.service.store.job(ref['id'])['study_id']
                    except KeyError:continue
                resolved=EvidenceResolver(self.service,sid,project_id=query.project_id,
                    session_id=query.session_id,allowed_classes=query.allowed_classes).resolve(ref,limit=1)
                evidence.append({'reference':ref,'status':resolved['status']})
            if any(e['status'] in {'restricted','stale'} for e in evidence):continue
            why = ('scientific conditions matched' if SCIENTIFIC_SCOPE.intersection(conditions)
                   else 'project source matched; verify the listed applicability')
            value={**card,'why_selected':why+'; ranked by current query and review status',
                   'source_refs':card.get('references',[]),'evidence_status':evidence,'review_status':card['status'],
                   'reference':{'kind':'memory','id':card['card_id'],'version':card['version']}, 'read_tool':'read_memory'}
            size=TokenMeter().count(value)
            if used+size>query.max_tokens:
                from ..context import _memory_preview
                value=_memory_preview(card)
                value['source_refs'] = card.get('references', [])
                if not query.study_id:
                    value['conditions'] = card['conditions']
                    value['matches_recall_conditions'] = False
                size=TokenMeter().count(value)
                if used+size>query.max_tokens:continue
            selected.append(value); used+=size
            if len(selected)>=query.limit:break
        from .playbooks import Playbooks
        books = Playbooks(self.service).recall(query, max_tokens=max(0, query.max_tokens-used))
        return {'cards':selected,'playbooks':books,'provider':'local','tokens':used+TokenMeter().count(books),'status':'searchable'}

    async def reflect(self,request):
        memories=await self.recall(request)
        return {'status':'awaiting_external_analysis','source':'local_evidence_packet','api_usage':None,
                'question':request.query,'evidence':memories,'instructions':'External analyst may propose explanations and a Playbook patch; no automatic promotion or execution.'}

    async def revise(self,change):
        return self.knowledge.revise(change['card_id'],change['changes'],change['reason'],change.get('expected_version'))

    async def health(self):
        return {'provider':'local','status':'ready','authority':'SQLite + artifacts'}


def provider_for(service, study_id=None, *, project_id=None, data_class='approved_external'):
    if service.settings.memory_provider=='hindsight':
        from .hindsight import HindsightProvider
        if not hasattr(service,'_memory_provider'):
            service._memory_provider=HindsightProvider.from_settings(service.settings)
        provider = service._memory_provider
        if study_id:
            from ..provenance import read_contract
            contract = read_contract(service.store,study_id)
            if contract.get('data_class','synthetic_public') not in service.settings.memory_external_classes:
                raise PermissionError('This project data class is not approved for external memory')
            from .cards import study_project
            owner = project_id or study_project(service.settings.workspace,study_id)
            project = contract.get('authorization',{}).get('memory_project',study_id if owner == 'legacy' else owner)
            return provider.scoped(project,contract.get('data_class','synthetic_public'))
        if project_id:
            if data_class not in service.settings.memory_external_classes:
                raise PermissionError('Project data class is not approved for external memory')
            return provider.scoped(project_id, data_class)
        return provider
    return LocalProvider(service)


async def _recall(service,query):
    """Fresh local overlay plus source-checked external retrieval; no stale cache."""
    query=MemoryQuery.model_validate(query)
    local=await LocalProvider(service).recall(query)
    if service.settings.memory_provider=='local':return local
    from ..provenance import read_contract
    contract=read_contract(service.store,query.study_id) if query.study_id else {}
    if query.project_id and not query.study_id:
        from ..projects import Projects
        contract={'data_class': Projects(service.settings).project(query.project_id).data_class}
    if contract.get('data_class','synthetic_public') not in service.settings.memory_external_classes:
        return {**local,'external_status':'restricted'}
    try:
        remote=await provider_for(service, query.study_id, project_id=query.project_id,
            data_class=contract.get('data_class','synthetic_public')).recall(query)
        source_ids={(fact.get('metadata') or {}).get('source_event_id') for fact in remote['facts']}
        local=LocalProvider(service).recall_now(query,preferred_sources=source_ids)
        # External facts influence ranking; canonical cards decide content and visibility.
        for card in local['cards']:
            if card.get('source_event') in source_ids:
                card['why_selected']+='; also retrieved by Hindsight'
        return {**local,'external_status':'searchable','external_hits':len(remote['facts'])}
    except (RuntimeError,OSError,ValueError,httpx.HTTPError) as exc:
        return {**local,'external_status':'degraded','error':str(exc)[:300]}


async def recall(service,query):
    from .snapshots import RecallSnapshots
    query=MemoryQuery.model_validate(query)
    if not query.project_id and query.conditions.get('project_id'):
        query = query.model_copy(update={'project_id':query.conditions['project_id']})
    snapshots=RecallSnapshots(service)
    result,identity=snapshots.get(query)
    if result is not None:return result
    from ..agent.session import encode
    pending = getattr(service, '_recall_pending', None)
    if pending is None:
        pending = service._recall_pending = {}
    key = (asyncio.get_running_loop(), encode(identity))
    if key not in pending:
        async def retrieve():
            start_rev = identity['memory_revision']
            value = await _recall(service,query)
            _, current = snapshots.get(query)
            if current['memory_revision'] != start_rev:
                # Bind the fresh local overlay to the revision read before it,
                # never attach a new generation to pre-query cards.
                value = {**value, **LocalProvider(service).recall_now(query)}
            return snapshots.save(query,current,value)
        pending[key] = asyncio.create_task(retrieve())
        pending[key].add_done_callback(lambda _: pending.pop(key, None))
    return await asyncio.shield(pending[key])


async def before_inference(service, study_id, query='', *, session_id=None):
    """Refresh retrieval from current evidence, with the same bounded local fallback."""
    import json
    if not study_id:
        from ..projects import Projects
        projects = Projects(service.settings)
        session = projects.session(session_id)
        task = projects.task(session['active_task_id']) if session['active_task_id'] else {}
        return await recall(service, MemoryQuery(
            project_id=session['project_id'], session_id=session_id,
            query=' '.join((task.get('goal',''),query)),
            conditions={'project_id':session['project_id']},
            allowed_classes=service.settings.model_external_classes,
            max_tokens=service.settings.context_memory_tokens, limit=3,
        ))
    from ..context import build_context
    facts = json.loads(build_context(service,study_id,query=query,memory_result={'cards':[],'status':'selecting'}))
    understanding = facts['understanding']
    symptoms = ' '.join(item.get('stop_reason') or '' for item in facts['selected_experiments'])
    questions = ' '.join(item['text'] for item in understanding['open_questions'])
    hypotheses = ' '.join(item['text'] for item in understanding['hypotheses'])
    return await recall(service,MemoryQuery(study_id=study_id,
        query=' '.join((facts['study']['objective'],query,hypotheses,questions,symptoms)),
        conditions=facts['recall_conditions'],allowed_classes=service.settings.model_external_classes,
        max_tokens=service.settings.context_memory_tokens,limit=3))
