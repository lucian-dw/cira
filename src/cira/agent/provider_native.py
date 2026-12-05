"""Native transports with exact, non-visible reasoning/continuation replay."""
from copy import deepcopy
import json


from .messages import Message, ModelReply, StreamEvent, ToolCall, Usage
from .usage import usage_from
from .provider import HTTPProvider, sse_events
from .session import encode


def _arguments(value):
    return encode(value) if isinstance(value, dict) else value


def _functions(tools):
    # Preserve the registry's core and append-only loaded-tool order.
    for tool in tools:
        if tool.get('type') != 'function':
            raise ValueError('Only function tools are supported')
        yield tool['function']


def anthropic_tools(functions):
    return [{'name': f['name'], 'description': f.get('description', ''),
             'input_schema': f['parameters']} for f in functions]


def responses_tools(functions):
    # Responses otherwise makes optional tool parameters required in strict mode.
    return [{'type': 'function', 'name': f['name'], 'description': f.get('description', ''),
             'parameters': f['parameters'], 'strict': f.get('strict', False)} for f in functions]


class _Calls:
    """Map protocol indexes to dense tool indexes; freeze snapshots at completion."""
    def __init__(self):
        self.items, self.completed = {}, {}

    def add(self, wire_index, call_id, name, arguments=''):
        if wire_index in self.items or (self.items and wire_index < max(self.items)):
            raise ValueError('Provider repeated or reordered a tool index')
        if not call_id or not name or any(c['id'] == call_id for c in self.items.values()):
            raise ValueError('Provider returned missing or duplicate tool identity')
        self.items[wire_index] = {'id': call_id, 'name': name, 'arguments': arguments}

    def index(self, wire_index):
        return list(self.items).index(wire_index)

    def append(self, wire_index, delta):
        if wire_index in self.completed:
            raise ValueError('Provider changed a completed tool call')
        item = self.items[wire_index]
        item['arguments'] += delta
        return StreamEvent('tool_arguments_delta', delta=delta, index=self.index(wire_index), call_id=item['id'], name=item['name'])

    def finish(self, wire_index, *, arguments=None, call_id=None, name=None):
        item = dict(self.items[wire_index])
        if arguments is not None:
            item['arguments'] = arguments
        if call_id is not None:
            item['id'] = call_id
        if name is not None:
            item['name'] = name
        call = ToolCall(**item)
        if not isinstance(call.arguments, str):
            raise ValueError('Provider function arguments must be a JSON string')
        if wire_index in self.completed:
            if call != self.completed[wire_index]:
                raise ValueError('Provider changed a completed tool call')
            return None
        if call.id != self.items[wire_index]['id'] or call.name != self.items[wire_index]['name']:
            raise ValueError('Provider changed a tool identity')
        self.items[wire_index] = item
        self.completed[wire_index] = call
        return StreamEvent('tool_call_complete', index=self.index(wire_index), tool_call=call)

    def all(self):
        return [ToolCall(**item) for item in self.items.values()]


def anthropic_messages(messages):
    system, result = [], []
    for message in messages:
        if message.role == 'system':
            system.append(message.text)
            continue
        if message.role == 'assistant' and message.provider_data.get('format') == 'anthropic-messages':
            role, blocks = 'assistant', deepcopy(message.provider_data['items'])
        elif message.role == 'tool':
            if not message.tool_call_id:
                raise ValueError('Tool result is missing its call ID')
            role, blocks = 'user', [{'type': 'tool_result', 'tool_use_id': message.tool_call_id, 'content': message.text}]
        elif message.role in {'user', 'assistant'}:
            role, blocks = message.role, []
            if message.text:
                blocks.append({'type': 'text', 'text': message.text})
            for image in message.images:
                header,data=image['data_url'].split(',',1)
                blocks.append({'type':'image','source':{'type':'base64','media_type':header[5:].split(';')[0],'data':data}})
            for call in message.tool_calls:
                arguments = json.loads(call.arguments) if isinstance(call.arguments, str) else call.arguments
                if not isinstance(arguments, dict):
                    raise ValueError('Anthropic tool input must be an object')
                blocks.append({'type': 'tool_use', 'id': call.id, 'name': call.name, 'input': arguments})
        else:
            raise ValueError(f'Unsupported message role: {message.role}')
        # Adjacent tool results must share the user message directly after tool_use.
        if result and result[-1]['role'] == role:
            result[-1]['content'].extend(blocks)
        else:
            result.append({'role': role, 'content': blocks})
    return '\n\n'.join(system), result


