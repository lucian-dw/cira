"""Protocol fixtures exercise real SSE framing without external API requests."""
import asyncio
import json

import httpx
import pytest

from cira.agent.messages import Message, ToolCall
from cira.agent.provider import OpenAICompatibleProvider, create_provider
from cira.agent.provider_native import AnthropicMessagesProvider, OpenAIResponsesProvider
from cira.config import Settings


TOOLS = [{'type': 'function', 'function': {'name': 'inspect', 'description': 'Inspect a case', 'parameters': {'type': 'object', 'properties': {'case': {'type': 'string'}}}}}]
HISTORY = [Message('system', 'Research rules'), Message('user', 'Inspect both'),
           Message('assistant', 'Inspecting', [ToolCall('old-a', 'inspect', {'case': 'a'}), ToolCall('old-b', 'inspect', '{"case":"b"}')]),
           Message('tool', 'result a', tool_call_id='old-a'), Message('tool', 'result b', tool_call_id='old-b'),
           Message('user', 'Continue')]


@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.setenv('PROVIDER_TEST_KEY', 'mock-key-no-network')
    return Settings(workspace=tmp_path, data_root=tmp_path, knowledge_root=tmp_path,
                    provider='openai', model='fixture-model', api_enabled=True,
                    api_key_env='PROVIDER_TEST_KEY')


def frame(value):
    name = 'event: ' + value['type'] + '\n' if value.get('type') else ''
    return (name + 'data: ' + json.dumps(value) + '\n\n').encode()


class EventStream(httpx.AsyncByteStream):
    def __init__(self, events):
        self.events, self.last_type = events, None

    async def __aiter__(self):
        for event in self.events:
            self.last_type = event.get('type')
            yield frame(event)
            await asyncio.sleep(0)


def anthropic_events(stop='tool_use'):
    return [
        {'type': 'message_start', 'message': {'model': 'actual-claude', 'usage': {'input_tokens': 10, 'output_tokens': 1, 'cache_read_input_tokens': 3}, 'content': []}},
        {'type': 'content_block_start', 'index': 0, 'content_block': {'type': 'thinking', 'thinking': ''}},
        {'type': 'content_block_delta', 'index': 0, 'delta': {'type': 'thinking_delta', 'thinking': 'secret reasoning'}},
        {'type': 'content_block_stop', 'index': 0},
        {'type': 'content_block_start', 'index': 1, 'content_block': {'type': 'text', 'text': ''}},
        {'type': 'content_block_delta', 'index': 1, 'delta': {'type': 'text_delta', 'text': 'Inspect'}},
        {'type': 'content_block_stop', 'index': 1},
        {'type': 'content_block_start', 'index': 2, 'content_block': {'type': 'tool_use', 'id': 'new-a', 'name': 'inspect', 'input': {}}},
        {'type': 'content_block_delta', 'index': 2, 'delta': {'type': 'input_json_delta', 'partial_json': '{}'}},
        {'type': 'ping'},
        {'type': 'content_block_stop', 'index': 2},
        {'type': 'content_block_start', 'index': 3, 'content_block': {'type': 'tool_use', 'id': 'new-b', 'name': 'inspect', 'input': {}}},
        {'type': 'content_block_stop', 'index': 3},
        {'type': 'message_delta', 'delta': {'stop_reason': stop}, 'usage': {'output_tokens': 7}},
        {'type': 'message_stop'},
    ]


def response_function(index, call_id, arguments='', status='in_progress'):
    return {'type': 'function_call', 'id': 'fc-' + call_id, 'call_id': call_id,
            'name': 'inspect', 'arguments': arguments, 'status': status}


