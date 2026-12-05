"""Researcher-owned API profiles; credentials never enter research transcripts."""

from .filelock import lock_file
import asyncio
import json
import os
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit, urlunsplit

import httpx
from pydantic import ConfigDict, Field, SecretStr, model_validator

from .config import write_json
from .errors import error_info
from .models import Model

APIFormat = Literal[
    "chat-completions", "openai-responses", "anthropic-messages", "gemini-interactions"
]
PRESETS = [
    dict(
        id="google",
        name="Google AI Studio",
        provider="google",
        api_format="gemini-interactions",
        base_url="https://generativelanguage.googleapis.com/v1beta",
        model="gemini-3.8-flash",
        api_key_env="GEMINI_API_KEY",
    ),
    dict(
        id="deepseek",
        name="DeepSeek",
        provider="deepseek-official",
        api_format="openai-responses",
        base_url="https://api.deepseek.com",
        model="deepseek-flash",
        api_key_env="DEEPSEEK_API_KEY",
    ),
    dict(
        id="openai",
        name="OpenAI",
        provider="openai",
        api_format="openai-responses",
        base_url="https://api.openai.com/v1",
        model="gpt-5.5",
        api_key_env="OPENAI_API_KEY",
    ),
    dict(
        id="anthropic",
        name="Anthropic",
        provider="anthropic",
        api_format="anthropic-messages",
        base_url="https://api.anthropic.com/v1",
        model="claude-sonnet-5-5",
        api_key_env="ANTHROPIC_API_KEY",
    ),
    dict(
        id="custom",
        name="自定义兼容服务",
        provider="custom",
        api_format="chat-completions",
        base_url="",
        model="",
        api_key_env="CIRA_API_KEY",
    ),
]
MODEL_PRESETS = {
    "google": ["gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite"],
    "deepseek": ["deepseek-flash", "deepseek-v4-pro"],
    "openai": ["gpt-5.5", "gpt-5.4-mini"],
    "anthropic": ["claude-sonnet-5-5", "claude-opus-5-5", "claude-haiku-5-5"],
}
API_FIELDS = (
    "provider",
    "model",
    "base_url",
    "api_format",
    "api_key_env",
    "api_enabled",
)


class Connection(Model):
    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False, hide_input_in_errors=True
    )
    id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,80}$")
    name: str = Field(min_length=1, max_length=80)
    provider: str = Field(min_length=1, max_length=80)
    api_format: APIFormat
    base_url: str
    model: str = Field(min_length=1, max_length=200)
    api_key_env: str = Field(default="", pattern=r"^([A-Za-z_][A-Za-z0-9_]*)?$")
    api_enabled: bool = True
    revision: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def endpoint(self):
        self.base_url = self.base_url.strip().rstrip("/")
        url = urlsplit(self.base_url)
        if (
            url.scheme not in {"https", "http"}
            or not url.hostname
            or url.username
            or url.password
            or url.query
            or url.fragment
        ):
            raise ValueError(
                "Base URL must be an http(s) API root without credentials, query or fragment"
            )
        path = url.path.rstrip("/")
        endpoint = {
            "chat-completions": "/chat/completions",
            "openai-responses": "/responses",
            "anthropic-messages": "/messages",
            "gemini-interactions": "/interactions",
        }[self.api_format]
        if path.endswith(endpoint):
            path = path[: -len(endpoint)]
        if not path and url.hostname in {"api.openai.com", "api.anthropic.com"}:
            path = "/v1"
        if not path and url.hostname == "generativelanguage.googleapis.com":
            path = "/v1beta"
        self.base_url = urlunsplit((url.scheme, url.netloc, path, "", ""))
        self.name, self.model = self.name.strip(), self.model.strip()
        if not self.name or not self.model:
            raise ValueError("Connection name and model ID are required")
        return self


