"""Native continuation: wire replay, persistence, compaction and incomplete streams."""
import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from cira.agent.continuation import ContinuationContext
from cira.agent.messages import Message, ToolCall
from cira.agent.provider import create_provider
from cira.agent.provider_native import anthropic_messages, responses_input
from cira.agent.provider_gemini import interactions_input
from cira.agent.session import SessionStore
from cira.agent.token_meter import TokenMeter
from cira.config import Settings
from cira.connections import Connections, PRESETS
from test_provider_formats import EventStream, anthropic_events, responses_events, TOOLS


def gemini_events(status='requires_action'):
    events = [
        {'event_type':'interaction.created','interaction':{'id':'ix-1','model':'gemini-3.8-flash','status':'in_progress'}},
        {'event_type':'step.start','index':0,'step':{'type':'thought'}},
        {'event_type':'step.delta','index':0,'delta':{'type':'thought_signature','signature':'opaque+/=unchanged'}},
        {'event_type':'step.stop','index':0},
        {'event_type':'step.start','index':1,'step':{'type':'model_output','content':[{'type':'text','text':'Read ' }]}},
        {'event_type':'step.delta','index':1,'delta':{'type':'text','text':'evidence'}},
        {'event_type':'step.stop','index':1},
    ]
    for index, call in ((2,'a'), (3,'b')):
        events.extend([
            {'event_type':'step.start','index':index,'step':{'type':'function_call','id':call,'name':'inspect','arguments':{}}},
            {'event_type':'step.delta','index':index,'delta':{'type':'arguments_delta','arguments':'{"case":'}},
            {'event_type':'step.delta','index':index,'delta':{'type':'arguments_delta','arguments':'"public"}'}},
            {'event_type':'step.stop','index':index},
        ])
    events.append({'event_type':'interaction.completed','interaction':{'id':'ix-1','status':status,'usage':{'total_input_tokens':10,'total_output_tokens':5,'total_thought_tokens':20,'total_tokens':35}}})
    # EventStream emits the SSE event name from type; Gemini uses event_type in JSON.
    return [dict(event, type=event['event_type']) for event in events]


@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.setenv('PROVIDER_TEST_KEY','fixture-secret')
    return Settings(workspace=tmp_path, data_root=tmp_path, knowledge_root=tmp_path,
                    provider='google', model='gemini-3.8-flash', api_enabled=True,
                    api_key_env='PROVIDER_TEST_KEY', model_context_tokens=50000)


def test_gemini_native_multitool_stream_signature_replay_and_images(settings):
    requests, observed = [], []
    stream = EventStream(gemini_events())
    def handler(request):
        assert str(request.url) == 'https://generativelanguage.googleapis.com/v1beta/interactions?alt=sse'
        assert request.headers['x-goog-api-key'] == 'fixture-secret'
        assert 'authorization' not in request.headers and 'key' not in request.url.params
        requests.append(json.loads(request.content))
        return httpx.Response(200, stream=stream)
    initial = [Message('system','stable rules'),Message('user','inspect', images=[{'data_url':'data:image/png;base64,aW1hZ2U='}])]
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            provider = create_provider(settings,client)
            async for event in provider.stream(initial,TOOLS,max_tokens=256):
                observed.append(event)
                if event.type=='tool_call_complete': assert stream.last_type=='step.stop'
            reply = observed[-1].reply
            store = SessionStore(settings.workspace)
            store.ensure('s','study')
            store.append('s',None,'g',reply.message)
            restored = SessionStore(settings.workspace).view('s')[1][0]['message']
            await provider.complete([*initial,restored,Message('tool','a-result',tool_call_id='a'),Message('tool','b-result',tool_call_id='b')],TOOLS,max_tokens=256)
    asyncio.run(run())
    assert [e.delta for e in observed if e.type=='text_delta']==['Read ','evidence']
    assert [e.index for e in observed if e.type=='tool_call_complete']==[0,1]
    assert observed[-1].reply.usage.total==35
    assert requests[0]['store'] is False and requests[0]['system_instruction']=='stable rules'
    assert requests[0]['input'][0]['content'][1]['mime_type']=='image/png'
    steps=requests[1]['input']
    assert steps[1]=={'type':'thought','signature':'opaque+/=unchanged'}
    assert [x['call_id'] for x in steps if x['type']=='function_result']==['a','b']
    assert 'opaque+/=unchanged' not in json.dumps(SessionStore(settings.workspace).snapshot('s'))
    assert 'opaque+/=unchanged' not in json.dumps([e.as_dict() for e in observed])
    assert TokenMeter().measure([observed[-1].reply.message],[])['total']>TokenMeter().measure([Message.from_dict(observed[-1].reply.message.as_dict())],[])['total']