class AnthropicMessagesProvider(HTTPProvider):
    endpoint = '/messages'
    api_format = 'anthropic-messages'

    async def stream(self, messages, tools, *, max_tokens):
        content, calls, blocks, stopped = '', _Calls(), {}, set()
        native_blocks = {}
        usage_values, actual, finish, started, terminal = {}, self.model, None, False, False
        self.last_partial_usage = None
        try:
            async with self.transport() as client:
                system, history = anthropic_messages(messages)
                payload = {'model': self.model, 'messages': history, 'max_tokens': max_tokens, 'stream': True}
                if system:
                    payload['system'] = system
                if tools:
                    payload['tools'] = anthropic_tools(_functions(tools))
                if self.cache_ttl != 'off':
                    marker = {'type':'ephemeral', 'ttl':self.cache_ttl}
                    if system:
                        payload['system'] = [{'type':'text', 'text':m.text} for m in messages if m.role == 'system']
                        payload['system'][0]['cache_control'] = marker
                    if tools:
                        payload['tools'][-1]['cache_control'] = marker
                    if history:
                        block = next((b for message in reversed(history)
                                      for b in reversed(message['content'])
                                      if b['type'] not in {'thinking','redacted_thinking'}), None)
                        if block:
                            block['cache_control'] = marker
                headers = {'x-api-key': self.key, 'anthropic-version': '2023-06-01'}
                if self.on_payload: self.on_payload(payload)
                async with client.stream('POST', self.url, json=payload, headers=headers, timeout=self.timeout) as response:
                    await self.check_response(response)
                    async for chunk in sse_events(response):
                        kind = chunk.get('type')
                        if kind == 'error':
                            raise self.upstream_error(chunk.get('error', {}), request_id=response.headers.get('request-id'))
                        if kind == 'message_start':
                            if started:
                                raise ValueError('Anthropic repeated message_start')
                            started = True
                            actual = chunk['message'].get('model') or actual
                            start_usage = chunk['message'].get('usage') or {}
                            usage_values.update(start_usage)
                            # Initial message_start output_tokens is not final; retain only confirmed input/cache fields.
                            partial = {k: v for k, v in start_usage.items() if k != 'output_tokens'}
                            if partial:
                                self.last_partial_usage = partial
                        elif kind == 'content_block_start':
                            index, block = chunk['index'], chunk['content_block']
                            if index in blocks or not started:
                                raise ValueError('Invalid Anthropic content block start')
                            blocks[index] = block['type']
                            native_blocks[index] = deepcopy(block)
                            if block['type'] == 'tool_use':
                                calls.add(index, block['id'], block['name'])
                                # Streaming input normally starts as {}; use it for no-argument calls.
                                if block.get('input'):
                                    calls.items[index]['arguments'] = _arguments(block['input'])
                            elif block['type'] == 'text' and block.get('text'):
                                content += block['text']
                                yield StreamEvent('text_delta', delta=block['text'])
                        elif kind == 'content_block_delta':
                            index, delta = chunk['index'], chunk['delta']
                            if index not in blocks or index in stopped:
                                raise ValueError('Anthropic changed an absent or completed content block')
                            if delta['type'] == 'text_delta' and blocks[index] == 'text':
                                native_blocks[index]['text'] += delta['text']
                                content += delta['text']
                                yield StreamEvent('text_delta', delta=delta['text'])
                            elif delta['type'] == 'input_json_delta' and blocks[index] == 'tool_use':
                                yield calls.append(index, delta['partial_json'])
                            elif delta['type'] in {'thinking_delta', 'signature_delta'}:
                                field = 'thinking' if delta['type'] == 'thinking_delta' else 'signature'
                                native_blocks[index][field] = native_blocks[index].get(field, '') + delta[field]
                        elif kind == 'content_block_stop':
                            index = chunk['index']
                            if index not in blocks or index in stopped:
                                raise ValueError('Invalid Anthropic content block stop')
                            stopped.add(index)
                            if index in calls.items:
                                event = calls.finish(index, arguments=calls.items[index]['arguments'] or '{}')
                                native_blocks[index]['input'] = json.loads(calls.items[index]['arguments'])
                                if event:
                                    yield event
                        elif kind == 'message_delta':
                            stop = chunk.get('delta', {}).get('stop_reason')
                            if finish and stop not in {None, finish}:
                                raise ValueError('Anthropic changed its stop reason')
                            finish = stop or finish
                            delta_usage = chunk.get('usage') or {}
                            usage_values.update(delta_usage)
                            confirmed = {k: v for k, v in delta_usage.items() if k != 'output_tokens'}
                            if confirmed:
                                self.last_partial_usage = {**(self.last_partial_usage or {}), **confirmed}
                        elif kind == 'message_stop':
                            terminal = True
                            break
                if not terminal or not started or not finish:
                    raise ValueError('Anthropic stream ended without a complete message')
                normalized = {'end_turn': 'stop', 'stop_sequence': 'stop', 'tool_use': 'tool_calls', 'max_tokens': 'length', 'refusal': 'content_filter'}.get(finish, finish)
                if normalized in {'stop', 'tool_calls'} and (set(blocks) != stopped or (bool(calls.items) != (normalized == 'tool_calls'))):
                    normalized = 'invalid_tool_response'
                # Anthropic input_tokens excludes cache reads/writes; retain total input use.
                input_tokens = usage_values.get('input_tokens')
                if input_tokens is not None:
                    input_tokens += (usage_values.get('cache_creation_input_tokens') or 0) + (usage_values.get('cache_read_input_tokens') or 0)
                usage = usage_from(usage_values, self.api_format)
                data = {'format': self.api_format, 'items': list(native_blocks.values())}
                yield StreamEvent('response_complete', reply=ModelReply(Message('assistant', content, calls.all(), provider_data=data), usage, normalized, actual))
        except Exception as exc:
            yield StreamEvent('error', data=self.error_data(exc))


