"""Evidence-first reports and bounded follow-up drafts, without extra model calls."""

import copy
import json
import time

from ..config import write_json
from ..models import ExperienceCard
from ..knowledge.cards import Knowledge
from ..projects import identifier
from ..scientific_store import StaleRevision


def recommend(
    flows,
    workflow_id,
    patch,
    rationale,
    hypothesis="",
    expected_observations=None,
    key=None,
):
    row = flows.read(workflow_id)
    if row["status"] not in {"completed", "completed_with_failures"}:
        raise ValueError("Wait for evaluated workflow results")
    return flows.records.put(
        "recommendation",
        key or identifier("recommendation"),
        {
            "parent_workflow_id": workflow_id,
            "parent_run_ids": row["run_ids"],
            "parent_plan_ref": row["plan"]["plan_ref"],
            "configuration_patch": patch,
            "rationale": rationale,
            "hypothesis": hypothesis,
            "expected_observations": expected_observations or [],
            "status": "proposed",
            "supporting_evidence": [
                {"kind": "run", "id": rid} for rid in row["run_ids"]
            ],
            "catalog_revision": row["plan"]["binding"].get(
                "source_revision", row["plan"]["binding"]["revision"]
            ),
            "reuse": ["data", "acquisition", "observation"]
            if not {"dataset", "observation"} & patch.keys()
            else ["unchanged_input_artifacts"],
            "recompute": ["validate", "reconstruct", "evaluate", "report"],
            "walltime_ceiling_seconds": row["plan"]["per_run_seconds"]
            * len(row["run_ids"]),
        },
    )


def accept(flows, key, patch=None):
    proposal = flows.records.get("recommendation", key)
    if proposal.get("draft_id"):
        return flows.records.get("draft", proposal["draft_id"])
    row = flows.read(proposal["parent_workflow_id"])
    # Acceptance creates an editable draft, not an execution authorization.
    # Actual current source is frozen and validated at confirmation; an installed
    # binding stamp can legitimately differ from the parent's unpublished code.
    from .models import WorkflowDraft

    spec = copy.deepcopy(WorkflowDraft.saved_fields(row['plan']))
    for method in spec["methods"]:
        method.pop("native_description", None)
    changes = patch or proposal["configuration_patch"]
    if set(changes) - set(WorkflowDraft.model_fields):
        raise ValueError("Unsupported workflow patch")
    if spec["library_id"] in {"mri", "deconvolution"}:
        from .evaluation import explicit_evaluation_fields
        spec["evaluation_overrides"] = explicit_evaluation_fields(spec, changes)
    spec.update(changes, parent_workflow_id=row["id"], parent_run_ids=row["run_ids"])
    draft_id = "draft-" + key
    try:
        draft = flows.draft(spec, draft_id, expected=0)
    except StaleRevision:
        draft = flows.records.get("draft", draft_id)
    flows.records.put(
        "recommendation",
        key,
        {**proposal, "status": "accepted", "draft_id": draft["id"]},
    )
    return draft


def parameter_resolution(run, result):
    """Show native resolved parameters, retaining the original request and origins."""
    resolution = copy.deepcopy(run.get("inputs", {}).get("parameter_resolution", {}))
    native_parameters = result.get("validation", {}).get("effective_native_parameters")
    if native_parameters:
        configured = resolution.get("effective", {})
        origins = resolution.get("origin_by_field", {})
        overrides = result.get("validation", {}).get("native_diagnostics", {}).get("parameter_overrides", {})
        resolution.update(
            effective=native_parameters,
            origin_by_field={key: (overrides.get(key, {}).get("source", "native_execution")
                                   if key not in configured or configured[key] != value
                                   else origins.get(key, "native_default"))
                             for key, value in native_parameters.items()},
            effective_source="native effective_params after constraints and execution",
        )
    return resolution