@pytest.mark.parametrize('protocol,provider,events,encoder',[
    ('anthropic-messages','anthropic',anthropic_events,lambda messages:anthropic_messages(messages)[1]),
    ('openai-responses','openai',responses_events,responses_input),
])
def test_existing_native_providers_replay_signed_blocks(settings,protocol,provider,events,encoder):
    settings.provider,settings.api_format=provider,protocol
    chunks=events()
    if provider=='anthropic':
        chunks.insert(3,{'type':'content_block_delta','index':0,'delta':{'type':'signature_delta','signature':'claude-signature'}})
        chunks[1]['content_block']['signature']=''
        chunks.insert(5,{'type':'content_block_start','index':10,'content_block':{'type':'redacted_thinking','data':'encrypted-redaction'}})
        chunks.insert(6,{'type':'content_block_stop','index':10})
    else:
        chunks[-1]['response']['output'].insert(0,{'type':'reasoning','id':'rs-1','summary':[],'encrypted_content':'openai-encrypted'})
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r:httpx.Response(200,stream=EventStream(chunks)))) as client:
            return await create_provider(settings,client).complete([Message('user','inspect')],TOOLS,max_tokens=256)
    reply=asyncio.run(run())
    assert reply.finish_reason=='tool_calls'
    store=SessionStore(settings.workspace);store.ensure('s','study');store.append('s',None,'g',reply.message)
    restored=SessionStore(settings.workspace).view('s')[1][0]['message']
    wire=encoder([restored,Message('tool','result',tool_call_id=restored.tool_calls[0].id)])
    if provider=='anthropic':
        assert wire[0]['content'][0]=={'type':'thinking','thinking':'secret reasoning','signature':'claude-signature'}
        assert wire[0]['content'][1]=={'type':'redacted_thinking','data':'encrypted-redaction'}
    else:
        assert wire[0]['encrypted_content']=='openai-encrypted'
    assert 'provider_data' not in json.dumps(store.snapshot('s'))


def test_native_prefix_survives_research_updates_restart_and_resets_after_compaction(settings):
    store=SessionStore(settings.workspace);store.ensure('s','study')
    store.append('s',None,'u',Message('user','inspect'))
    provider=SimpleNamespace(provider='google',model='gemini',api_format='gemini-interactions',scope={'model':'gemini','url':'example'})
    fresh=[Message('system','rules'),Message('system','facts-v1'),Message('user','inspect')]
    context=ContinuationContext(store,settings,provider)
    first=context.prepare('s',fresh,TOOLS,256)
    reply=Message('assistant',tool_calls=[ToolCall('a','inspect',{})],provider_data={'format':'gemini-interactions','items':[{'type':'thought','signature':'signed'}, {'type':'function_call','id':'a','name':'inspect','arguments':{}}]})
    seq=store.append('s',None,'g',reply,continuation=context.checkpoint(first,reply))
    store.append('s',None,'g',Message('tool','result',tool_call_id='a'))
    fresh[1]=Message('system','facts-v2')
    next_context=ContinuationContext(SessionStore(settings.workspace),settings,provider)
    second=next_context.prepare('s',fresh,TOOLS,256)
    assert second[:len(first)]==first
    assert second[-1].role=='user' and 'facts-v2' in second[-1].text
    assert interactions_input(second)[1][1]['signature']=='signed'
    provider.scope['profile_revision'] = 2
    rotated = ContinuationContext(store,settings,provider).prepare('s',fresh+[reply],TOOLS,256)
    assert all(not m.provider_data and not m.tool_calls for m in rotated)
    session,_=store.view('s')
    assert store.compact('s',session['revision'],seq+1,{'kind':'test'})
    reset=next_context.prepare('s',fresh+[reply,Message('tool','result',tool_call_id='a')],TOOLS,256)
    assert all(not m.provider_data and not m.tool_calls and m.role!='tool' for m in reset)
    assert 'Historical tool call and recorded outcome' in reset[-1].text


