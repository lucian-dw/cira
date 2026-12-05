"""OpenAI-compatible Chat Completions transport, implemented with httpx.

DeepSeek endpoint/tool/streaming contract checked against official API docs
2026-10-24: https://api-docs.deepseek.com/api/create-chat-completion/
Non-thinking mode avoids persisting hidden reasoning or fabricating continuation.
"""
import asyncio
import json
import uuid
from contextlib import asynccontextmanager
from urllib.parse import urlsplit


from ..connections import resolve_api_key
from ..errors import ModelRequestError, error_info
from .messages import Message, ModelReply, StreamEvent, ToolCall, Usage
from .usage import usage_from
from .session import encode


async def legacy_events(provider, messages, tools, *, max_tokens):
    """Adapt complete-only providers without inventing early completion signals."""
    queue = asyncio.Queue()
    previous = ''

    def on_text(text):
        nonlocal previous
        if not text.startswith(previous):
            raise ValueError('Legacy text callback must append cumulative text')
        delta, previous = text[len(previous):], text
        if delta:
            queue.put_nowait(StreamEvent('text_delta', delta=delta))

    async def collect():
        try:
            reply = await provider.complete(messages, tools, max_tokens=max_tokens, on_text=on_text)
            if reply.message.text != previous:
                on_text(reply.message.text)
            if reply.finish_reason in {'stop', 'tool_calls'}:
                for index, call in enumerate(reply.message.tool_calls):
                    queue.put_nowait(StreamEvent('tool_call_complete', index=index, tool_call=call))
            queue.put_nowait(StreamEvent('response_complete', reply=reply))
        except Exception as exc:
            queue.put_nowait(StreamEvent('error', data={'error': f'{type(exc).__name__}: {str(exc)[:1000]}'}))
        finally:
            queue.put_nowait(None)

    task = asyncio.create_task(collect())
    try:
        while (event := await queue.get()) is not None:
            yield event
        await task
    finally:
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def provider_events(provider, messages, tools, *, max_tokens):
    iterator = provider.stream(messages, tools, max_tokens=max_tokens) if callable(getattr(provider, 'stream', None)) else legacy_events(provider, messages, tools, max_tokens=max_tokens)
    try:
        async for event in iterator:
            if not isinstance(event, StreamEvent):
                raise TypeError('Provider stream must yield StreamEvent values')
            yield event
    finally:
        if callable(getattr(iterator, 'aclose', None)):
            await iterator.aclose()


def wire_message(message):
    value = {'role': message.role, 'content': message.text}
    if message.images:
        value['content'] = [{'type':'text','text':message.text}, *[{'type':'image_url','image_url':{'url':image['data_url']}} for image in message.images]]
    if message.tool_call_id:
        value['tool_call_id'] = message.tool_call_id
    if message.tool_calls:
        value['tool_calls'] = [{'id': c.id, 'type': 'function', 'function': {'name': c.name, 'arguments': encode(c.arguments) if isinstance(c.arguments, dict) else c.arguments}} for c in message.tool_calls]
    return value


async def sse_events(response):
    """Read SSE frames, including multiline JSON data."""
    data, event = [], None
    async for line in response.aiter_lines():
        if not line:
            if data:
                raw = '\n'.join(data)
                if raw == '[DONE]':
                    return
                value = json.loads(raw)
                if not isinstance(value, dict):
                    raise ValueError('Provider SSE data must be an object')
                if event:
                    value.setdefault('type', event)
                yield value
            data, event = [], None
        elif line.startswith('data:'):
            data.append(line[5:].lstrip(' '))
        elif line.startswith('event:'):
            event = line[6:].strip()
    if data:
        raise ValueError('Provider stream ended with an incomplete SSE frame')