def responses_events(status='completed'):
    first = response_function(2, 'new-a', '{"case":"a"}', 'completed')
    second = response_function(4, 'new-b', '{}', 'completed')
    output = [{'type': 'reasoning', 'id': 'rs-1', 'summary': []},
              {'type': 'message', 'id': 'msg-1', 'status': 'completed', 'role': 'assistant',
               'content': [{'type': 'output_text', 'text': 'Inspect', 'annotations': []}]}, first, second]
    return [
        {'type': 'response.created', 'response': {'id': 'resp-1', 'model': 'actual-openai', 'status': 'in_progress'}},
        {'type': 'response.output_item.added', 'output_index': 0, 'item': output[0]},
        {'type': 'response.reasoning_summary_text.delta', 'output_index': 0, 'delta': 'secret reasoning'},
        {'type': 'response.output_text.delta', 'output_index': 1, 'content_index': 0, 'item_id': 'msg-1', 'delta': 'Inspect'},
        {'type': 'response.output_item.added', 'output_index': 2, 'item': response_function(2, 'new-a')},
        {'type': 'response.function_call_arguments.delta', 'output_index': 2, 'item_id': 'fc-new-a', 'delta': '{}'},
        {'type': 'response.function_call_arguments.done', 'output_index': 2, 'item_id': 'fc-new-a', 'arguments': first['arguments']},
        {'type': 'response.output_item.done', 'output_index': 2, 'item': first},
        {'type': 'response.output_item.added', 'output_index': 4, 'item': response_function(4, 'new-b')},
        {'type': 'response.output_item.done', 'output_index': 4, 'item': second},
        {'type': 'response.' + status, 'response': {'id': 'resp-1', 'status': status, 'model': 'actual-openai',
             'output': output, 'usage': {'input_tokens': 11, 'output_tokens': 8},
             'incomplete_details': {'reason': 'max_output_tokens'} if status == 'incomplete' else None}},
    ]


def test_anthropic_native_wire_history_and_early_completion(settings):
    settings.provider, settings.api_format = 'anthropic', 'anthropic-messages'
    stream = EventStream(anthropic_events())
    received = []

    def handler(request):
        assert request.url == 'https://api.anthropic.com/v1/messages'
        assert request.headers['x-api-key'] == 'mock-key-no-network'
        assert request.headers['anthropic-version'] == '2023-06-01'
        assert 'authorization' not in request.headers
        body = json.loads(request.content)
        assert body['system'] == [{'type':'text','text':'Research rules','cache_control':{'type':'ephemeral','ttl':'5m'}}] and body['max_tokens'] == 100
        assert body['tools'][-1]['cache_control']['type'] == 'ephemeral'
        assert body['tools'][0]['input_schema'] == TOOLS[0]['function']['parameters']
        assert body['messages'][1]['content'][1:] == [
            {'type': 'tool_use', 'id': 'old-a', 'name': 'inspect', 'input': {'case': 'a'}},
            {'type': 'tool_use', 'id': 'old-b', 'name': 'inspect', 'input': {'case': 'b'}}]
        assert body['messages'][2]['content'] == [
            {'type': 'tool_result', 'tool_use_id': 'old-a', 'content': 'result a'},
            {'type': 'tool_result', 'tool_use_id': 'old-b', 'content': 'result b'},
            {'type': 'text', 'text': 'Continue', 'cache_control':{'type':'ephemeral','ttl':'5m'}}]
        return httpx.Response(200, stream=stream)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            async for event in create_provider(settings, client).stream(HISTORY, TOOLS, max_tokens=100):
                received.append(event)
                if event.type == 'tool_call_complete':
                    assert stream.last_type == 'content_block_stop'
                if event.type == 'tool_arguments_delta':
                    assert not any(e.type == 'tool_call_complete' for e in received)
    asyncio.run(run())
    complete = [e for e in received if e.type == 'tool_call_complete']
    assert [e.index for e in complete] == [0, 1]
    reply = received[-1].reply
    assert reply.finish_reason == 'tool_calls' and reply.usage.total == 20
    assert reply.actual_model == 'actual-claude' and reply.message.text == 'Inspect'
    assert [e.tool_call for e in complete] == reply.message.tool_calls
    assert 'secret reasoning' not in json.dumps([e.as_dict() for e in received])


