"""Visible transcript plus opaque, provider-owned continuation data.

Continuation data is persisted for replay, never exposed as chat or summary text.
"""
from dataclasses import dataclass, field
from typing import Any, Literal

FinishReason = Literal['completed', 'steered', 'preempted', 'waiting_for_experiment', 'waiting_for_command', 'waiting_for_ssh', 'waiting_for_configuration', 'waiting_approval', 'needs_input', 'budget_exhausted', 'context_limit', 'step_limit', 'cancelled', 'deadline', 'model_error', 'tool_error', 'runtime_error', 'interrupted']


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any] | str

    def as_dict(self):
        return {'id': self.id, 'name': self.name, 'arguments': self.arguments}


@dataclass(frozen=True)
class Usage:
    input_tokens: int | None = None
    output_tokens: int | None = None
    input_uncached: int | None = None
    cache_read: int | None = None
    cache_write_by_lifetime: dict[str, int] = field(default_factory=dict)
    reasoning_output: int | None = None
    raw_usage: dict = field(default_factory=dict, repr=False)
    coverage_status: str = 'totals_only'

    @property
    def total(self):
        return None if self.input_tokens is None or self.output_tokens is None else self.input_tokens + self.output_tokens


@dataclass
class Message:
    role: str
    text: str = ''
    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_call_id: str | None = None
    images: list[dict[str, Any]] = field(default_factory=list)
    provider_data: dict[str, Any] = field(default_factory=dict, repr=False)

    def as_dict(self, *, include_provider_data=False, include_image_data=True):
        value = {'role': self.role, 'text': self.text, 'tool_calls': [c.as_dict() for c in self.tool_calls], 'tool_call_id': self.tool_call_id}
        if self.images:
            value['images'] = self.images if include_image_data else [
                {key: image[key] for key in ('type', 'reference', 'name', 'mime_type', 'width', 'height', 'bytes', 'token_budget') if key in image}
                for image in self.images
            ]
        if include_provider_data and self.provider_data:
            value['provider_data'] = self.provider_data
        return value

    @classmethod
    def from_dict(cls, value):
        return cls(value['role'], value.get('text', ''), [ToolCall(**c) for c in value.get('tool_calls', [])], value.get('tool_call_id'), value.get('images', []), value.get('provider_data', {}))


@dataclass
class ModelReply:
    message: Message
    usage: Usage = field(default_factory=Usage)
    finish_reason: str = 'stop'
    actual_model: str | None = None


@dataclass(frozen=True)
class StreamEvent:
    """Visible provider facts, never inferred from a parseable argument prefix.

    Providers emitting tool_call_complete guarantee an immutable call at its
    zero-based response index. response_complete carries the authoritative reply.
    Chat Completions cannot make that guarantee before its finish_reason.
    """
    type: Literal['text_delta', 'tool_arguments_delta', 'tool_call_complete', 'response_complete', 'error', 'tool_progress']
    delta: str = ''
    index: int | None = None
    call_id: str | None = None
    name: str | None = None
    tool_call: ToolCall | None = None
    reply: ModelReply | None = None
    data: dict[str, Any] = field(default_factory=dict)

    def as_dict(self):
        value = {'type': self.type, **self.data}
        for key in ('delta', 'index', 'call_id', 'name'):
            item = getattr(self, key)
            if item is not None and item != '':
                value[key] = item
        if self.tool_call is not None:
            value['tool_call'] = self.tool_call.as_dict()
        if self.reply is not None:
            value['reply'] = {
                'message': self.reply.message.as_dict(),
                'usage': {'input_tokens': self.reply.usage.input_tokens, 'output_tokens': self.reply.usage.output_tokens},
                'finish_reason': self.reply.finish_reason, 'actual_model': self.reply.actual_model,
            }
        return value


@dataclass
class TurnResult:
    turn_id: str
    finish_reason: FinishReason
    text: str
    provider: str
    model: str
    steps: int
    budget: dict
    error: dict | None = None
