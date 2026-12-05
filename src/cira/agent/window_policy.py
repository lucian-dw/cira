"""Working context and output capacity are independent of usage accounting."""

from ..config import DEFAULT_CONTEXT_TOKENS, DEFAULT_OUTPUT_RESERVE
from ..models import Model
from pydantic import Field


class WindowPolicy(Model):
    working_window_tokens: int = Field(default=DEFAULT_CONTEXT_TOKENS, ge=1000)
    output_reserve: int = Field(default=DEFAULT_OUTPUT_RESERVE, ge=64)
    safety_margin: int = Field(default=4096, ge=0)
    provider_context_limit: int | None = None
    provider_max_output: int | None = None

    @staticmethod
    def evaluate(current_tokens, max_window, max_output_reserve, safety_margin=4096):
        capacity = max_window - max_output_reserve - safety_margin
        if capacity <= 0:
            raise ValueError("Output reserve and safety margin leave no input capacity")
        soft = int(capacity * 0.8)
        return {
            "working_window_tokens": max_window,
            "input_limit": capacity,
            "output_reserve": max_output_reserve,
            "safety_margin": safety_margin,
            "soft_input_limit": soft,
            "target_input_tokens": int(capacity * 0.5),
            "current_input_tokens": current_tokens,
            "should_compact": current_tokens >= soft,
            "fits": current_tokens <= capacity,
        }

    def limits(self, current_tokens=0):
        total = min(
            self.working_window_tokens,
            self.provider_context_limit or self.working_window_tokens,
        )
        output = min(
            self.output_reserve, self.provider_max_output or self.output_reserve
        )
        return {
            **self.evaluate(current_tokens, total, output, self.safety_margin),
            "provider_context_limit": self.provider_context_limit,
            "provider_max_output": self.provider_max_output,
        }


def for_settings(settings, current_tokens=0, *, output_reserve=None):
    return WindowPolicy.evaluate(
        current_tokens, settings.model_context_tokens,
        settings.model_output_tokens if output_reserve is None else output_reserve,
        settings.context_tool_reserve,
    )


def for_session(values, capabilities):
    return WindowPolicy(
        **{
            k: values[k]
            for k in ("working_window_tokens", "output_reserve", "safety_margin")
        },
        provider_context_limit=capabilities.get("context_limit"),
        provider_max_output=capabilities.get("max_output"),
    ).limits()