@pytest.mark.parametrize('max_tokens', [100, None])
def test_responses_native_wire_history_and_authoritative_done(settings, max_tokens):
    stream = EventStream(responses_events())
    received = []

    def handler(request):
        assert request.url == 'https://api.openai.com/v1/responses'
        assert request.headers['authorization'] == 'Bearer mock-key-no-network'
        body = json.loads(request.content)
        assert body['store'] is False
        assert body.get('max_output_tokens') == max_tokens
        assert ('max_output_tokens' in body) == (max_tokens is not None)
        assert 'previous_response_id' not in body
        assert body['include'] == ['reasoning.encrypted_content']
        assert body['tools'][0]['strict'] is False and body['tools'][0]['name'] == 'inspect'
        assert body['input'][3:7] == [
            {'type': 'function_call', 'call_id': 'old-a', 'name': 'inspect', 'arguments': '{"case":"a"}'},
            {'type': 'function_call', 'call_id': 'old-b', 'name': 'inspect', 'arguments': '{"case":"b"}'},
            {'type': 'function_call_output', 'call_id': 'old-a', 'output': 'result a'},
            {'type': 'function_call_output', 'call_id': 'old-b', 'output': 'result b'}]
        return httpx.Response(200, stream=stream)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            async for event in create_provider(settings, client).stream(HISTORY, TOOLS, max_tokens=max_tokens):
                received.append(event)
                if event.type == 'tool_call_complete':
                    assert stream.last_type in {'response.function_call_arguments.done', 'response.output_item.done'}
                if event.type == 'tool_arguments_delta':
                    assert not any(e.type == 'tool_call_complete' for e in received)
    asyncio.run(run())
    complete = [e for e in received if e.type == 'tool_call_complete']
    assert [e.index for e in complete] == [0, 1]  # Output indexes 2 and 4 are not tool indexes.
    assert complete[0].tool_call.arguments == '{"case":"a"}'  # .done is authoritative.
    reply = received[-1].reply
    assert reply.finish_reason == 'tool_calls' and reply.usage.total == 19
    assert reply.actual_model == 'actual-openai'
    assert [e.tool_call for e in complete] == reply.message.tool_calls
    assert 'secret reasoning' not in json.dumps([e.as_dict() for e in received])


def test_research_reply_uses_available_window_and_endpoint_limit(settings):
    from cira.agent.provider_capabilities import profile

    settings.provider, settings.model = 'deepseek-official', 'deepseek-flash'
    provider = create_provider(settings)
    capabilities = profile(settings)
    assert provider.reply_limit(capabilities, 118000) == 118000
    assert provider.reply_limit(capabilities, 500000) == capabilities['max_output'] == 393216
    assert provider.reply_limit({}, 118000) is None


def test_deepseek_responses_replays_tools_and_requests_typed_decisions(settings):
    settings.provider = 'deepseek-official'
    settings.api_format = 'openai-responses'
    settings.base_url = 'https://api.deepseek.com'
    requests = []
    def handler(request):
        body = json.loads(request.content)
        requests.append(body)
        assert 'previous_response_id' not in body
        assert body['reasoning'] == {'effort': 'none'}
        assert body['text']['format']['schema'] == {'type':'object'}
        assert body['tools'][0] == dict(type='function', **TOOLS[0]['function'], strict=False)
        return httpx.Response(200, stream=EventStream(responses_events()))

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            provider = create_provider(settings, client)
            provider.output_schema = {'type':'object'}
            first = await provider.complete(HISTORY, TOOLS, max_tokens=100)
            history = [*HISTORY, first.message, *[Message('tool', 'observed evidence', tool_call_id=c.id) for c in first.message.tool_calls]]
            await provider.complete(history, TOOLS, max_tokens=100)
            assert requests[1]['input'][-2:] == [dict(type='function_call_output', call_id=c.id, output='observed evidence') for c in first.message.tool_calls]
            assert first.message.provider_data['items'][0] in requests[1]['input']
    asyncio.run(run())