def responses_input(messages):
    result = []
    for message in messages:
        if message.role == 'assistant' and message.provider_data.get('format') == 'openai-responses':
            result.extend(deepcopy(message.provider_data['items']))
            continue
        if message.role == 'tool':
            if not message.tool_call_id:
                raise ValueError('Tool result is missing its call ID')
            result.append({'type': 'function_call_output', 'call_id': message.tool_call_id, 'output': message.text})
            continue
        if message.role not in {'system', 'user', 'assistant'}:
            raise ValueError(f'Unsupported message role: {message.role}')
        if message.images:
            result.append({'role':message.role,'content':[{'type':'input_text','text':message.text},
                *[{'type':'input_image','image_url':image['data_url']} for image in message.images]]})
        elif message.text:
            result.append({'role': message.role, 'content': message.text})
        for call in message.tool_calls:
            result.append({'type': 'function_call', 'call_id': call.id, 'name': call.name, 'arguments': _arguments(call.arguments)})
    return result


class OpenAIResponsesProvider(HTTPProvider):
    endpoint = '/responses'
    api_format = 'openai-responses'

    async def stream(self, messages, tools, *, max_tokens):
        content, calls, item_ids, actual, terminal = '', _Calls(), {}, self.model, None
        self.last_partial_usage = None
        try:
            async with self.transport() as client:
                payload = {'model': self.model, 'input': responses_input(messages), 'stream': True, 'store': False}
                if max_tokens is not None:
                    payload['max_output_tokens'] = max_tokens
                # Also supported by earlier Responses versions; newer stateless
                # responses return encrypted_content without an explicit include.
                payload['include'] = ['reasoning.encrypted_content']
                if self.provider.startswith('deepseek'):
                    payload['reasoning'] = {'effort': self.reasoning_effort or 'none'}
                elif self.reasoning_effort:
                    payload['reasoning'] = {'effort': self.reasoning_effort}
                if self.native_schema and getattr(self, 'output_schema', None):
                    payload['text'] = {'format': {'type': 'json_schema', 'name': 'research_decision',
                                                'schema': self.output_schema}}
                if tools:
                    payload['tools'] = responses_tools(_functions(tools))
                self.cache_options(payload)
                if self.on_payload: self.on_payload(payload)
                async with client.stream('POST', self.url, json=payload, headers=self.headers(), timeout=self.timeout) as response:
                    await self.check_response(response)
                    async for chunk in sse_events(response):
                        kind = chunk.get('type')
                        if kind == 'error':
                            raise self.upstream_error(chunk.get('error') or chunk, request_id=response.headers.get('x-request-id'))
                        if kind in {'response.created', 'response.in_progress'}:
                            resp = chunk.get('response') or {}
                            actual = resp.get('model') or actual
                            if resp.get('usage'):
                                partial = {k: v for k, v in resp['usage'].items() if k not in {'output_tokens', 'total_tokens'}}
                                if partial:
                                    self.last_partial_usage = partial
                        elif kind in {'response.output_text.delta', 'response.refusal.delta'}:
                            content += chunk['delta']
                            yield StreamEvent('text_delta', delta=chunk['delta'])
                        elif kind == 'response.output_item.added' and chunk['item']['type'] == 'function_call':
                            index, item = chunk['output_index'], chunk['item']
                            calls.add(index, item['call_id'], item['name'], item.get('arguments', ''))
                            item_ids[index] = item['id']
                        elif kind in {'response.function_call_arguments.delta', 'response.function_call_arguments.done'}:
                            index = chunk['output_index']
                            if item_ids.get(index) != chunk['item_id']:
                                raise ValueError('Responses event references an unknown function item')
                            if kind.endswith('.delta'):
                                yield calls.append(index, chunk['delta'])
                            else:
                                event = calls.finish(index, arguments=chunk['arguments'])
                                if event:
                                    yield event
                        elif kind == 'response.output_item.done' and chunk['item']['type'] == 'function_call':
                            index, item = chunk['output_index'], chunk['item']
                            if index not in calls.items:
                                calls.add(index, item['call_id'], item['name'])
                                item_ids[index] = item['id']
                            if item_ids[index] != item['id']:
                                raise ValueError('Responses changed a function item ID')
                            if item.get('status') not in {None, 'completed'}:
                                continue
                            event = calls.finish(index, arguments=item['arguments'], call_id=item['call_id'], name=item['name'])
                            if event:
                                yield event
                        elif kind in {'response.completed', 'response.incomplete', 'response.failed'}:
                            terminal = chunk
                            break
                        # Native reasoning items come from the completed output;
                        # they never become text deltas or visible transcript content.
                if terminal is None:
                    raise ValueError('Responses stream ended without a terminal response')
                final = terminal['response']
                self.last_receipt['response_id'] = final.get('id')
                actual = final.get('model') or actual
                u = final.get('usage') or {}
                usage = usage_from(u, self.api_format)
                if final.get('error'):
                    # Settle any authoritative usage before surfacing a failed stream.
                    yield StreamEvent('response_complete', reply=ModelReply(Message('assistant', content), usage, 'failed', actual))
                    raise self.upstream_error(final['error'], request_id=response.headers.get('x-request-id'))
                final_calls, final_text, refusal, incomplete_item = [], '', False, False
                for item in final.get('output', []):
                    if item['type'] == 'function_call':
                        final_calls.append(ToolCall(item['call_id'], item['name'], item['arguments']))
                        incomplete_item |= item.get('status') not in {None, 'completed'}
                    elif item['type'] == 'message':
                        incomplete_item |= item.get('status') not in {None, 'completed'}
                        for part in item.get('content', []):
                            if part['type'] == 'output_text':
                                final_text += part['text']
                            elif part['type'] == 'refusal':
                                refusal = True
                                final_text += part.get('refusal', '')
                status = terminal['type'].removeprefix('response.')
                finish = ('tool_calls' if final_calls else 'stop') if status == 'completed' else status
                if status == 'incomplete':
                    reason = (final.get('incomplete_details') or {}).get('reason')
                    finish = 'length' if reason == 'max_output_tokens' else reason or 'incomplete'
                if refusal:
                    finish = 'content_filter'
                # Keep authoritative usage even for a contradictory terminal snapshot;
                # an invalid finish prevents the engine from dispatching pending writes.
                if finish in {'stop', 'tool_calls'} and (incomplete_item or final.get('status') != status or final_text != content or final_calls != calls.all()):
                    finish = 'invalid_final_response'
                data = {'format': self.api_format, 'items': deepcopy(final.get('output', []))}
                yield StreamEvent('response_complete', reply=ModelReply(Message('assistant', final_text, final_calls, provider_data=data), usage, finish, actual))
        except Exception as exc:
            yield StreamEvent('error', data=self.error_data(exc))
