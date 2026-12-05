"""Versioned scientific scope, independent of transient conversation state."""
from typing import Any, Literal
from pydantic import Field, model_validator
from .models import Model, ResourceRequest

DataClass = Literal['synthetic_public', 'approved_external', 'local_sensitive', 'private_test']


class ResearchContract(Model):
    contract_id: str
    revision: int = Field(default=1, ge=1)
    study_id: str
    owner: str
    research_intent: Literal['reproduce', 'benchmark', 'explore']
    modality: str
    observation_domain: str
    unknown_quantity: str
    forward_model_id: str
    conventions: dict[str, Any]
    dataset: dict[str, Any]
    algorithm: dict[str, Any]
    evaluation: dict[str, Any]
    authorization: dict[str, Any]
    validation_profile_id: str = 'declared-only-v1'
    data_class: DataClass = 'synthetic_public'
    schema_version: str = 'irh.contract.v1'


class StudyApproval(Model):
    actor: str
    contract_revision: int
    revision: int = 1
    writable_paths: list[str] = Field(default_factory=list)
    candidate_revisions: list[str] = Field(default_factory=list)
    datasets: list[str] = Field(default_factory=list)
    executors: list[str] = Field(default_factory=lambda: ['local'])
    parameter_ranges: dict[str, Any] = Field(default_factory=dict)
    compute_budget: dict[str, float] = Field(default_factory=dict)
    network_scope: list[str] = Field(default_factory=list)
    allowed_tools: list[str] = Field(default_factory=list)
    expires_at: float | None = None
    data_classes: list[DataClass] = Field(default_factory=lambda: ['synthetic_public'])

    @model_validator(mode="before")
    @classmethod
    def discard_retired_api_limits(cls, values):
        return {k: v for k, v in values.items() if k != "model_budget"}


class ManifestRef(Model):
    manifest_id: str
    revision: int = 1
    location: str


class RunRecord(Model):
    run_id: str
    attempt_id: str
    decision_id: str | None = None
    contract_revision: int | None = None
    manifest_id: str | None = None
    execution_status: str
    evaluation_status: str
    scientific_stop_reason: str | None = None
    executor: str
    scheduler_job_id: str | None = None
    timestamps: dict[str, float | None] = Field(default_factory=dict)
    process_receipt: dict[str, Any] = Field(default_factory=dict)
    resource_usage: dict[str, Any] = Field(default_factory=dict)
    artifact_refs: dict[str, str] = Field(default_factory=dict)
    legacy: bool = False


class ValidationProfile(Model):
    profile_id: str
    revision: int = 1
    checks: list[str] = Field(default_factory=lambda: ['conventions', 'adjoint'])
    tolerances: dict[str, float] = Field(default_factory=lambda: {'float32': 2e-5, 'float64': 1e-9})
    probes: int = Field(default=3, ge=1, le=20)
    seed: int = 0
    smooth: bool = True
    inner_product: Literal['real', 'hermitian'] = 'real'
    failure_action: Literal['block', 'warn'] = 'block'
    review_actor: str | None = None


class ValidatorReport(Model):
    check: str
    status: Literal['pass', 'fail', 'warning', 'inconclusive', 'not_applicable']
    reason: str
    measurements: dict[str, Any] = Field(default_factory=dict)
    profile_id: str
    inputs: dict[str, Any] = Field(default_factory=dict)
