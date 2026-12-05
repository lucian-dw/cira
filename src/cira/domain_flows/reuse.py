"""Select completed, compatible stage outputs once at plan confirmation."""

from pathlib import Path
import hashlib
import json

from .models import DatasetPlan, ObservationPlan

SUCCESS = {"succeeded", "reused"}
ACQUISITION_FIELDS = (
    "matlab", "kwave_path", "kwave_backend", "source_frequency_hz",
    "maximum_frequency_hz", "density_kg_per_m3",
)


def case_files(cases):
    files = set()
    for case in cases:
        files.update([case["source"], *case.get("views", {}).values()])
        domain = case.get("problem", {}).get("modality")
        if domain in {"mri", "deconvolution"}:
            from ..resources.imaging_data import referenced_files
            files.update(str(path) for path in referenced_files(case["source"], domain))
        elif domain == "ct":
            catalog = Path(case["source"])
            for entry in json.loads(catalog.read_text(encoding="utf-8"))["cases"]:
                files.update(str(p) for p in (catalog.parent / entry["path"]).rglob("*") if p.is_file())
    return sorted(files)


def output_manifest(paths):
    """Content identity only for scientific outputs consumed by later stages."""
    result = {}
    for path in paths:
        with Path(path).open("rb") as handle:
            result[str(path)] = hashlib.file_digest(handle, "sha256").hexdigest()
    return result


def outputs_unchanged(manifest):
    if not manifest:
        return False
    try:
        return output_manifest(manifest) == manifest
    except OSError:
        return False


def supports_methods(plan, cases):
    required = {domain for method in plan["methods"]
                for domain in (method.get("native_description", {}).get("required_observation_domains")
                               or [plan["observation"]["domain"]])}
    return all(required <= {case.get("problem", {}).get("observation", {}).get("domain"),
                            *case.get("views", {})} for case in cases)


def compatible_stages(plan, parent, records, data_root):
    """A completed workflow alone is not evidence that each stage succeeded."""
    if parent["status"] not in {"completed", "completed_with_failures"}:
        return {}
    old, nodes = parent["plan"], parent["nodes"]
    def auxiliary_identity(value):
        return {name: item["source_identity"] for name, item in value.get("input_files", {}).items()}
    if auxiliary_identity(old) != auxiliary_identity(plan):
        return {}
    if (not plan["binding"].get("source_revision")
            or old["library_id"] != plan["library_id"]
            or DatasetPlan.model_validate(old["dataset"]) != DatasetPlan.model_validate(plan["dataset"])
            or (old.get("binding") or {}).get("source_revision") != plan["binding"].get("source_revision")
            or (old.get("asset") or {}).get("revision") != (plan.get("asset") or {}).get("revision")
            or (plan.get("asset") and (
                not plan["asset"].get("source_identity")
                or (old.get("asset") or {}).get("source_identity") != plan["asset"]["source_identity"]))):
        return {}
    data = nodes.get("data", {})
    if data.get("state") not in SUCCESS or not outputs_unchanged(data.get("outputs")):
        return {}
    before = ObservationPlan.model_validate(old["observation"]).model_dump(mode="json")
    after = plan["observation"]
    def computational_domain(value):
        return max((m["parameters"].get("pml_m") or 0 for m in value["methods"]
                    if m["algorithm_id"] == "fwi_wust"), default=None)
    same_observation = before == after and computational_domain(old) == computational_domain(plan)
    if before["strategy"] != after["strategy"]:
        return {}  # Native preparation also declares the observation physics.
    # Pressure import and surrogate preparation generate their observation in the
    # data step. Regenerating these observations also repeats that native step.
    if "import_pressure" in {before["strategy"], after["strategy"]} and not same_observation:
        return {}
    if plan["regeneration"] == "all" or (
        plan["regeneration"] == "observations" and after["strategy"] != "kwave"
    ):
        return {}
    if after["strategy"] != "kwave" and not supports_methods(plan, data["receipt"]["cases"]):
        return {}
    result = {"stages": ["data"], "data_receipt": data["receipt"], "outputs": dict(data["outputs"])}
    if plan["regeneration"] == "observations":
        return result
    if nodes.get("acquisition", {}).get("state") not in SUCCESS:
        return result
    if before["strategy"] == after["strategy"] == "kwave":
        if any(before[k] != after[k] for k in ACQUISITION_FIELDS):
            return result
        directories, wave_outputs = [], {}
        for i, _ in enumerate(data["receipt"]["cases"]):
            prepare = nodes.get(f"kwave-{i}-prepare", {})
            simulate = nodes.get(f"kwave-{i}-simulate", {})
            directory = Path(simulate.get("output_dir", data_root / "workflows" / parent["id"] / f"kwave-{i}"))
            if (prepare.get("state") not in SUCCESS or simulate.get("state") not in SUCCESS
                    or not outputs_unchanged(simulate.get("outputs"))):
                return result
            directories.append(str(directory))
            wave_outputs.update(simulate["outputs"])
        result["acquisition_directories"] = directories
        result["outputs"].update(wave_outputs)
    elif not same_observation:
        return result
    result["stages"].append("acquisition")
    view = records.get("observation", parent["id"] + "-view")
    if (same_observation and nodes.get("observation", {}).get("state") in SUCCESS
            and view and outputs_unchanged(nodes["observation"].get("outputs"))
            and supports_methods(plan, view["sources"])):
        result["stages"].append("observation")
        result["observation_sources"] = view["sources"]
        result["outputs"].update(nodes["observation"]["outputs"])
    return result


def select_reuse(plan, project_id, records, data_root):
    """Freeze one source and its exact output references; never search at dispatch."""
    if plan["regeneration"] == "all":
        return None
    parent_id = plan.get("parent_workflow_id")
    candidates = ([records.get("workflow", parent_id)] if parent_id else reversed(
        records.list("workflow", filters={"project_id": project_id})))
    best = None
    for parent in candidates:
        if not parent or parent.get("origin") == "study_history":
            continue
        reused = compatible_stages(plan, parent, records, data_root)
        if reused and (best is None or len(reused["stages"]) > len(best["stages"])):
            best = {"source_workflow_id": parent["id"], "source_revision": parent["revision"], **reused}
            if len(reused["stages"]) == 3:
                break
    return best
