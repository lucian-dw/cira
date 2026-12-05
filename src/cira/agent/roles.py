"""One independent, metered request for a short role; no tools or dialogue replay."""

import asyncio
from .messages import Usage
from .provider import create_provider
from .token_meter import TokenMeter
from .wire import record_wire
from .session import encode


async def call_role(
    settings,
    sessions,
    sid,
    tid,
    role,
    messages,
    *,
    schema=None,
    max_tokens=1024,
    input_limit=16000,
    on_text=None,
):
    settings = settings.model_copy(update={"model_reasoning_effort": "none"})
    provider = create_provider(settings)
    provider.session_id, provider.request_role = sid, role
    provider.output_schema = schema
    if schema and not getattr(provider, "native_schema", False):
        messages[0].text += "\nJSON schema: " + encode(schema)
    meter = TokenMeter(sessions=sessions, provider=provider.provider, model=provider.model, role=role, protocol=getattr(provider, 'api_format', None))
    measured = meter.measure(
        messages,
        [],
        output_reserve=max_tokens,
        response_schema=schema if getattr(provider, "native_schema", False) else None,
    )
    if measured["total"] > input_limit:
        raise ValueError(role + " context exceeds its bounded input")
    source = (
        provider.provider if provider.provider in {"simulated", "external"} else "api"
    )
    rid = sessions.reserve_request(
        sid, tid, measured["total"], settings, role=role, source=source
    )
    sessions.record_context(rid, sid, measured)
    provider.on_payload = lambda payload: record_wire(
        sessions, sid, rid, payload, getattr(provider, "scope", {}), role=role
    )
    settled = False
    try:
        reply = await asyncio.wait_for(
            provider.complete(messages, [], max_tokens=max_tokens, on_text=on_text),
            settings.model_request_timeout_seconds if role == 'summary' else 30,
        )
        sessions.settle_request(
            rid,
            reply.usage,
            {},
            actual_model=reply.actual_model,
            receipt=getattr(provider, "last_receipt", None),
        )
        settled = True
        sessions.record_context(
            rid, sid, measured, meter.calibration(measured, reply.usage)
        )
        if reply.finish_reason != "stop" or reply.message.tool_calls:
            raise ValueError(role + " response was incomplete")
        return reply.message.text, {
            "request_id": rid,
            "model": reply.actual_model,
            "usage": reply.usage.total,
        }
    finally:
        if not settled:
            sessions.settle_request(rid, Usage(), {})
