"""Endpoint-bound capability profiles; unknown limits stay unknown."""

from urllib.parse import urlsplit
import json
from ..connections import Connections, MODEL_PRESETS
from ..project_models import ProviderCapabilities


def profile(settings, *, requested_effort=None):
    default_url = {'openai': 'https://api.openai.com/v1',
                   'anthropic': 'https://api.anthropic.com/v1',
                   'google': 'https://generativelanguage.googleapis.com/v1beta'}.get(settings.provider)
    if settings.provider.startswith('deepseek'):
        default_url = 'https://api.deepseek.com'
    host = urlsplit(settings.base_url or default_url or "").hostname
    deepseek = host == "api.deepseek.com" and settings.model in {
        "deepseek-flash",
        "deepseek-v4-pro",
    }
    effort = (
        requested_effort
        if requested_effort is not None
        else settings.model_reasoning_effort
    )
    mapped = (
        {
            "default": "low",
            "minimal": "low",
            "medium": "high",
            "xhigh": "high",
            "ultra": "max",
        }.get(effort, effort)
        if deepseek
        else effort
    )
    official_provider = {'api.openai.com': 'openai', 'api.anthropic.com': 'anthropic',
                         'generativelanguage.googleapis.com': 'google'}.get(host)
    claude_55 = official_provider == 'anthropic' and settings.model in {
        'claude-opus-5-5', 'claude-sonnet-5-5', 'claude-haiku-5-5',
    }
    vision = settings.model == 'deepseek-flash' if deepseek else None
    if official_provider and settings.model in MODEL_PRESETS[official_provider]:
        vision = True
    if vision is None and settings.model_vision:
        vision = True  # Explicit operator capability override for custom endpoints.
    source = "unverified endpoint; configurable profile"
    max_output = None
    if deepseek:
        source, max_output = "https://api-docs.deepseek.com/quick_start/pricing/", 393216
    elif claude_55:
        source, max_output = "https://platform.claude.com/docs/en/models/overview", 128000
    value = {
        "provider": settings.provider,
        "endpoint": settings.base_url,
        "protocol": settings.api_format,
        "model_alias": settings.model,
        "resolved_model": None,
        "last_verified": None,
        "context_limit": 1048576 if deepseek else None,
        "max_output": max_output,
        "reasoning_modes": ["none", "low", "high", "max"] if deepseek else [],
        "requested_effort": effort,
        "effective_effort": mapped,
        "vision": vision,
        "structured_output": bool(
            settings.api_format == "openai-responses" and deepseek
        ),
        "cache_accounting": deepseek,
        "public_reasoning_summary": False,
        "source": source,
        "profile_revision": 1,
    }
    path = settings.workspace / "provider-capabilities.json"
    if path.exists():
        for saved in json.loads(path.read_text(encoding="utf-8")):
            if all(
                saved.get(k) == value[k]
                for k in ("endpoint", "protocol", "model_alias")
            ):
                value.update(saved)
    if not value["reasoning_modes"]:
        value["effective_effort"] = None
    from .session import SessionStore

    with SessionStore(settings.workspace).connect() as db:
        row = db.execute(
            "SELECT json_extract(body,'$.actual_model'),json_extract(body,'$.finished') FROM agent_request_details WHERE json_extract(body,'$.provider')=? AND json_extract(body,'$.requested_model')=? AND json_extract(body,'$.wire.endpoint_profile.url')=? AND json_extract(body,'$.receipt.status')=200 ORDER BY rowid DESC LIMIT 1",
            (
                settings.provider,
                settings.model,
                (settings.base_url or "").rstrip("/")
                + (
                    "/responses"
                    if settings.api_format == "openai-responses"
                    else "/chat/completions"
                    if settings.api_format == "chat-completions"
                    else "/messages"
                    if settings.api_format == "anthropic-messages"
                    else "/interactions"
                ),
            ),
        ).fetchone()
    if row:
        value.update(resolved_model=row[0], last_verified=row[1])
    return ProviderCapabilities.model_validate(value).model_dump(mode="json")


def session_settings(base, session):
    """Copy before applying a profile: simultaneous sessions cannot switch each other."""
    from .window_policy import for_session
    from ..connections import API_FIELDS, Connection

    result = base.model_copy(deep=True)
    result.refresh_api()
    result.refresh_ssh()
    values = session["settings"]
    connection_missing = False
    if values["connection_id"]:
        saved = next(
            (
                p
                for p in Connections(base).data()["profiles"]
                if p["id"] == values["connection_id"]
            ),
            None,
        )
        if saved is not None:
            connection = Connection.model_validate(saved)
            for name in API_FIELDS:
                setattr(result, name, getattr(connection, name))
            result.api_profile_id = connection.id
            result.api_profile_revision = connection.revision
        else:
            connection_missing = True
    if values["model"] and not connection_missing:
        result.model = values["model"]
    caps = profile(result, requested_effort=values["requested_effort"])
    if (
        caps["reasoning_modes"]
        and caps["effective_effort"] not in caps["reasoning_modes"]
    ):
        if connection_missing:
            caps = profile(result, requested_effort="default")
        else:
            raise ValueError("Unsupported thinking effort for this endpoint")
    limits = for_session(values, caps)
    result.model_context_tokens = limits["working_window_tokens"]
    result.model_output_tokens = limits["output_reserve"]
    result.context_tool_reserve = limits["safety_margin"]
    result.model_reasoning_effort = caps["effective_effort"]
    result.model_vision = caps["vision"] is True
    result.active_study_id = values["active_study_id"]
    return result, caps, limits
