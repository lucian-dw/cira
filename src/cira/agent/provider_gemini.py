"""Gemini Interactions REST/SSE adapter (official step-based contract, 2026-10-31).

Stateless requests keep Harness context/compaction authoritative. Native thought
steps are opaque continuation data; only model_output text is shown to the user.
"""
from copy import deepcopy
import json


from .messages import Message, ModelReply, StreamEvent, ToolCall, Usage
from .usage import usage_from
from .provider import HTTPProvider, sse_events
from .provider_native import _Calls, _functions


def interactions_tools(functions):
    return [{'type': 'function', 'name': f['name'], 'description': f.get('description', ''),
             'parameters': f['parameters']} for f in functions]


def interactions_input(messages):
    system, steps, names = [], [], {}
    for message in messages:
        if message.role == 'system':
            system.append(message.text)
            continue
        names.update((call.id, call.name) for call in message.tool_calls)
        if message.role == 'assistant' and message.provider_data.get('format') == 'gemini-interactions':
            steps.extend(deepcopy(message.provider_data['items']))
        elif message.role == 'tool':
            if not message.tool_call_id:
                raise ValueError('Tool result is missing its call ID')
            step = {'type': 'function_result', 'call_id': message.tool_call_id,
                    'result': [{'type': 'text', 'text': message.text}]}
            if message.tool_call_id in names:
                step['name'] = names[message.tool_call_id]
            steps.append(step)
        elif message.role in {'user', 'assistant'}:
            content = [{'type': 'text', 'text': message.text}] if message.text else []
            for image in message.images:
                header, data = image['data_url'].split(',', 1)
                content.append({'type': 'image', 'mime_type': header[5:].split(';')[0], 'data': data})
            if content:
                steps.append({'type': 'user_input' if message.role == 'user' else 'model_output', 'content': content})
            for call in message.tool_calls:
                arguments = json.loads(call.arguments) if isinstance(call.arguments, str) else call.arguments
                steps.append({'type': 'function_call', 'id': call.id, 'name': call.name, 'arguments': arguments})
        else:
            raise ValueError(f'Unsupported message role: {message.role}')
    return '\n\n'.join(system), steps


def _text_delta(step, delta):
    content = step.setdefault('content', [])
    if content and content[-1]['type'] == 'text':
        content[-1]['text'] += delta
    else:
        content.append({'type': 'text', 'text': delta})


class GeminiInteractionsProvider(HTTPProvider):
    endpoint = '/interactions'
    api_format = 'gemini-interactions'

    async def stream(self, messages, tools, *, max_tokens):
        steps, stopped, calls = {}, set(), _Calls()
        content, terminal, actual = '', None, self.model
        self.last_partial_usage = None
        try:
            async with self.transport() as client:
                system, history = interactions_input(messages)
                payload = {'model': self.model, 'input': history, 'stream': True, 'store': False,
                           'generation_config': {'thinking_summaries': 'none'}}
                if max_tokens is not None:
                    payload['generation_config']['max_output_tokens'] = max_tokens
                if system:
                    payload['system_instruction'] = system
                if tools:
                    payload['tools'] = interactions_tools(_functions(tools))
                if self.on_payload: self.on_payload(payload)
                async with client.stream('POST', self.url, params={'alt': 'sse'}, json=payload,
                                         headers={'x-goog-api-key': self.key}, timeout=self.timeout) as response:
                    await self.check_response(response)
                    async for event in sse_events(response):
                        kind = event.get('event_type') or event.get('type')
                        if kind == 'error':
                            raise self.upstream_error(event.get('error', {}), request_id=response.headers.get('x-request-id'))
                        if kind == 'interaction.created':
                            interaction = event.get('interaction') or {}
                            actual = interaction.get('model') or actual
                            if interaction.get('usage'):
                                partial = {k: v for k, v in interaction['usage'].items() if k not in {'total_output_tokens', 'total_tokens', 'total_thought_tokens'}}
                                if partial:
                                    self.last_partial_usage = partial
                        elif kind == 'step.start':
                            index, step = event['index'], deepcopy(event['step'])
                            if index in steps or (steps and index < max(steps)):
                                raise ValueError('Gemini repeated or reordered a step')
                            steps[index] = step
                            if step['type'] == 'function_call':
                                initial = step.get('arguments')
                                calls.add(index, step['id'], step['name'], json.dumps(initial) if initial else '')
                            elif step['type'] == 'model_output':
                                for part in step.get('content', []):
                                    if part['type'] == 'text' and part.get('text'):
                                        content += part['text']
                                        yield StreamEvent('text_delta', delta=part['text'])
                            elif step['type'] != 'thought':
                                raise ValueError(f"Unsupported Gemini output step: {step['type']}")
                        elif kind == 'step.delta':
                            index, delta = event['index'], event['delta']
                            if index not in steps or index in stopped:
                                raise ValueError('Gemini changed an absent or completed step')
                            step = steps[index]
                            if delta['type'] == 'text' and step['type'] == 'model_output':
                                text = delta.get('text', '')
                                _text_delta(step, text)
                                content += text
                                yield StreamEvent('text_delta', delta=text)
                            elif delta['type'] == 'arguments_delta' and step['type'] == 'function_call':
                                yield calls.append(index, delta.get('arguments', ''))
                            elif delta['type'] == 'thought_signature' and step['type'] == 'thought':
                                step['signature'] = delta['signature']
                            elif delta['type'] == 'thought_summary' and step['type'] == 'thought':
                                step.setdefault('summary', []).append(deepcopy(delta['content']))
                            else:
                                raise ValueError(f"Unsupported Gemini step delta: {delta['type']}")
                        elif kind == 'step.stop':
                            index = event['index']
                            if index not in steps or index in stopped:
                                raise ValueError('Invalid Gemini step completion')
                            stopped.add(index)
                            if index in calls.items:
                                arguments = calls.items[index]['arguments'] or '{}'
                                parsed = json.loads(arguments)
                                if not isinstance(parsed, dict):
                                    raise ValueError('Gemini function arguments must be an object')
                                steps[index]['arguments'] = parsed
                                # A completed step is immutable. Only pure reads can
                                # run early; the existing engine gates side effects.
                                complete = calls.finish(index, arguments=arguments)
                                if complete:
                                    yield complete
                        elif kind == 'interaction.completed':
                            terminal = event['interaction']
                            break
                if terminal is None:
                    raise ValueError('Gemini stream ended without interaction.completed')
                status = terminal['status']
                finish = {'completed': 'stop', 'requires_action': 'tool_calls',
                          'incomplete': 'length', 'budget_exceeded': 'length'}.get(status, status)
                if finish in {'stop', 'tool_calls'} and (set(steps) != stopped or bool(calls.items) != (finish == 'tool_calls')):
                    finish = 'invalid_final_response'
                u = terminal.get('usage') or {}
                input_tokens = u.get('total_input_tokens')
                # Thought tokens are separately reported by Gemini, but consume budget.
                output_tokens = (u['total_output_tokens'] + u.get('total_thought_tokens', 0)
                                 if 'total_output_tokens' in u else None)
                if input_tokens is not None and 'total_tokens' in u:
                    output_tokens = u['total_tokens'] - input_tokens
                data = {'format': self.api_format, 'items': list(steps.values()), 'interaction_id': terminal.get('id')}
                message = Message('assistant', content, calls.all(), provider_data=data)
                yield StreamEvent('response_complete', reply=ModelReply(message, usage_from(u, self.api_format), finish, terminal.get('model') or actual))
        except Exception as exc:
            yield StreamEvent('error', data=self.error_data(exc))
