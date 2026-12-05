import json
import math
from pathlib import Path

from .config import write_json
from .models import RunResult, RunSpec
from .provenance import selected_input_identities
from .state import Store


COMPARISON_METADATA_KEYS = {"parameter_resolution", "parameter_origins", "iteration_unit"}
RUN_CONTROL_KEYS = ("run_controls", "device", "cpu_threads")


def observation_conditions(run):
    excluded = COMPARISON_METADATA_KEYS.union(RUN_CONTROL_KEYS)
    conditions = {key: value for key, value in run.inputs.items() if key not in excluded}
    if conditions.get('backend_binding'):
        # Selected algorithm schemas are comparison factors, not observations.
        conditions['backend_binding'] = {
            key: value for key, value in conditions['backend_binding'].items()
            if key not in {'catalog_snapshot', 'catalog_snapshot_id'}
        }
    if run.backend == 'ct' and 'input_identities' in conditions:
        conditions['input_identities'] = selected_input_identities(run)
    return conditions


def compare(store: Store, run_ids: list[str]) -> dict:
    return compare_records([store.job(run_id) for run_id in run_ids])


def compare_records(jobs) -> dict:
    """Compare a single saved projection without reopening SQLite for each pair."""
    if not jobs:
        return {"compatible": True, "rows": [], "best_run_id": None}
    specs = [RunSpec.model_validate_json(job["spec"]) for job in jobs]
    first = specs[0]
    reasons = []
    first_conditions = observation_conditions(first)
    for spec in specs[1:]:
        if spec.backend != first.backend or spec.case_id != first.case_id or spec.evaluation != first.evaluation:
            reasons.append(f"{spec.run_id}: different backend, case, split, region, units, metric definition or protocol")
        # Algorithms/code are deliberate comparison factors; the scientific
        # observation/evaluation contract must remain fixed.
        if spec.physics_variant != first.physics_variant:
            reasons.append(f"{spec.run_id}: different physics variant")
        if spec.seconds != first.seconds:
            reasons.append(f"{spec.run_id}: different approved compute budget")
        if spec.seed != first.seed:
            reasons.append(f"{spec.run_id}: different seed")
        if spec.versions.get("evaluator") != first.versions.get("evaluator"):
            reasons.append(f"{spec.run_id}: different evaluator implementation identity")
        if observation_conditions(spec) != first_conditions:
            reasons.append(f"{spec.run_id}: different snapshotted data, observation or public-prior conditions")
        if (spec.algorithm_id or spec.algorithm) == (first.algorithm_id or first.algorithm):
            for key in RUN_CONTROL_KEYS:
                if spec.inputs.get(key) != first.inputs.get(key):
                    reasons.append(f"{spec.run_id}: different fixed {key}")
    rows = []
    for job, spec in zip(jobs, specs):
        result = RunResult.model_validate_json(job["result"]) if job["result"] else None
        value = result.metrics.get(spec.evaluation.metric) if result else None
        special = result.validation.get("metric_special_values", {}).get(spec.evaluation.metric) if result else None
        evaluation = result.evaluation_status if result else "not_evaluated"
        if result and evaluation == "not_evaluated" and value is not None:
            evaluation = "legacy_recorded"
        rows.append({"run_id": spec.run_id, "status": job["status"], "parameters": spec.parameters,
                     "metric": value if value is not None else special, "evaluation_status": evaluation,
                     "algorithm": spec.algorithm_id or spec.algorithm, "code_revision": spec.candidate_code_revision,
                     "stop_reason": result.stop_reason if result else None,
                     "error": result.error if result else None, "simulated": spec.backend == "fake"})
    def score(row):
        return math.inf if row["metric"] in ("+inf", "+infinity") else row["metric"]
    eligible = [row for row in rows if row["status"] == "completed" and row["evaluation_status"] in {"valid", "legacy_recorded"}
                and (isinstance(row["metric"], (int, float)) and math.isfinite(row["metric"]) or row["metric"] in ("+inf", "+infinity"))]
    best = None
    if eligible and not reasons:
        select = min if first.evaluation.direction == "minimize" else max
        best = select(eligible, key=score)["run_id"]
    return {"compatible": not reasons, "incompatibilities": reasons, "metric": first.evaluation.metric,
            "rows": rows, "best_run_id": best}