def test_upstream_errors_keep_reason_and_request_id_without_credentials(settings):
    from cira.errors import ModelRequestError, error_info
    settings.base_url = 'https://api.deepseek.com'
    settings.provider = 'deepseek-official'
    async def run():
        for status, kind, retryable in [(400, 'REQUEST_ERROR', False), (401, 'AUTH_ERROR', False), (429, 'RATE_LIMIT', True), (503, 'SERVER_ERROR', True)]:
            def handler(request):
                return httpx.Response(status, headers={'x-request-id':'req-real-header'}, json={'error':{'message':"Field 'include' is not supported; Bearer mock-key-no-network", 'type':'invalid_request_error', 'param':'include'}})
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                with pytest.raises(ModelRequestError) as caught:
                    await create_provider(settings, client).complete(HISTORY, TOOLS, max_tokens=100)
                error = caught.value.diagnostic
                assert (error['type'], error['retryable'], error['status']) == (kind, retryable, status)
                assert error['provider'] == 'deepseek-official' and error['request_id'] == 'req-real-header'
                assert error['param'] == 'include' and "Field 'include' is not supported" in error['detail']
                assert 'mock-key-no-network' not in json.dumps(error)
        assert error_info(httpx.ConnectError('offline'))['type'] == 'NETWORK_ERROR'
        assert error_info(ValueError('invalid arguments'), tool='ssh_run')['type'] == 'TOOL_ERROR'
    asyncio.run(run())


@pytest.mark.parametrize('provider,token_field', [('openai', 'max_completion_tokens'), ('deepseek-official', 'max_tokens')])
def test_chat_wire_preserves_history_and_dense_indexes(settings, provider, token_field):
    settings.provider, settings.api_format = provider, 'chat-completions'
    chunks = [
        {'choices': [{'delta': {'tool_calls': [{'index': 3, 'id': 'new-a', 'function': {'name': 'inspect', 'arguments': '{}'}}]}, 'finish_reason': None}]},
        {'choices': [{'delta': {}, 'finish_reason': 'tool_calls'}]},
        {'choices': [], 'usage': {'prompt_tokens': 2, 'completion_tokens': 3}},
    ]

    def handler(request):
        body = json.loads(request.content)
        assert request.url.path.endswith('/chat/completions')
        assert body[token_field] == 100
        assert ('thinking' in body) == provider.startswith('deepseek')
        assert body['messages'][2]['tool_calls'][0]['id'] == 'old-a'
        assert body['messages'][3]['tool_call_id'] == 'old-a'
        return httpx.Response(200, content=b''.join(frame(c) for c in chunks) + b'data: [DONE]\n\n')

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return [e async for e in create_provider(settings, client).stream(HISTORY, TOOLS, max_tokens=100)]
    events = asyncio.run(run())
    assert [e.index for e in events if e.type.startswith('tool_')] == [0, 0]
    assert events[-1].reply.usage.total == 5


@pytest.mark.parametrize('provider,events,finish,total', [
    ('anthropic', anthropic_events('max_tokens'), 'length', 20),
    ('anthropic', anthropic_events('pause_turn'), 'pause_turn', 20),
    ('openai', responses_events('incomplete'), 'length', 19),
    ('openai', responses_events('failed'), 'failed', 19),
])
def test_invalid_terminal_preserves_usage(settings, provider, events, finish, total):
    settings.provider = provider

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(200, stream=EventStream(events)))) as client:
            return [e async for e in create_provider(settings, client).stream(HISTORY, TOOLS, max_tokens=100)]
    result = asyncio.run(run())
    assert result[-1].type == 'response_complete'
    assert result[-1].reply.finish_reason == finish
    assert result[-1].reply.usage.total == total


@pytest.mark.parametrize('provider,events', [('anthropic', anthropic_events()[:-1]), ('openai', responses_events()[:-1])])
def test_eof_is_not_a_success(settings, provider, events):
    settings.provider = provider

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(200, stream=EventStream(events)))) as client:
            return [e async for e in create_provider(settings, client).stream(HISTORY, TOOLS, max_tokens=100)]
    result = asyncio.run(run())
    assert result[-1].type == 'error'
    assert not any(e.type == 'response_complete' for e in result)