class HTTPProvider:
    endpoint = ''

    def __init__(self, settings, *, client=None, api_key=None):
        if not settings.api_enabled:
            raise RuntimeError('Model API is disabled; enable api_enabled only with authorization')
        key = api_key or resolve_api_key(settings)
        if not key:
            raise RuntimeError(f'Missing {settings.api_key_env}; no API request was made')
        self.provider, self.model = settings.provider, settings.model
        default_base = {'openai': 'https://api.openai.com/v1', 'anthropic': 'https://api.anthropic.com/v1', 'google': 'https://generativelanguage.googleapis.com/v1beta'}.get(settings.provider, '')
        if settings.provider.startswith('deepseek'):
            default_base = 'https://api.deepseek.com'
        self.base_url = (settings.base_url or default_base).rstrip('/')
        if not self.base_url:
            raise ValueError('Configure an API base URL')
        for endpoint in ('/messages', '/responses', '/chat/completions', '/interactions'):
            if self.base_url.endswith(endpoint) and endpoint != self.endpoint:
                raise ValueError('API endpoint does not match the selected API format')
        self.url = self.base_url if self.base_url.endswith(self.endpoint) else self.base_url + self.endpoint
        self.key, self.client = key, client
        self.timeout = settings.model_request_timeout_seconds
        self.cache_ttl = settings.prompt_cache_ttl
        self.reasoning_effort = settings.model_reasoning_effort
        self.native_schema = self.api_format == 'openai-responses' and self.provider.startswith('deepseek')
        self.on_payload = None
        self.last_receipt = None
        self.scope = {'provider': self.provider, 'model': self.model, 'url': self.url,
                      'reasoning_effort': self.reasoning_effort,
                      'profile_id': settings.api_profile_id, 'profile_revision': settings.api_profile_revision,
                      'api_key_env': settings.api_key_env}

    @asynccontextmanager
    async def transport(self):
        if self.client is not None:
            yield self.client
        else:
            from .client_pool import ClientPool
            async with ClientPool.current().connection(self.base_url, self.key, self.scope['profile_id']) as client:
                yield client

    def cache_options(self, payload):
        if getattr(self, 'session_id', None) and urlsplit(self.url).hostname == 'api.openai.com':
            payload['prompt_cache_key'] = f"inv_{self.session_id}_{getattr(self, 'request_role', 'main')}"

    def reply_limit(self, capabilities, room):
        maximum = capabilities.get('max_output')
        if maximum:
            return min(maximum, room)
        # Messages requires a number even when a gateway has no capability profile.
        if self.api_format == 'anthropic-messages':
            return room
        return None

    def headers(self):
        headers = {'Authorization': f'Bearer {self.key}'}
        if getattr(self, 'session_id', None):
            headers['X-Session-ID'] = f"{self.session_id}_{getattr(self, 'request_role', 'main')}"
        return headers

    async def complete(self, messages, tools, *, max_tokens, on_text=None):
        content, reply = '', None
        async for event in self.stream(messages, tools, max_tokens=max_tokens):
            if event.type == 'text_delta':
                content += event.delta
                if on_text:
                    on_text(content)
            elif event.type == 'response_complete':
                reply = event.reply
            elif event.type == 'error':
                if event.data.get('diagnostic'):
                    raise ModelRequestError(event.data['diagnostic'])
                raise ValueError(event.data.get('error', 'Provider stream failed'))
        if reply is None:
            raise ValueError('Model stream ended without response_complete')
        return reply

    async def check_response(self, response):
        import time
        self.last_receipt = {'status':response.status_code,'http_version':response.http_version,'request_id':response.headers.get('x-request-id') or response.headers.get('request-id') or response.headers.get('x-ds-trace-id'),
                             'endpoint':self.url,'received_at':time.time()}
        if response.is_error:
            await response.aread()  # Streaming HTTP errors otherwise hide the body.
            response.raise_for_status()

    def error_data(self, exc):
        diagnostic = error_info(exc, provider=self.provider, model=self.model, url=self.url, secret=self.key)
        return {'error': diagnostic['detail'], 'diagnostic': diagnostic}

    def upstream_error(self, error, *, request_id=None):
        error = error if isinstance(error, dict) else {'message': str(error)}
        return ModelRequestError(error_info(ValueError(str(error)), provider=self.provider, model=self.model,
                                            url=self.url, secret=self.key, upstream=error, request_id=request_id))


class OpenAICompatibleProvider(HTTPProvider):
    """Chat Completions wire format, including DeepSeek non-thinking mode."""
    endpoint = '/chat/completions'
    api_format = 'chat-completions'

    async def stream(self, messages, tools, *, max_tokens):
        token_field = 'max_completion_tokens' if self.provider == 'openai' else 'max_tokens'
        payload = {'model': self.model, 'messages': [wire_message(m) for m in messages], 'stream': True, 'stream_options': {'include_usage': True}}
        if max_tokens is not None:
            payload[token_field] = max_tokens
        if tools:
            # The registry owns stable ordering; new schemas append to its prefix.
            payload['tools'] = list(tools)
        if self.provider.startswith('deepseek'):
            payload['thinking'] = {'type': 'disabled'}
        self.cache_options(payload)
        if self.on_payload: self.on_payload(payload)
        content, calls, finish, usage, actual = '', {}, None, Usage(), self.model
        self.last_partial_usage = None
        try:
            async with self.transport() as client:
                async with client.stream('POST', self.url, json=payload, headers=self.headers(), timeout=self.timeout) as response:
                    await self.check_response(response)
                    async for chunk in sse_events(response):
                        if chunk.get('error'):
                            raise self.upstream_error(chunk['error'], request_id=response.headers.get('x-request-id'))
                        actual = chunk.get('model') or actual
                        if chunk.get('usage'):
                            u = chunk['usage']
                            self.last_partial_usage = dict(u)
                            usage = usage_from(u, 'chat-completions')
                        choices = chunk.get('choices', [])
                        if not choices:
                            continue
                        choice = choices[0]
                        delta = choice.get('delta') or {}
                        if finish and (delta.get('content') or delta.get('tool_calls')):
                            raise ValueError('Model changed a response after its finish reason')
                        if delta.get('content'):
                            content += delta['content']
                            yield StreamEvent('text_delta', delta=delta['content'])
                        for part in delta.get('tool_calls', []):
                            if part['index'] not in calls and calls and part['index'] < max(calls):
                                raise ValueError('Provider reordered tool indexes')
                            item = calls.setdefault(part['index'], {'id': '', 'name': '', 'arguments': ''})
                            if part.get('id'):
                                item['id'] = part['id']
                            function = part.get('function') or {}
                            item['name'] += function.get('name') or ''
                            item['arguments'] += function.get('arguments') or ''
                            yield StreamEvent('tool_arguments_delta', delta=function.get('arguments') or '', index=list(calls).index(part['index']), call_id=item['id'] or None, name=item['name'] or None)
                        if finish and choice.get('finish_reason') not in {None, finish}:
                            raise ValueError('Model changed its finish reason')
                        if choice.get('finish_reason') and not finish:
                            finish = choice['finish_reason']
                            if finish in {'stop', 'tool_calls'}:
                                # Chat Completions supplies no per-call completion signal.
                                # A syntactically complete JSON prefix is insufficient.
                                for index, wire_index in enumerate(sorted(calls)):
                                    call = ToolCall(**calls[wire_index])
                                    if not call.id or not call.name:
                                        raise ValueError('Model returned an incomplete tool call')
                                    yield StreamEvent('tool_call_complete', index=index, tool_call=call)
                if not finish:
                    raise ValueError('Model stream ended without a finish reason; partial tools were not executed')
                ordered = [ToolCall(**calls[i]) for i in sorted(calls)]
                if finish in {'stop', 'tool_calls'} and any(not call.id or not call.name for call in ordered):
                    raise ValueError('Model returned an incomplete tool call')
                yield StreamEvent('response_complete', reply=ModelReply(Message('assistant', content, ordered), usage, finish, actual))
        except Exception as exc:
            yield StreamEvent('error', data=self.error_data(exc))


