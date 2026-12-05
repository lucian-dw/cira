"""Projection recovery and procedure execution; no live model or memory service."""
import asyncio
import json
from pathlib import Path
import httpx

from cira.config import Settings
from cira.experiments.service import ExperimentService
from cira.knowledge.cards import Knowledge
from cira.knowledge.hindsight import HindsightProvider
from cira.knowledge.outbox import Outbox
from cira.knowledge.playbooks import Playbooks
from cira.knowledge.providers import MemoryEvent
from cira.models import ExperienceCard, StudySpec


def service_at(path):
    service=ExperimentService(Settings(workspace=path,data_root=path/'data',knowledge_root=path/'knowledge'))
    service.store.create_study(StudySpec.model_validate_json((Path(__file__).parents[1]/'examples/fake-study.json').read_text()))
    return service


def test_outbox_retry_keeps_overlay_and_revision(tmp_path):
    service=service_at(tmp_path)
    knowledge=Knowledge(service.store)
    knowledge.retain(ExperienceCard(card_id='lesson',topic='残差 plateau',conditions={},action='read',observation='one run',
        interpretation='candidate',hypothesis='scale',evidence=['fixture']))
    class Down:
        async def retain(self,event):raise ConnectionError('offline')
    receipt=asyncio.run(Outbox(service,Down()).once())
    assert receipt['status']=='retry_wait' and knowledge.recall('残差')[0]['card_id']=='lesson'
    Outbox(service).replay(receipt['document_id'])
    assert asyncio.run(Outbox(service).once())['status']=='indexed'
    knowledge.review('lesson','development reviewer','Scope checked against the fixture')
    assert asyncio.run(Outbox(service).once())['status']=='indexed'
    assert knowledge.read('lesson')['version']==2


def test_hindsight_wire_and_receipt_reconciliation():
    requests=[]
    def handler(request):
        requests.append(request)
        if request.method=='POST':return httpx.Response(200,json={'operation_id':'op','success':True})
        if '/operations/' in str(request.url):return httpx.Response(200,json={'status':'completed'})
        return httpx.Response(200,json={'memory_unit_count':1})
    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            provider=HindsightProvider('http://fixture','test-bank',client=client)
            event=MemoryEvent(document_id='event:v1',source_event_id='event',study_id='study',facts={'observed':1})
            submitted=await provider.retain(event)
            assert submitted['status']=='submitted'
            indexed=await provider.reconcile(event.document_id,submitted)
            assert indexed['status']=='indexed' and indexed['consolidation_status']=='unknown'
    asyncio.run(scenario())
    body=json.loads(requests[0].content)
    assert body['async'] and body['items'][0]['document_id']=='event:v1'


def test_playbook_review_restart_and_stop_branch(tmp_path):
    service=service_at(tmp_path)
    books=Playbooks(service)
    books.save({'id':'diagnose','title':'Read current facts','scope':{},'preconditions':{},
        'steps':[{'id':'inspect','tool':'get_study','explanation':'Read facts'},
                 {'id':'later','tool':'inspect_case','explanation':'Only if unpaused'}],
        'expected_observations':['current state'],
        'stop_rules':[{'after_step':'inspect','path':'state.paused','equals':False}],
        'cost_profile':{'experiment_seconds':0},'evidence_refs':[]})
    reviewed=books.review('diagnose','development reviewer',reason='Read-only fixture reviewed')
    result=asyncio.run(books.execute('fake-demo','diagnose','one',version=reviewed['version']))
    assert result['status']=='stopped'
    resumed=asyncio.run(Playbooks(service).execute('fake-demo','diagnose','one',version=reviewed['version']))
    assert len(resumed['results'])==1