@pytest.mark.parametrize('provider', ['anthropic', 'openai'])
def test_completed_call_cannot_mutate(settings, provider):
    settings.provider = provider
    if provider == 'anthropic':
        events = anthropic_events()[:11] + [{'type': 'content_block_delta', 'index': 2, 'delta': {'type': 'input_json_delta', 'partial_json': 'changed'}}]
    else:
        events = responses_events()[:7] + [{'type': 'response.output_item.done', 'output_index': 2, 'item': response_function(2, 'new-a', '{"changed":true}', 'completed')}]

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(200, stream=EventStream(events)))) as client:
            return [e async for e in create_provider(settings, client).stream(HISTORY, TOOLS, max_tokens=100)]
    result = asyncio.run(run())
    assert result[-1].type == 'error'
    first = next(e.tool_call for e in result if e.type == 'tool_call_complete')
    assert first.arguments == ('{}' if provider == 'anthropic' else '{"case":"a"}')


@pytest.mark.parametrize('provider,error', [('anthropic', {'type': 'error', 'error': {'type': 'overloaded_error', 'message': 'overloaded'}}), ('openai', {'type': 'error', 'code': 'server_error', 'message': 'overloaded'})])
def test_native_stream_error(settings, provider, error):
    settings.provider = provider

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(200, content=frame(error)))) as client:
            return [e async for e in create_provider(settings, client).stream(HISTORY, TOOLS, max_tokens=100)]
    result = asyncio.run(run())
    assert len(result) == 1 and result[0].type == 'error'
    assert 'overloaded' in result[0].data['error']


def test_factory_format_is_independent_of_identity_and_uses_shared_credentials(settings, monkeypatch):
    import cira.agent.provider as providers
    monkeypatch.setattr(providers, 'resolve_api_key', lambda value: 'resolved-private-key')
    settings.provider, settings.api_format = 'custom', 'anthropic-messages'
    settings.base_url = 'https://gateway.example/v1'
    provider = create_provider(settings)
    assert isinstance(provider, AnthropicMessagesProvider) and provider.key == 'resolved-private-key'
    assert provider.url == 'https://gateway.example/v1/messages'
    settings.provider, settings.base_url, settings.api_format = 'deepseek-official', None, 'openai-responses'
    assert create_provider(settings).url == 'https://api.deepseek.com/responses'
    settings.provider, settings.api_format = 'openai', None
    assert isinstance(create_provider(settings), OpenAIResponsesProvider)
    settings.api_format = 'chat-completions'
    assert isinstance(create_provider(settings), OpenAICompatibleProvider)
    settings.api_enabled = False
    with pytest.raises(RuntimeError, match='disabled'):
        create_provider(settings)


def test_responses_contradictory_terminal_keeps_usage_and_frozen_call(settings):
    import copy
    events = responses_events()
    events[-1] = copy.deepcopy(events[-1])
    events[-1]['response']['output'][2]['arguments'] = '{"changed":true}'

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(200, stream=EventStream(events)))) as client:
            return [e async for e in create_provider(settings, client).stream(HISTORY, TOOLS, max_tokens=100)]
    result = asyncio.run(run())
    assert result[-1].reply.finish_reason == 'invalid_final_response'
    assert result[-1].reply.usage.total == 19
    assert next(e.tool_call for e in result if e.type == 'tool_call_complete').arguments == '{"case":"a"}'


def test_responses_refusal_is_visible_but_not_success(settings):
    events = [
        {'type': 'response.refusal.delta', 'item_id': 'msg-1', 'output_index': 0, 'content_index': 0, 'delta': 'Unable to help.'},
        {'type': 'response.completed', 'response': {'status': 'completed', 'output': [
            {'type': 'message', 'content': [{'type': 'refusal', 'refusal': 'Unable to help.'}]}],
            'usage': {'input_tokens': 2, 'output_tokens': 3}}},
    ]

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(200, stream=EventStream(events)))) as client:
            return [e async for e in create_provider(settings, client).stream(HISTORY, TOOLS, max_tokens=100)]
    result = asyncio.run(run())
    assert result[0].type == 'text_delta' and result[0].delta == 'Unable to help.'
    assert result[-1].reply.message.text == 'Unable to help.'
    assert result[-1].reply.finish_reason == 'content_filter'