class ConnectionDraft(Connection):
    id: str = Field(
        default_factory=lambda: "api-" + uuid.uuid4().hex[:12],
        pattern=r"^[A-Za-z0-9_-]{1,80}$",
    )
    api_key: SecretStr | None = None
    clear_key: bool = False
    activate: bool = True


def _read(path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else default


def _private_write(path, value):
    temporary = path.with_suffix(".tmp")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False)
    os.chmod(temporary, 0o600)
    temporary.replace(path)


class Connections:
    def __init__(self, settings):
        self.settings = settings
        self.path = settings.workspace / "connections.json"
        self.secrets_path = settings.workspace / "provider-secrets.json"

    @contextmanager
    def lock(self):
        with (self.settings.workspace / "connections.lock").open("a") as handle:
            lock_file(handle)
            yield

    def data(self):
        return _read(self.path, {"active_id": None, "profiles": []})

    def _key(self, profile):
        saved = _read(self.secrets_path, {}).get(profile["id"])
        if saved:
            return saved, "saved"
        key = os.environ.get(profile.get("api_key_env", ""))
        return (key, "environment") if key else (None, None)

    def snapshot(self):
        data = self.data()
        profiles = []
        for profile in data["profiles"]:
            key, source = self._key(profile)
            profiles.append(
                {**profile, "key_configured": bool(key), "key_source": source}
            )
        return {
            **data,
            "profiles": profiles,
            "presets": [{**preset, "models": MODEL_PRESETS.get(preset["id"], [])} for preset in PRESETS],
            "credential_storage": "private file on the workspace host (mode 0600), or environment variable",
        }

    def save(self, body):
        body = dict(body)
        if not body.get("id"):
            body.pop("id", None)
        draft = ConnectionDraft.model_validate(body)
        profile = Connection.model_validate(
            draft.model_dump(exclude={"api_key", "clear_key", "activate"})
        ).model_dump()
        with self.lock():
            data, secrets = self.data(), _read(self.secrets_path, {})
            old = next((p for p in data["profiles"] if p["id"] == draft.id), None)
            profile["revision"] = (old or {}).get("revision", 0) + 1
            key = draft.api_key.get_secret_value().strip() if draft.api_key else ""
            if old and old["base_url"] != profile["base_url"] and not key:
                # An existing secret is bound to the destination the user chose.
                # Changing a server requires explicitly supplying its key again.
                secrets.pop(draft.id, None)
                profile["api_key_env"] = ""
            if draft.clear_key:
                secrets.pop(draft.id, None)
            elif key:
                secrets[draft.id] = key
            _private_write(self.secrets_path, secrets)
            data["profiles"] = [p for p in data["profiles"] if p["id"] != draft.id] + [
                profile
            ]
            if draft.activate:
                data["active_id"] = draft.id
            write_json(self.path, data)
        self.settings.refresh_api()
        if old and (old['base_url'] != profile['base_url'] or key or draft.clear_key):
            from .agent.client_pool import ClientPool
            ClientPool.invalidate(draft.id)
        return self.snapshot()

    def activate(self, profile_id):
        with self.lock():
            data = self.data()
            if profile_id not in {p["id"] for p in data["profiles"]}:
                raise KeyError("Unknown API connection")
            data["active_id"] = profile_id
            write_json(self.path, data)
        self.settings.refresh_api()
        return self.snapshot()

    def delete(self, profile_id):
        with self.lock():
            data = self.data()
            data["profiles"] = [p for p in data["profiles"] if p["id"] != profile_id]
            if data["active_id"] == profile_id:
                data["active_id"] = None
            write_json(self.path, data)
            secrets = _read(self.secrets_path, {})
            secrets.pop(profile_id, None)
            _private_write(self.secrets_path, secrets)
        self.settings.refresh_api()
        from .agent.client_pool import ClientPool
        ClientPool.invalidate(profile_id)
        return self.snapshot()

    def _draft_credentials(self, body):
        body = dict(body)
        if not body.get("id"):
            body.pop("id", None)
        draft = ConnectionDraft.model_validate(body)
        key = (
            draft.api_key.get_secret_value().strip()
            if draft.api_key and not draft.clear_key
            else None
        )
        if not key:
            old = next(
                (p for p in self.data()["profiles"] if p["id"] == draft.id), None
            )
            if old and old["base_url"] != draft.base_url:
                raise ValueError("服务地址已改变，请为新地址输入 API Key。")
            if draft.clear_key:
                key = os.environ.get(draft.api_key_env)
            else:
                key, _ = self._key(draft.model_dump(exclude={"api_key"}))
        if not key:
            raise ValueError("请填写 API Key，或配置所选环境变量。")
        return draft, key

    def probe(self, body, *, client=None):
        """Metadata-only connectivity check; never starts a model generation."""
        try:
            draft, key = self._draft_credentials(body)
        except ValueError as exc:
            return {
                "ok": False,
                "stage": "credentials",
                "models": [],
                "message": str(exc),
            }
        headers = (
            {"x-api-key": key, "anthropic-version": "2023-06-01"}
            if draft.api_format == "anthropic-messages"
            else {"Authorization": "Bearer " + key}
        )
        if draft.api_format == "gemini-interactions":
            headers = {"x-goog-api-key": key}
        start = time.monotonic()
        own_client = client is None
        try:
            client = client or httpx.Client(timeout=12, follow_redirects=False)
            response = client.get(draft.base_url + "/models", headers=headers)
            response.raise_for_status()
            if draft.api_format == "gemini-interactions":
                models = [
                    item["name"].removeprefix("models/")
                    for item in response.json().get("models", [])
                    if isinstance(item, dict) and isinstance(item.get("name"), str)
                ][:100]
            else:
                models = [
                    item["id"]
                    for item in response.json().get("data", [])
                    if isinstance(item, dict) and isinstance(item.get("id"), str)
                ][:100]
            return {
                "ok": True,
                "stage": "models",
                "reachable": True,
                "models": models,
                "model_listed": draft.model in models,
                "latency_ms": round((time.monotonic() - start) * 1000),
                "message": "连接、认证与模型列表检查通过；未发送生成请求。",
            }
        except (httpx.HTTPError, ValueError, AttributeError, ImportError) as exc:
            diagnostic = error_info(
                exc,
                provider=draft.provider,
                model=draft.model,
                url=draft.base_url + "/models",
                secret=key,
            )
            stage = (
                "dependency"
                if isinstance(exc, ImportError)
                else {"AUTH_ERROR": "authentication", "NETWORK_ERROR": "network"}.get(
                    diagnostic["type"], "service"
                )
            )
            return {
                "ok": False,
                "stage": stage,
                "reachable": diagnostic["status"] is not None,
                "status_code": diagnostic["status"],
                "models": [],
                "error": diagnostic,
                "message": diagnostic["message"] + "。" + diagnostic["suggestion"],
            }
        finally:
            if own_client and client is not None:
                client.close()

    async def smoke(self, body, *, client=None):
        """Two bounded generations against a synthetic echo tool, no study data."""
        from contextlib import nullcontext
        from .agent.messages import Message
        from .agent.provider import create_provider

        try:
            draft, key = self._draft_credentials(body)
        except ValueError as exc:
            return {
                "ok": False,
                "stage": "credentials",
                "message": str(exc),
                "completed_requests": 0,
            }
        settings = self.settings.model_copy(
            update={
                **{f: getattr(draft, f) for f in API_FIELDS},
                "api_enabled": True,
                "api_profile_id": None,
                "model_request_timeout_seconds": 60,
            }
        )
        token = "connection-" + uuid.uuid4().hex[:12]
        tools = [
            {
                "type": "function",
                "function": {
                    "name": "connection_ping",
                    "description": "Echo a connection test token; no external effects.",
                    "parameters": {
                        "type": "object",
                        "properties": {"token": {"type": "string"}},
                        "required": ["token"],
                    },
                },
            }
        ]
        history = [
            Message(
                "user",
                f"Call connection_ping exactly once with token {token}. After its result, reply with the returned token only.",
            )
        ]
        started, usage = time.monotonic(), []
        try:
            async with (
                httpx.AsyncClient(http2=True, timeout=60)
                if client is None
                else nullcontext(client)
            ) as active_client:
                provider = create_provider(settings, active_client, api_key=key)
                first = await asyncio.wait_for(
                    provider.complete(history, tools, max_tokens=2048), timeout=60
                )
                usage.append(first.usage.total)
                if (
                    first.finish_reason not in {"tool_calls", "stop"}
                    or len(first.message.tool_calls) != 1
                ):
                    raise ValueError(
                        "模型没有返回一次完整工具调用；请检查所选模型或输出限制。"
                    )
                call = first.message.tool_calls[0]
                arguments = (
                    json.loads(call.arguments)
                    if isinstance(call.arguments, str)
                    else call.arguments
                )
                if call.name != "connection_ping" or arguments != {"token": token}:
                    raise ValueError("模型返回的测试工具或参数不匹配。")
                history.extend(
                    [
                        first.message,
                        Message("tool", json.dumps({"token": token}), tool_call_id=call.id),
                    ]
                )
                final = await asyncio.wait_for(
                    provider.complete(history, tools, max_tokens=2048), timeout=60
                )
                usage.append(final.usage.total)
                if (
                    final.finish_reason != "stop"
                    or final.message.tool_calls
                    or token not in final.message.text
                ):
                    raise ValueError("工具结果已回传，但模型没有完成预期的确认回复。")
                return {
                    "ok": True,
                    "message": "真实生成、工具调用与结果回传已通过。",
                    "model": final.actual_model,
                    "requests": 2,
                    "tokens": sum(usage) if all(x is not None for x in usage) else None,
                    "continuation_returned": bool(first.message.provider_data),
                    "latency_ms": round((time.monotonic() - started) * 1000),
                }
        except (
            httpx.HTTPError,
            ValueError,
            RuntimeError,
            ImportError,
            TimeoutError,
            OSError,
        ) as exc:
            diagnostic = error_info(
                exc,
                provider=draft.provider,
                model=draft.model,
                url=draft.base_url,
                secret=key,
            )
            return {
                "ok": False,
                "message": diagnostic["message"],
                "error": diagnostic,
                "completed_requests": len(usage),
                "latency_ms": round((time.monotonic() - started) * 1000),
            }


def apply_active_connection(settings):
    connections = Connections(settings)
    if not connections.path.is_file():
        return settings  # Existing environment-based configuration remains valid.
    data = connections.data()
    active = next((p for p in data["profiles"] if p["id"] == data["active_id"]), None)
    settings.api_profile_id = active["id"] if active else None
    settings.api_profile_revision = active.get("revision", 0) if active else 0
    if active:
        profile = Connection.model_validate(active)
        for field in API_FIELDS:
            setattr(settings, field, getattr(profile, field))
    else:
        settings.api_enabled = False
    return settings


def resolve_api_key(settings):
    if settings.api_profile_id:
        connections = Connections(settings)
        saved = next(
            (
                p
                for p in connections.data()["profiles"]
                if p["id"] == settings.api_profile_id
            ),
            None,
        )
        if saved is None or any(
            saved[k] != getattr(settings, k)
            for k in ("provider", "api_format", "base_url")
        ):
            raise ValueError(
                "The connection endpoint changed after this turn was frozen; restore it or cancel this turn before switching"
            )
        key, _ = connections._key(
            {"id": settings.api_profile_id, "api_key_env": settings.api_key_env}
        )
        return key
    return os.environ.get(settings.api_key_env)
