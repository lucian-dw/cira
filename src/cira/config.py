import json
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, model_validator

from .models import Model

DEFAULT_CONTEXT_TOKENS = 256 * 1024
DEFAULT_OUTPUT_RESERVE = 16 * 1024


def _default_project_roots() -> list[Path]:
    try:
        return [Path.home()]
    except RuntimeError:
        return [Path.cwd()]


class SSHHost(Model):
    destination: str = Field(pattern=r'^[A-Za-z0-9_][A-Za-z0-9_.@:-]*$')
    config_file: str | None = None
    workdir: str = '~'
    python: str = 'python3'
    max_seconds: int | None = Field(default=None, ge=1)
    max_concurrent: int = Field(default=1, ge=1, le=8)


class Settings(Model):
    workspace: Path
    data_root: Path
    knowledge_root: Path
    backend_roots: dict[str, Path] = Field(default_factory=dict)
    backend_python: str | None = None
    backend_pythons: dict[str, str] = Field(default_factory=dict)
    cases: dict[str, dict[str, Any]] = Field(default_factory=dict)
    max_concurrent: int = Field(default=1, ge=1, le=8)
    execution: str = "development"
    ssh_hosts: dict[str, SSHHost] = Field(default_factory=dict)
    source_layout: str = "checkout"
    runtime_roots: list[Path] = Field(default_factory=list)
    provider: str = "deepseek-official"
    model: str = "deepseek-flash"
    base_url: str | None = None
    api_key_env: str = "DEEPSEEK_API_KEY"
    api_enabled: bool = False
    api_format: Literal['chat-completions', 'openai-responses', 'anthropic-messages', 'gemini-interactions'] | None = None
    api_profile_id: str | None = None
    api_profile_revision: int = 0
    model_output_tokens: int = Field(default=DEFAULT_OUTPUT_RESERVE, ge=64)
    model_request_timeout_seconds: float = Field(default=120, gt=0)
    model_context_tokens: int = Field(default=DEFAULT_CONTEXT_TOKENS, ge=1000)
    model_reasoning_effort: str | None = None
    active_study_id: str | None = None
    action_rules: list[dict] = Field(default_factory=list)
    project_roots: list[Path] = Field(default_factory=_default_project_roots)
    model_prices: dict[str, str | float] = Field(default_factory=dict)
    price_version: str = 'unconfigured'
    price_currency: str = 'USD'
    price_source: str = ''
    model_external_classes: list[str] = Field(default_factory=lambda: ['synthetic_public', 'approved_external'])
    prompt_cache_ttl: Literal['off', '5m', '1h'] = '5m'
    command_wait_seconds: float = Field(default=4.5, ge=0, le=10)
    decision_max_repairs: int = Field(default=2, ge=0, le=2)
    context_memory_enabled: bool = True
    watch_interval_seconds: float = Field(default=30, gt=0)
    watch_max_interval_seconds: float = Field(default=900, gt=0)
    summary_max_tokens: int = Field(default=1600, ge=128)
    summary_context_tokens: int | None = Field(default=None, ge=1000)
    context_tool_reserve: int = Field(default=1500, ge=0)
    resource_cpu_threads: int = Field(default=4, ge=1)
    resource_ram_mb: int = Field(default=16384, ge=256)
    resource_gpu_devices: list[str] = Field(default_factory=list)
    context_memory_tokens: int = Field(default=4096, ge=0)
    model_vision: bool = False
    context_image_tokens: int = Field(default=2048, ge=256)
    memory_provider: Literal['local', 'hindsight'] = 'local'
    memory_endpoint_env: str = 'HINDSIGHT_BASE_URL'
    memory_credential_env: str = 'HINDSIGHT_API_KEY'
    memory_bank: str = 'cira'
    memory_recall_ttl: float = Field(default=300, gt=0)
    memory_timeouts: dict[str, float] = Field(default_factory=lambda: {'recall':2,'retain':10,'reconcile':5,'reflect':20,'health':2})
    memory_external_classes: list[str] = Field(default_factory=lambda: ['synthetic_public', 'approved_external'])
    config_schema_version: int = 1
    config_path: Path = Path()

    @model_validator(mode="before")
    @classmethod
    def migrate_saved_settings(cls, values):
        # Old configs remain readable and unknown future keys are ignored safely so
        # forward upgrades (v1.0.x -> v1.1 -> v2.0) and rollbacks never break startup.
        values = dict(values)
        if "rc2_context" in values:
            values.setdefault("context_memory_enabled", values.pop("rc2_context"))
        if "budget_study_id" in values:
            values.setdefault("active_study_id", values.pop("budget_study_id"))
        known = set(cls.model_fields)
        return {k: v for k, v in values.items() if k in known}

    @classmethod
    def load(cls, path: str | Path) -> "Settings":
        path = Path(path).resolve()
        values = json.loads(path.read_text(encoding="utf-8"))
        def resolve(value):
            p = Path(value).expanduser()
            return (path.parent / p).resolve() if not p.is_absolute() else p.resolve()
        for name in ("workspace", "data_root", "knowledge_root"):
            values[name] = resolve(values[name])
        values["backend_roots"] = {k: resolve(v) for k, v in values.get("backend_roots", {}).items()}
        # Mount destinations retain the aliases used by virtualenv symlinks.
        values["runtime_roots"] = [(path.parent / Path(v).expanduser()).absolute()
                                   for v in values.get("runtime_roots", [])]
        values["config_path"] = path
        result = cls.model_validate(values)
        result.workspace.mkdir(parents=True, exist_ok=True)
        from .net_proxy import configure_route_store
        configure_route_store(result.workspace)
        result.refresh_ssh()
        from .libraries import binding_settings
        from .domain_flows.service import hydrate_cases
        return hydrate_cases(binding_settings(result)).refresh_api()

    def refresh_api(self):
        from .connections import apply_active_connection
        return apply_active_connection(self)

    def refresh_ssh(self):
        path = self.workspace / 'ssh-hosts.json'
        if path.is_file():
            known = set(SSHHost.model_fields)
            self.ssh_hosts = {
                name: SSHHost.model_validate({k: v for k, v in host.items() if k in known})
                for name, host in json.loads(path.read_text(encoding='utf-8')).items()
                if isinstance(host, dict)
            }
        return self

    def input_path(self, value: str) -> Path:
        path = (self.data_root / value).resolve()
        if not path.is_relative_to(self.data_root):
            raise ValueError(f"Input is outside data_root: {value}")
        if not path.is_file():
            raise FileNotFoundError(path)
        return path


def write_json(path: Path, value: Any) -> None:
    """Atomic replacement for mutable state and results (RunSpec uses exclusive creation)."""
    from .artifact_store import atomic_write
    atomic_write(path, [json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + '\n'])
