"""Projects own access; sessions own dialogue; tasks own effects."""

from typing import Any, Literal
from pydantic import Field, model_validator
from .config import DEFAULT_CONTEXT_TOKENS, DEFAULT_OUTPUT_RESERVE
from .models import Model
from .research_contracts import ResearchUnderstanding
from .scientific_contracts import DataClass


class Project(Model):
    id: str
    name: str
    root_uri: str
    executor_id: str = "local"
    trusted: bool = False
    trust_revision: int = 1
    data_class: DataClass = "approved_external"
    pinned: bool = False
    archived: bool = False
    removed: bool = False
    grants: dict[str, Any] = Field(default_factory=dict)
    rules: list[dict] = Field(default_factory=list)


class SessionSettings(Model):
    persona_id: Literal['guided', 'researcher', 'evaluator'] = 'researcher'
    persona_revision: str = 'persona-v1'
    persona_prompt: str = ''
    task_mode: Literal['discuss', 'reproduce', 'compare', 'explore'] = 'discuss'
    connection_id: str | None = None
    model: str | None = None
    requested_effort: str = "low"
    working_window_tokens: int = Field(default=DEFAULT_CONTEXT_TOKENS, ge=1000)
    output_reserve: int = Field(default=DEFAULT_OUTPUT_RESERVE, ge=64)
    safety_margin: int = Field(default=4096, ge=0)
    permission_mode: Literal["ask_me", "auto_review", "full_access"] = "ask_me"
    active_study_id: str | None = None

    @model_validator(mode="before")
    @classmethod
    def discard_retired_api_limits(cls, values):
        retired = {"max_tokens", "max_requests", "monetary_budget", "turn_monetary_budget", "work_mode", "mode"}
        return {k: v for k, v in values.items() if k not in retired}


class TaskCheckpoint(Model):
    goal: str = ""
    constraints: list[str] = Field(default_factory=list)
    active_plan: list[str] = Field(default_factory=list)
    completed_work: list[str] = Field(default_factory=list)
    important_refs: list[dict] = Field(default_factory=list)
    research_understanding: ResearchUnderstanding = Field(
        default_factory=ResearchUnderstanding
    )
    pending_approvals: list[str] = Field(default_factory=list)
    pending_jobs: list[str] = Field(default_factory=list)
    next_step: str = ""
    archive_refs: list[dict] = Field(default_factory=list)


class ActionEnvelope(Model):
    intent_id: str
    call_id: str
    tool: str
    args: dict
    project_id: str
    session_id: str
    study_id: str | None = None
    task_id: str | None = None
    cwd: str
    executor_id: str
    effect: str
    targets: list[str] = Field(default_factory=list)
    network: list[str] = Field(default_factory=list)
    file_versions: list[dict] = Field(default_factory=list)
    risk: Literal["R0", "R1", "R2", "R3", "R4"] = "R0"
    data_class: str
    policy_revision: int
    policy_rules: list[dict] = Field(default_factory=list)
    project_instructions: list[dict] = Field(default_factory=list)
    user_request: str = ""


class ReviewDecision(Model):
    decision: Literal["allow", "ask", "deny"]
    risk: Literal["R0", "R1", "R2", "R3", "R4"]
    reason: str
    rule_ids: list[str] = Field(default_factory=list)
    authorization_ids: list[str] = Field(default_factory=list)
    facts_needed: list[str] = Field(default_factory=list)


class EventEnvelope(Model):
    schema_version: int = 1
    event_id: str
    sequence: int
    project_id: str | None = None
    session_id: str
    task_id: str | None = None
    turn_id: str | None = None
    step_id: str | None = None
    occurred_at: float
    kind: str
    payload: dict = Field(default_factory=dict)
    source_ref: dict | None = None
    ephemeral: bool = False


class ProviderCapabilities(Model):
    provider: str
    endpoint: str | None
    protocol: str | None
    model_alias: str
    resolved_model: str | None = None
    last_verified: float | None = None
    context_limit: int | None = Field(default=None, gt=0)
    max_output: int | None = Field(default=None, gt=0)
    reasoning_modes: list[str] = Field(default_factory=list)
    requested_effort: str | None = None
    effective_effort: str | None = None
    vision: bool | None = None
    structured_output: bool = False
    cache_accounting: bool | None = None
    public_reasoning_summary: bool = False
    source: str
    profile_revision: int = 1


class SessionTitle(Model):
    title: str = Field(min_length=1, max_length=24)