def test_continuation_keeps_new_upload_once_and_appends_fresh_diagnostic(settings):
    store = SessionStore(settings.workspace)
    store.ensure('s', 'study')
    user = Message('user', 'Start')
    store.append('s', None, 'request', user)
    provider = SimpleNamespace(provider='google', model='fixture', api_format='gemini-interactions', scope={})
    fresh = [Message('system', 'rules'), Message('system', 'facts'), user]
    context = ContinuationContext(store, settings, provider)
    first = context.prepare('s', fresh, [], 256)
    reply = Message('assistant', 'Ready')
    store.append('s', None, 'reply', reply, continuation=context.checkpoint(first, reply))
    upload = Message('user', 'Inspect this image', images=[{'data_url': 'data:image/png;base64,eA=='}])
    diagnostic = Message('user', 'Current diagnostic', images=[{'data_url': 'data:image/png;base64,eQ=='}])
    store.append('s', None, 'upload', upload)

    resumed = ContinuationContext(store, settings, provider).prepare(
        's', fresh + [reply, upload, diagnostic], [], 256,
    )

    assert resumed == first + [reply, upload, diagnostic]
    assert TokenMeter(protocol='gemini-interactions').measure(resumed, [])['components']['images'] == 4096


def test_gemini_truncated_and_incomplete_responses_do_not_succeed(settings):
    async def collect(events):
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r:httpx.Response(200,stream=EventStream(events)))) as client:
            return [e async for e in create_provider(settings,client).stream([Message('user','inspect')],TOOLS,max_tokens=256)]
    assert asyncio.run(collect(gemini_events()[:-1]))[-1].type=='error'
    final=asyncio.run(collect(gemini_events('incomplete')))[-1]
    assert final.reply.finish_reason=='length' and final.reply.usage.total==35


def test_google_connection_model_listing_and_restart(settings):
    connections=Connections(settings)
    body={**next(p for p in PRESETS if p['id']=='google'),'api_key':'fixture-google','activate':True}
    seen=[]
    def handler(request):
        seen.append(request)
        assert request.headers['x-goog-api-key']=='fixture-google'
        return httpx.Response(200,json={'models':[{'name':'models/gemini-3.8-flash'}]})
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        assert connections.probe(body,client=client)['models']==['gemini-3.8-flash']
    assert seen[0].url.path=='/v1beta/models'
    connections.save(body)
    assert settings.api_profile_revision == 1
    connections.save(body)
    assert settings.api_profile_revision == 2
    cleared = connections.probe({**body, 'api_key':'', 'clear_key':True})
    assert not cleared['ok']  # A draft deletion must not test the old saved key.
    assert settings.api_format=='gemini-interactions'
    assert 'fixture-google' not in json.dumps(connections.snapshot())


