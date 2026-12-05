from typing import Any, Literal
import math

from pydantic import BaseModel, ConfigDict, Field


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


Identifier = str
ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$"
Stage = Literal["INTAKE", "PREFLIGHT", "BASELINE", "EXPLORE", "VERIFY", "REPORT"]
Status = Literal["queued", "running", "completed", "failed", "cancelling", "cancelled", "unknown"]
TERMINAL = {"completed", "failed", "cancelled"}


class ParameterRule(Model):
    kind: Literal["int", "float", "choice"] = "float"
    low: float | None = None
    high: float | None = None
    choices: list[Any] = Field(default_factory=list)
    permission: Literal["agent", "advanced"] = "agent"

    def check(self, name: str, value: Any) -> None:
        if self.kind == "choice":
            valid = any(type(value) is type(item) and value == item for item in self.choices)
        else:
            valid = type(value) in (int, float) and math.isfinite(value) and (self.kind != "int" or type(value) is int)
            valid = valid and (self.low is None or value >= self.low) and (self.high is None or value <= self.high)
        if not valid:
            raise ValueError(f"Parameter {name}={value!r} is outside the approved rule")


class EvaluationProtocol(Model):
    protocol_id: str
    partition: Literal["development", "validation", "private_test", "smoke"] = "validation"
    metric: str = "image.rmse"
    direction: Literal["minimize", "maximize"] = "minimize"
    region: str = "full_image"
    units: str = "normalized"
    definition: str = "root mean squared error"
    evaluator: str = "inverse_agent.independent.v1"
    data_range: float | None = Field(default=None, gt=0)
    grid: list[int] | None = None
    mode: Literal["real", "magnitude", "complex"] = "real"
    spatial_axes: list[int] | None = None
    background_value: float | None = None
    background_tolerance: float = Field(default=0.1, ge=0)


class StudyPolicy(Model):
    enabled: bool = True
    parameters: dict[str, ParameterRule] = Field(default_factory=dict)
    max_runs: int = Field(gt=0, le=1000)
    total_seconds: float = Field(gt=0)
    per_run_seconds: float = Field(gt=0)
    approved_by: str
    ledger_version: str = "reserved-v1"
    final_test_reserved: bool = False


class StudySpec(Model):
    study_id: str = Field(pattern=ID_PATTERN)
    objective: str = Field(min_length=1)
    backend: str = Field(pattern=ID_PATTERN)
    algorithm: str
    algorithm_id: str | None = None
    physics_variant: str | None = None
    candidate_code_revision: str | None = None
    case_id: str = Field(pattern=ID_PATTERN)
    evaluation: EvaluationProtocol
    policy: StudyPolicy
    baseline_parameters: dict[str, Any] = Field(default_factory=dict)
    candidates: list[dict[str, Any]] = Field(default_factory=list)
    seed: int = 0
    run_seconds: float = Field(default=10, gt=0)
    deliverables: list[str] = Field(default_factory=lambda: ["report.md", "report.json", "diagnostics.png"])
    research_mode: Literal['sequential', 'adaptive'] = 'sequential'
    analysis_mode: Literal['api', 'external'] = 'external'
    research_intent: Literal['reproduce', 'benchmark', 'explore'] = 'explore'
    contract_id: str | None = None
    contract_revision: int | None = None


class Clarification(Model):
    question_id: str = Field(pattern=ID_PATTERN)
    question: str = Field(min_length=1, max_length=1000)
    options: list[str] = Field(default_factory=list, max_length=3)