def suggest_diagnostic(comparison: dict) -> str:
    if not comparison["compatible"]:
        return "Align case, split, region, units and evaluator before comparing scores."
    if any(row["status"] != "completed" for row in comparison["rows"]):
        return "Inspect the failed run's error and native stop reason before another experiment."
    return "Use a single-parameter control at the same seed; inspect the residual and common-scale image comparison."


def render_diagnostics(store: Store, study_id: str, run_ids: list[str], selection=None) -> dict:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np
    from .diagnostics.projection import display_projection

    comparison = compare(store, run_ids)
    if not comparison["compatible"]:
        raise ValueError("; ".join(comparison["incompatibilities"]))
    arrays, curves, displays = [], [], []
    for run_id in run_ids:
        job = store.job(run_id)
        if job["study_id"] != study_id:
            raise ValueError("Diagnostic run belongs to another study")
        if not job["result"]:
            continue
        result = RunResult.model_validate_json(job["result"])
        run = RunSpec.model_validate_json(job['spec'])
        reconstruction = result.artifacts.get("diagnostic_array", result.artifacts.get("reconstruction"))
        if reconstruction and Path(reconstruction).suffix == ".npy":
            image, display = display_projection(
                np.load(reconstruction, allow_pickle=False),
                run.inputs.get('output_axes', ['y', 'x']),
                'magnitude' if run.backend == 'mri' else 'real', selection)
            display.update(run_id=run_id, units=run.inputs.get('problem', {}).get('unknown', {}).get('units', 'unknown'),
                           evaluation_mode=run.evaluation.mode, evaluation_region=run.evaluation.region)
            arrays.append((run_id, image))
            displays.append(display)
        if result.artifacts.get("curve"):
            curves.append((run_id, json.loads(Path(result.artifacts["curve"]).read_text(encoding="utf-8"))["residual"]))
    output = store.workspace / "studies" / study_id
    output.mkdir(parents=True, exist_ok=True)
    result = {}
    if arrays:
        conditions = ('representation', 'axes', 'selection', 'units')
        if any(any(display[key] != displays[0][key] for key in conditions) for display in displays[1:]):
            raise ValueError('Comparison images require the same representation, axes, selection and units')
        lower = min(float(array.min()) for _, array in arrays)
        upper = max(float(array.max()) for _, array in arrays)
        fig, axes = plt.subplots(1, len(arrays), figsize=(4 * len(arrays), 4), squeeze=False, layout="constrained")
        for ax, (run_id, array) in zip(axes[0], arrays):
            im = ax.imshow(array, vmin=lower, vmax=upper, cmap="viridis")
            ax.set_title(run_id, fontsize=9)
            ax.axis("off")
        fig.colorbar(im, ax=list(axes[0]), shrink=0.7, label=displays[0]['units'])
        fig.suptitle("SIMULATED reconstruction" if all(row["simulated"] for row in comparison["rows"]) else "Reconstruction (common scale)")
        fig.savefig(output / "diagnostics.png", dpi=130)
        plt.close(fig)
        result["comparison"] = str(output / "diagnostics.png")
        write_json(output / 'diagnostics.json', {'display': displays,
            'color_scale': {'minimum': lower, 'maximum': upper, 'units': displays[0]['units']}})
        result['display_metadata'] = str(output / 'diagnostics.json')
    if curves:
        fig, ax = plt.subplots(figsize=(6, 4), layout="constrained")
        for run_id, values in curves:
            ax.plot(range(1, len(values) + 1), values, label=run_id)
        ax.set(xlabel="Iteration", ylabel="Residual", title="SIMULATED residual" if all(row["simulated"] for row in comparison["rows"]) else "Native residual")
        ax.legend(fontsize=8)
        fig.savefig(output / "convergence.png", dpi=130)
        plt.close(fig)
        result["convergence"] = str(output / "convergence.png")
    return result