def test_connections_smoke_uses_only_two_synthetic_requests(settings):
    connections=Connections(settings)
    body={**next(p for p in PRESETS if p['id']=='google'),'api_key':'test-only-key'}
    requests=[]
    def handler(request):
        payload=json.loads(request.content);requests.append(payload)
        text=payload['input'][0]['content'][0]['text']
        token=text.split('with token ')[1].split('.')[0]
        if len(requests)==1:
            events=[{'type':'interaction.created','interaction':{'model':settings.model}},
                    {'type':'step.start','index':0,'step':{'type':'thought','signature':'smoke-signature'}},
                    {'type':'step.stop','index':0},
                    {'type':'step.start','index':1,'step':{'type':'function_call','id':'ping','name':'connection_ping','arguments':{'token':token}}},
                    {'type':'step.stop','index':1},
                    {'type':'interaction.completed','interaction':{'status':'requires_action','usage':{'total_input_tokens':10,'total_output_tokens':3}}}]
        else:
            assert payload['input'][1]['signature']=='smoke-signature'
            assert payload['input'][-1]['call_id']=='ping'
            events=[{'type':'step.start','index':0,'step':{'type':'model_output','content':[{'type':'text','text':token}]}},
                    {'type':'step.stop','index':0},
                    {'type':'interaction.completed','interaction':{'status':'completed','usage':{'total_input_tokens':20,'total_output_tokens':4}}}]
        return httpx.Response(200,stream=EventStream(events))
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await connections.smoke(body,client=client)
    result=asyncio.run(run())
    assert result['ok'] and result['requests']==2 and result['tokens']==37
    assert not connections.path.exists() and 'test-only-key' not in json.dumps(result)


def test_gemini_runs_through_engine_and_resumes_without_repeating_tools(tmp_path,monkeypatch):
    from pathlib import Path
    from pydantic import BaseModel
    from cira.agent.engine import AgentEngine
    from cira.agent.registry import ToolRegistry,ToolSpec
    from cira.experiments.service import ExperimentService
    from cira.models import StudySpec
    root=Path(__file__).resolve().parents[1]
    monkeypatch.setenv('GEMINI_FIXTURE','only-test')
    settings=Settings(workspace=tmp_path,data_root=tmp_path,knowledge_root=root/'knowledge',
                      provider='google',model='gemini-3.8-flash',api_key_env='GEMINI_FIXTURE',api_enabled=True,
                      model_context_tokens=100000)
    service=ExperimentService(settings)
    service.store.create_study(StudySpec.model_validate_json((root/'examples/fake-study.json').read_text()))
    executions=[];requests=[]
    class Args(BaseModel): case:str
    async def inspect(case): executions.append(case);return {'case':case,'evidence':'actual tool fixture'}
    registry=ToolRegistry([ToolSpec('inspect','inspect',Args.model_json_schema(),inspect,input_model=Args)])
    def handler(request):
        body=json.loads(request.content);requests.append(body)
        if len(requests)==1:
            events=gemini_events()
        else:
            assert body['input'][:len(requests[0]['input'])]==requests[0]['input']
            assert any(s.get('signature')=='opaque+/=unchanged' for s in body['input'])
            assert len([s for s in body['input'] if s['type']=='function_result'])==2
            events=[{'type':'step.start','index':0,'step':{'type':'model_output','content':[{'type':'text','text':'Evidence received.'}]}},
                    {'type':'step.stop','index':0},
                    {'type':'interaction.completed','interaction':{'status':'completed','usage':{'total_input_tokens':30,'total_output_tokens':4}}}]
        return httpx.Response(200,stream=EventStream(events))
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            first=await AgentEngine(settings,SessionStore(tmp_path),registry,create_provider(settings,client)).run(service,'fake-demo','inspect')
            assert first.finish_reason=='completed',first.text
            second=await AgentEngine(settings,SessionStore(tmp_path),registry,create_provider(settings,client)).run(service,'fake-demo','What did the evidence say?')
            assert second.finish_reason=='completed',second.text
    asyncio.run(run())
    assert executions==['public','public'] and len(requests)==3
    assert 'provider_data' not in json.dumps(SessionStore(tmp_path).snapshot('research-fake-demo'))