class StudyState(Model):
    study_id: str
    workflow_id: str | None = None
    stage: Stage = "INTAKE"
    plan: list[str] = Field(default_factory=list)
    proposed_candidates: list[dict[str, Any]] = Field(default_factory=list)
    baseline_run_id: str | None = None
    candidate_run_ids: list[str] = Field(default_factory=list)
    frozen_run_id: str | None = None
    test_run_id: str | None = None
    running_job_ids: list[str] = Field(default_factory=list)
    remaining_runs: int = 0
    remaining_seconds: float = 0
    open_questions: list[str] = Field(default_factory=list)
    experience_refs: list[str] = Field(default_factory=list)
    answers: dict[str, str] = Field(default_factory=dict)
    clarifications: list[Clarification] = Field(default_factory=list)
    paused: bool = False
    goal_authorized: bool = False
    plan_stale: bool = False
    plan_revision: int = 0
    decisions: list[dict[str, Any]] = Field(default_factory=list)
    understanding: dict[str, Any] = Field(default_factory=dict)
    analysis_waiting: str | None = None
    stop_reason: str | None = None


class ResourceRequest(Model):
    gpu_count: int = Field(default=0, ge=0, le=1)
    device_class: str = 'cpu'
    vram_mb: int = Field(default=0, ge=0)
    ram_mb: int = Field(default=4096, gt=0)
    cpu_threads: int = Field(default=1, ge=1)
    walltime_s: float | None = Field(default=None, gt=0)


class RunProposal(Model):
    run_id: str = Field(pattern=ID_PATTERN)
    parameters: dict[str, Any] = Field(default_factory=dict)
    seconds: float = Field(gt=0)
    seed: int | None = None
    decision_id: str | None = None
    candidate_revision: str | None = None
    resources: ResourceRequest | None = None

    design: dict[str, Any] | None = None
    suite_id: str | None = None
    suite_entry: str | None = None


class RunSpec(Model):
    run_id: str
    study_id: str
    backend: str
    algorithm: str
    algorithm_id: str | None = None
    physics_variant: str | None = None
    candidate_code_revision: str | None = None
    case_id: str
    parameters: dict[str, Any]
    seed: int
    seconds: float
    evaluation: EvaluationProtocol
    versions: dict[str, str]
    output_dir: str
    inputs: dict[str, Any] = Field(default_factory=dict)
    native_config: dict[str, Any] = Field(default_factory=dict)
    purpose: Literal["search", "test"] = "search"
    contract_id: str | None = None
    contract_revision: int | None = None
    decision_id: str | None = None
    manifest_id: str | None = None
    request_identity: dict[str, Any] | None = None
    resources: ResourceRequest | None = None
    design: dict[str, Any] = Field(default_factory=dict)


class RunResult(Model):
    run_id: str
    status: Status
    evaluation_status: Literal["valid", "invalid", "unavailable", "not_evaluated"] = "not_evaluated"
    simulated: bool = False
    stop_reason: str | None = None
    validation: dict[str, Any] = Field(default_factory=dict)
    metrics: dict[str, float] = Field(default_factory=dict)
    artifacts: dict[str, str] = Field(default_factory=dict)
    error: str | None = None
    elapsed_seconds: float = 0


class ExperienceCard(Model):
    card_id: str = Field(pattern=ID_PATTERN)
    topic: str
    conditions: dict[str, str]
    action: str
    observation: str
    interpretation: str
    hypothesis: str
    evidence: list[str]
    counterexamples: list[str] = Field(default_factory=list)
    status: Literal['candidate', 'reviewed', 'conflicted', 'invalidated', 'superseded'] = 'candidate'
    version: int = Field(default=1, ge=1)
    references: list[dict[str, Any]] = Field(default_factory=list)
    conflicts: list[str] = Field(default_factory=list)
    supersedes: str | None = None
    source_event: str | None = None
    revision_reason: str | None = None
    layer: Literal['L1', 'L2', 'L3', 'L4'] = 'L2'
    applicability: dict[str, Any] = Field(default_factory=dict)
    supported_by: list[dict[str, Any]] = Field(default_factory=list)
    contradicted_by: list[dict[str, Any]] = Field(default_factory=list)
    source_event_ids: list[str] = Field(default_factory=list)
    review_actor: str | None = None
    confidence_basis: str = 'candidate interpretation; not a general law'
    data_class: Literal['synthetic_public', 'approved_external', 'local_sensitive', 'private_test'] = 'synthetic_public'
    audience: list[str] = Field(default_factory=list)
