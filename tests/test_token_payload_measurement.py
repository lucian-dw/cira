"""Token estimates follow emitted protocol content, never change native replay."""
from copy import deepcopy
import json

import pytest

from cira.agent.messages import Message, ToolCall, Usage
from cira.agent.session import SessionStore
from cira.agent.token_meter import TokenMeter, measurement_payload


FORMATS = ['openai-responses', 'anthropic-messages', 'gemini-interactions']


def native_message(protocol):
    text = 'Visible research evidence. ' * 180
    opaque = 'opaque-signed-state-' * 40
    items = {
        'openai-responses': [{'type': 'reasoning', 'id': 'r', 'encrypted_content': opaque},
                             {'type': 'message', 'role': 'assistant', 'content': [{'type': 'output_text', 'text': text}]}],
        'anthropic-messages': [{'type': 'thinking', 'thinking': 'private', 'signature': opaque},
                               {'type': 'text', 'text': text}],
        'gemini-interactions': [{'type': 'thought', 'signature': opaque},
                                {'type': 'model_output', 'content': [{'type': 'text', 'text': text}]}],
    }
    return Message('assistant', text, provider_data={'format': protocol, 'items': items[protocol]})


@pytest.mark.parametrize('protocol', FORMATS)
def test_matching_native_payload_is_counted_once_and_opaque_is_preserved(protocol):
    message = native_message(protocol)
    before = deepcopy(message)
    logical = TokenMeter().measure([message], [])
    wire = TokenMeter(protocol=protocol).measure([message], [])
    payload, _, images = measurement_payload([message], [], protocol)
    serialized = json.dumps(payload)
    assert serialized.count(message.text) == 1
    assert 'opaque-signed-state-' in serialized
    assert wire['components']['messages'] < logical['components']['messages'] * .65
    assert wire['payload_basis'] == 'canonical_transport'
    assert wire['exact_provider_tokens'] is False
    assert images == 0 and message == before


@pytest.mark.parametrize('protocol', FORMATS)
def test_mismatched_replay_is_not_counted_as_sent_native_state(protocol):
    message = native_message(protocol)
    visible = Message('assistant', message.text)
    other = next(p for p in FORMATS if p != protocol)
    assert TokenMeter(protocol=other).measure([message], []) == TokenMeter(protocol=other).measure([visible], [])
    # Without an identified wire format, retaining all opaque data is safer.
    assert TokenMeter().measure([message], [])['total'] > TokenMeter().measure([visible], [])['total']


@pytest.mark.parametrize('protocol', [None, 'chat-completions', *FORMATS])
def test_images_have_separate_budget_without_encoding_base64(protocol):
    image = {'type': 'image', 'data_url': 'data:image/png;base64,' + 'A' * 1000000, 'token_budget': 1357}
    message = Message('user', 'inspect', images=[image])
    before = deepcopy(message)
    seen = []

    class RecordingTokenizer:
        def encode(self, text):
            seen.append(text)
            return text.encode('utf-8')

    measured = TokenMeter(RecordingTokenizer(), protocol=protocol).measure([message], [])
    assert measured['components']['images'] == 1357
    assert measured['components']['messages'] < 600
    assert all('A' * 1000 not in value for value in seen)
    assert message == before


def test_native_images_are_budgeted_but_opaque_base64_is_not_stripped():
    message = Message('assistant', 'not emitted', provider_data={
        'format': 'openai-responses', 'items': [
            {'type': 'reasoning', 'encrypted_content': 'OPAQUE-' * 1000},
            {'role': 'assistant', 'content': [{'type': 'input_image', 'image_url': 'data:image/png;base64,' + 'A' * 1000000}]}]})
    payload, _, images = measurement_payload([message], [], 'openai-responses')
    text = json.dumps(payload)
    assert images == 2048 and 'A' * 1000 not in text
    assert 'OPAQUE-' * 1000 in text and 'not emitted' not in text


def test_ignored_visible_images_do_not_add_budget_to_native_replay():
    message = native_message('openai-responses')
    baseline = TokenMeter(protocol='openai-responses').measure([message], [])
    message.images = [{'type': 'image', 'data_url': 'data:image/png;base64,eA==', 'token_budget': 9000}]
    assert TokenMeter(protocol='openai-responses').measure([message], []) == baseline


@pytest.mark.parametrize('protocol', [None, 'chat-completions', *FORMATS])
def test_image_shaped_tool_arguments_are_not_mistaken_for_image_inputs(protocol):
    arguments = {'type': 'image', 'data': 'semantic-data-' * 100, 'source': 'scientific-config'}
    message = Message('assistant', tool_calls=[ToolCall('call', 'prepare', arguments)])
    payload, _, images = measurement_payload([message], [], protocol)
    assert images == 0 and 'semantic-data-' * 100 in json.dumps(payload)


def test_protocol_and_measurement_version_isolate_calibration(tmp_path):
    store = SessionStore(tmp_path)
    messages = [Message('user', 'A relevant research observation. ' * 100)]
    meter = TokenMeter(sessions=store, provider='openai', model='fixture', protocol='openai-responses')
    measured = meter.measure(messages, [])
    # Old rows may share account/model/role; their logical accounting basis is
    # not comparable to the new canonical wire basis.
    old = {k: v for k, v in measured.items() if k not in {'protocol', 'measurement_version'}}
    for index in range(2):
        store.record_context('old-' + str(index), 's', old, meter.calibration(old, Usage(1, 1)))
    assert meter.measure(messages, [])['calibration_factor'] == 1
    for index in range(2):
        store.record_context('responses-' + str(index), 's', measured, meter.calibration(measured, Usage(measured['total'] // 4, 1)))
    assert .25 < meter.measure(messages, [])['calibration_factor'] < .30
    chat = TokenMeter(sessions=store, provider='openai', model='fixture', protocol='chat-completions')
    assert chat.measure(messages, [])['calibration_factor'] == 1


def test_protocol_tools_follow_native_shape_and_stable_order():
    tools = [{'type': 'function', 'function': {'name': name, 'description': 'tool', 'parameters': {'type': 'object'}}} for name in ['z', 'a']]
    del tools[0]['function']['description']
    tools[0]['function']['strict'] = True
    before = deepcopy(tools)
    _, responses, _ = measurement_payload([], tools, 'openai-responses')
    _, anthropic, _ = measurement_payload([], tools, 'anthropic-messages')
    _, gemini, _ = measurement_payload([], tools, 'gemini-interactions')
    assert [t['name'] for t in responses] == ['z', 'a']
    assert [t['name'] for t in anthropic] == ['z', 'a']
    assert [t['name'] for t in gemini] == ['z', 'a']
    assert responses[0]['strict'] is True and responses[1]['strict'] is False
    assert 'function' not in responses[0]
    assert 'input_schema' in anthropic[0] and 'parameters' not in anthropic[0]
    assert gemini[0]['type'] == 'function' and 'strict' not in gemini[0]
    assert all(native[0]['description'] == '' and native[1]['description'] == 'tool'
               for native in (responses, anthropic, gemini))
    assert 'strict' not in anthropic[0]
    # Cache annotations belong to a transport wrapper, never the registry or meter.
    anthropic[-1]['cache_control'] = {'type': 'ephemeral', 'ttl': '5m'}
    _, measured_again, _ = measurement_payload([], tools, 'anthropic-messages')
    assert all('cache_control' not in tool for tool in measured_again)
    assert tools == before
