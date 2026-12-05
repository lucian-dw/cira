"""Protocol-shaped estimates, separate image budgets and scoped calibration.

This estimates provider input; neither JSON bytes nor a supplied text tokenizer
are a universal count of provider framing, image or opaque-reasoning tokens.
"""
from dataclasses import replace
import json


MEASUREMENT_VERSION = 'protocol-payload-v2'
PROTOCOLS = {'chat-completions', 'openai-responses', 'anthropic-messages', 'gemini-interactions'}


def _image_placeholders(messages):
    """Avoid materializing base64 in serializers while leaving replay untouched."""
    prepared, budgets = [], {}
    for message in messages:
        images = []
        for image in message.images:
            marker = 'irh-image-' + str(len(budgets))
            url = image['data_url']
            # Native image serializers split data URLs. Keep the original header
            # (and malformed-input validation), replacing only the large body.
            separator = url.find(',')
            placeholder = url[:separator + 1] + marker if separator >= 0 else url
            budget = image.get('token_budget', 2048)
            budgets[marker] = budgets[placeholder] = budget
            images.append({**image, 'data_url': placeholder})
        prepared.append(replace(message, images=images))
    return prepared, budgets


def _scrub_images(value, budgets):
    """Return only a measurement copy; never remove signed/opaque state."""
    if isinstance(value, list):
        values = [_scrub_images(v, budgets) for v in value]
        return [v for v, _ in values], sum(n for _, n in values)
    if not isinstance(value, dict):
        return value, 0
    if (value.get('type') in {'image', 'input_image', 'image_url'}
            and any(k in value for k in ('data', 'source', 'image_url', 'uri', 'file_id'))
            or 'data_url' in value):
        def budget(item):
            if isinstance(item, str):
                return budgets.get(item)
            if isinstance(item, dict):
                for child in item.values():
                    found = budget(child)
                    if found is not None:
                        return found
            return None
        tokens = budget(value)
        if tokens is None:
            tokens = value.get('token_budget', 2048)
        # Metadata remains counted, but image bytes/URLs do not masquerade as
        # text tokens. Native replay image blocks without a harness budget use
        # the same conservative configurable-image default as visible images.
        descriptor = {'type': value.get('type', 'image'), 'payload': '[image budgeted separately]'}
        for key in ('detail', 'mime_type', 'media_type'):
            if key in value:
                descriptor[key] = value[key]
        if isinstance(value.get('source'), dict) and 'media_type' in value['source']:
            descriptor['media_type'] = value['source']['media_type']
        return descriptor, tokens
    result, images = {}, 0
    for key, child in value.items():
        if key == 'arguments' or key == 'input' and value.get('type') == 'tool_use':
            # Tool JSON is data, not image content, even if it happens to contain
            # an object shaped like an image block.
            result[key] = child
            continue
        result[key], count = _scrub_images(child, budgets)
        images += count
    return result, images


def measurement_payload(messages, tools, protocol=None):
    """Use the transport's serializer, including its native-match decision."""
    messages, budgets = _image_placeholders(messages)
    ordered = list(tools)  # Match transport order, including deferred appends.
    functions = [t['function'] for t in ordered]
    if protocol == 'openai-responses':
        from .provider_native import responses_input, responses_tools
        payload = responses_input(messages)
        ordered = responses_tools(functions)
    elif protocol == 'anthropic-messages':
        from .provider_native import anthropic_messages, anthropic_tools
        system, history = anthropic_messages(messages)
        payload = {'system': system, 'messages': history}
        ordered = anthropic_tools(functions)
    elif protocol == 'gemini-interactions':
        from .provider_gemini import interactions_input, interactions_tools
        system, history = interactions_input(messages)
        payload = {'system_instruction': system, 'input': history}
        ordered = interactions_tools(functions)
    elif protocol == 'chat-completions':
        from .provider import wire_message
        payload = [wire_message(m) for m in messages]
    else:
        # Unknown transports must not silently discard opaque continuation.
        payload = [m.as_dict(include_provider_data=True) for m in messages]
    payload, image_tokens = _scrub_images(payload, budgets)
    return payload, ordered, image_tokens


class TokenMeter:
    def __init__(self, tokenizer=None, *, sessions=None, provider=None, model=None, role='main', protocol=None):
        self.tokenizer = tokenizer
        self.sessions, self.model = sessions, model
        self.provider, self.role, self.protocol = provider, role, protocol

    def count(self, value):
        text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
        return len(self.tokenizer.encode(text)) if self.tokenizer else len(text.encode('utf-8'))

    def measure(self, messages, tools, *, output_reserve=0, margin=0, response_schema=None):
        payload, ordered, image_tokens = measurement_payload(messages, tools, self.protocol)
        parts = {'messages':self.count(payload), 'images':image_tokens, 'tools':self.count(ordered),
                 'format':self.count(response_schema) if response_schema else 0,
                 'output_reserve':output_reserve, 'margin':margin}
        factor=1.
        image_mode = bool(image_tokens)
        protocol = self.protocol or 'logical'
        if self.sessions and not self.tokenizer:
            with self.sessions.connect() as db:
                rows=db.execute("""SELECT measurement,calibration FROM agent_context_metrics
                    WHERE json_extract(measurement,'$.provider') IS ?
                      AND json_extract(measurement,'$.model') IS ?
                      AND json_extract(measurement,'$.role')=?
                      AND json_extract(measurement,'$.image_mode')=?
                      AND json_extract(measurement,'$.protocol')=?
                      AND json_extract(measurement,'$.measurement_version')=?
                      AND json_extract(calibration,'$.actual_input_tokens')>0
                      AND json_extract(calibration,'$.estimate')>0
                    ORDER BY rowid DESC LIMIT 16""", (self.provider,self.model,self.role,image_mode,protocol,MEASUREMENT_VERSION)).fetchall()
            ratios=[]
            for row in rows:
                calibrated=json.loads(row[1])
                ratios.append(calibrated['actual_input_tokens']/calibrated['estimate'])
            if len(ratios)>=2:factor=min(1.,max(.15,max(ratios[:8])*1.15))
        total=int((parts['messages']+parts['tools']+parts['format'])*factor)+parts['images']+output_reserve+margin
        return {'method':'provider_tokenizer' if self.tokenizer else 'calibrated_utf8' if factor!=1 else 'utf8_bytes_estimate',
                'provider':self.provider,'model':self.model,'role':self.role,'image_mode':image_mode,
                'protocol':protocol,'measurement_version':MEASUREMENT_VERSION,
                'payload_basis':'canonical_transport' if self.protocol in PROTOCOLS else 'logical_fallback',
                'exact_provider_tokens':False,
                'calibration_factor':factor,'components':parts,'total':total}

    @staticmethod
    def calibration(estimate, usage):
        predicted = estimate['components']['messages'] + estimate['components']['tools'] + estimate['components'].get('images',0) + estimate['components'].get('format',0)
        actual = usage.input_tokens
        return {'estimate':predicted, 'actual_input_tokens':actual,
                'error_ratio':(predicted-actual)/actual if actual else None,
                'basis':'provider_usage' if actual is not None else 'unknown'}