def finish(flows, row, results):
    flows.node(row, "report", "running")
    plan = row["plan"]
    table = []
    for item in results:
        spec = flows.service.store.spec(item["study_id"])
        result = item.get("result") or {}
        revised = item.get("evaluation_override")
        evaluation = revised['evaluation'] if revised else result.get('validation', {})
        if revised:
            result = {
                **result,
                **{
                    k: revised["evaluation"][k]
                    for k in ("metrics", "evaluation_status")
                },
                "artifacts": {key: value for key, value in result.get("artifacts", {}).items()
                              if key in {"reconstruction", "trajectory", "curve"} or key.startswith("native_")} | revised["artifacts"],
            }
        run = json.loads(flows.service.store.job(item["run_id"])["spec"])
        resolution = parameter_resolution(run, result)
        table.append(
            {
                "case_identity": run["inputs"]["native_case_id"],
                "run_id": item["run_id"],
                "algorithm": spec.algorithm,
                "variant": spec.physics_variant,
                "seed": spec.seed,
                "status": item["status"],
                "evaluation_status": result.get("evaluation_status"),
                "metrics": result.get("metrics", {}),
                "metric_special_values": evaluation.get('metric_special_values', {}),
                "regional_metrics": evaluation.get('regional_metrics', {}),
                "evaluation_reason": evaluation.get('reason'),
                "observation_diagnostics": result.get('validation', {}).get('observation_diagnostics', {}),
                "numerical_stopping": result.get("validation", {}).get("numerical_stopping", {}),
                "native_execution_status": result.get("validation", {}).get("native_execution_status"),
                "native_output_artifacts": result.get("validation", {}).get("native_output_artifacts", {}),
                "telemetry_status": result.get("validation", {}).get("telemetry_status"),
                "phase_timings_seconds": result.get("validation", {}).get("phase_timings_seconds", {}),
                "parameter_resolution": resolution,
                "elapsed_seconds": result.get("elapsed_seconds"),
                "stop_reason": result.get("stop_reason"),
                "error": result.get("error"),
                "artifacts": result.get("artifacts", {}),
                "protocol": revised["evaluation"]["protocol"]
                if revised
                else spec.evaluation.model_dump(mode="json"),
                "evaluation_ref": {"kind": "evaluation", "id": revised["record_id"]}
                if revised
                else None,
                "reconstruction_reused": bool(revised),
            }
        )
    from .presentation import primary_metrics, comparison_key
    import math

    def primary_value(result):
        value = primary_metrics(result).get(plan['metric'])
        if value == '+infinity':
            return float('inf')
        return value if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) else None

    valid = [
        r
        for r in table
        if r["evaluation_status"] == "valid" and primary_value(r) is not None
    ]
    ranked = sorted(
        valid,
        key=primary_value,
        reverse=plan["metric"] not in {"image.rmse", "voltage.rmse"},
    )
    groups = {}
    for result in ranked:
        groups.setdefault(comparison_key(result), []).append(result["run_id"])
    row.update(
        status="completed"
        if all(r["status"] == "completed" for r in table) and row["nodes"].get("evaluate", {}).get("state") != "failed"
        else "completed_with_failures",
        ended=time.time(),
    )
    row.pop("error", None)
    for study_id in row["study_ids"]:
        state = flows.service.store.state(study_id)
        if state.workflow_id != row["id"]:
            continue  # Re-evaluation never rewrites the parent study.
        state.stage = "REPORT"
        state.frozen_run_id = next((r["run_id"] for r in ranked
                                    if flows.service.store.job(r["run_id"])["study_id"] == study_id), None)
        flows.service.store.save_state(state)
    from .presentation import report_markdown
    markdown = report_markdown(row, table)
    report = {
        "schema_version": "scientific-report/v2",
        "comparison_contracts": {comparison_key(item): {"case_identity": item["case_identity"], "protocol": item["protocol"]} for item in table},
        "workflow_id": row["id"],
        "persona_id": plan["persona_id"],
        "results": table,
        "ranking": [r["run_id"] for r in ranked] if len(groups) == 1 else [],
        "comparison_groups": groups,
        "comparison": plan["comparison"],
        "success_count": sum(r["status"] == "completed" for r in table),
        "total_count": len(table),
        "reference_metrics_count": len(valid),
        "markdown": markdown,
        "plan_ref": plan["plan_ref"],
    }
    directory = flows.settings.workspace / "domain-flows" / row["id"]
    directory.mkdir(parents=True, exist_ok=True)
    write_json(directory / "report.json", report)
    (directory / "report.md").write_text(report["markdown"], encoding="utf-8")
    row["report"] = report
    from ..artifact_store import ArtifactStore
    # Reports inherit scientific source visibility, not the broader chat project.
    published = ArtifactStore(flows.service.store).write(
        row["study_ids"][0] if row["study_ids"] else row["id"],
        [json.dumps(report, ensure_ascii=False)], media_type="application/json",
        data_class=row.get("visibility", "local_sensitive"),
    )
    row["report_ref"] = {"kind": "artifact", "id": published}
    flows.node(
        row,
        "report",
        "succeeded",
        refs=[row["report_ref"]],
    )
    flows.save(row)
    if valid:
        card_id = row["id"] + "-experience"
        knowledge = Knowledge(flows.service.store, flows.settings)
        if not flows.records.get("workflow_memory", row["id"]):
            knowledge.retain(
                ExperienceCard(
                    card_id=card_id,
                    data_class=row.get("visibility", "local_sensitive"),
                    topic=plan["objective"],
                    conditions={
                        "modality": plan["library_id"],
                        "project_id": row["project_id"],
                        "protocol_id": valid[0]["protocol"]["protocol_id"],
                        "partition": "validation",
                    },
                    action="Review these evaluated runs before changing the next experiment",
                    observation=str([(r["algorithm"], r["metrics"]) for r in valid]),
                    interpretation="Observed values under the saved comparison protocol and regional evaluation mask",
                    hypothesis="A controlled follow-up can test work-limit or regularization sensitivity",
                    evidence=[r["run_id"] for r in valid],
                    references=[{"kind": "run", "id": r["run_id"]} for r in valid]
                    + [r["evaluation_ref"] for r in valid if r["evaluation_ref"]],
                    audience=[row["project_id"]],
                    status="candidate",
                    applicability={
                        "workflow_id": row["id"],
                        "comparison": plan["comparison"],
                        "library_revision": plan["binding"].get(
                            "source_revision", plan["binding"]["revision"]
                        ),
                    },
                )
            )
            flows.records.put("workflow_memory", row["id"], {"card_id": card_id})
    if (
        valid
        and plan["methods"]
        and plan["methods"][0]["run_controls"].get("max_iterations")
    ):
        import copy

        methods = copy.deepcopy(plan["methods"])
        for method in methods:
            method.pop("native_description", None)
            method["run_controls"]["max_iterations"] *= 2
        key = row["id"] + "-followup"
        if not flows.records.get("recommendation", key):
            recommend(
                flows,
                row["id"],
                {"methods": methods},
                "检验当前迭代上限是否限制结果；保持数据、观测和评价协议不变。",
                hypothesis="Increasing the iteration budget tests whether the solver reached a residual plateau or stopped early",
                expected_observations=[
                    "Compare independent image metrics, native residual and elapsed time"
                ],
                key=key,
            )
    flows.records.event(
        row,
        "workflow.report_ready",
        state=row["status"],
        refs=[{"kind": "artifact", "id": str(directory / "report.json")}],
    )
    with flows.projects.sessions.connect() as db:
        db.execute(
            "INSERT OR IGNORE INTO session_inbox VALUES(?,?,?,?,?,?,0)",
            (
                "workflow-" + row["id"],
                row["session_id"],
                row["task_id"],
                "workflow.completed",
                json.dumps(
                    {
                        "workflow_id": row["id"],
                        "status": row["status"],
                        "visibility": row.get("visibility", "local_sensitive"),
                    }
                ),
                row["ended"],
            ),
        )
    return flows.read(row["id"])