def create_provider(settings, client=None, *, api_key=None):
    """Select the wire protocol separately from the provider/account identity."""
    from .provider_native import AnthropicMessagesProvider, OpenAIResponsesProvider
    from .provider_gemini import GeminiInteractionsProvider
    api_format = getattr(settings, 'api_format', None)
    if api_format is None:
        api_format = {'openai': 'openai-responses', 'anthropic': 'anthropic-messages', 'google': 'gemini-interactions'}.get(settings.provider, 'chat-completions')
    providers = {'chat-completions': OpenAICompatibleProvider,
                 'openai-responses': OpenAIResponsesProvider,
                 'anthropic-messages': AnthropicMessagesProvider,
                 'gemini-interactions': GeminiInteractionsProvider}
    if api_format not in providers:
        raise ValueError(f'Unsupported API format: {api_format}')
    return providers[api_format](settings, client=client, api_key=api_key)


class FakeProvider:
    """Deterministic two-step provider. Uses real tools; every reply is labelled."""
    provider, model = 'simulated', 'fake-tool-loop'

    def __init__(self, candidates=None, replies=None):
        self.candidates = candidates or []
        self.replies = list(replies) if replies is not None else None
        self.requests = []

    async def stream(self, messages, tools, *, max_tokens):
        async for event in legacy_events(self, messages, tools, max_tokens=max_tokens):
            yield event

    async def complete(self, messages, tools, *, max_tokens, on_text=None):
        self.requests.append((messages, tools, max_tokens))
        if self.replies is not None:
            reply = self.replies.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return reply
        if len(self.requests) == 1:
            return ModelReply(Message('assistant', 'Simulated model: inspecting current case and capabilities.', [ToolCall('call-' + uuid.uuid4().hex, 'inspect_case', {}), ToolCall('call-' + uuid.uuid4().hex, 'describe_algorithm', {})]), Usage(100, 80), 'tool_calls', self.model)
        latest_user = next((m.text for m in reversed(messages) if m.role == 'user'), '')
        if 'only JSON' in latest_user or '"plan"' in latest_user:
            text = json.dumps({'plan': ['模拟计划：检查公开案例与算法能力', '验证已批准参数并预留实验预算', '运行基线、比较验证候选并保留失败证据', '冻结候选后执行私有评价并生成证据报告'], 'candidates': self.candidates}, ensure_ascii=False)
        else:
            evidence = [json.loads(m.text).get('value', {}) for m in messages if m.role == 'tool' and m.text.startswith('{')]
            case = next((v for v in reversed(evidence) if isinstance(v, dict) and 'case_id' in v), {})
            algorithm = next((v for v in reversed(evidence) if isinstance(v, dict) and 'algorithm' in v), {})
            text = f"本地模拟演示：已通过研究工具读取当前案例 {case.get('case_id', '未知')} 和算法 {algorithm.get('algorithm', '未知')}。\n\n案例标记：{'模拟数据' if case.get('simulated') else '公开案例元数据'}。你可以查看研究状态、已批准参数和实验结果；需要模型分析时，请配置并授权真实 API。此回复为固定演示文本，模型费用未产生。"
        if on_text:
            on_text(text)
        return ModelReply(Message('assistant', text), Usage(200, 100), 'stop', self.model)
