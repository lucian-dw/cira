"""Small stable tool schemas; native catalog details load only when requested."""

from pydantic import Field, field_serializer
from typing import Literal
from .backends.parameters import canonical_parameters
from .models import Model
from .agent.registry import ToolSpec
from .domain_flows.models import WorkflowDraft, WorkflowSpec


class CatalogArgs(Model):
    environment_id: str = "local"
    library_id: str | None = None


class DiscoverArgs(CatalogArgs):
    task_type: str | None = Field(default=None, description="Exact task label from the domain index, when declared.")
    query: str = Field(default="", max_length=200, description="Words to match in catalog metadata; no inferred recommendations.")
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=6, ge=1, le=30)


class DescribeArgs(Model):
    library_id: str
    algorithm_id: str
    variant: str | None = None
    environment_id: str = "local"


class WorkflowArgs(Model):
    workflow_id: str


class ReadWorkflowArgs(WorkflowArgs):
    view: Literal["summary", "configuration"] = "summary"


class AttachmentDatasetArgs(Model):
    attachment_id: str
    kind: Literal['property_map', 'nbpslice2d', 'pressure', 'mri_case', 'deconvolution_case', 'fttt_case', 'eit_case']
    array_attachments: dict[str, str] = Field(default_factory=dict, description="For MRI/deconvolution, map every request-relative NPY/NPZ filename to its uploaded attachment ID.")


class ProjectDatasetArgs(Model):
    path: str
    kind: Literal['ct_case', 'mri_case', 'deconvolution_case', 'fttt_case', 'eit_case']


class FollowupArgs(WorkflowArgs):
    patch: dict
    rationale: str
    hypothesis: str = ""
    expected_observations: list[str] = Field(default_factory=list)


class DraftArgs(Model):
    spec: WorkflowSpec = Field(description="Create or update the experiment card. Omitted fields keep baseline defaults (or the saved draft on updates). Use dataset.asset_id from register_attachment_dataset/list_datasets. For NBPslices2D use kind=nbpslice2d: the native reader owns units, spacing, label crop and ring geometry. Grid size and sensor count belong in dataset.shape and dataset.transducers, not solver parameters. Iterations belong in methods[].run_controls.max_iterations.")

    @classmethod
    def model_json_schema(cls, **kwargs):
        # Titles/default values are UI metadata; keep the model's tool contract compact.
        def contract(value):
            if isinstance(value, dict):
                return {k: contract(v) for k, v in value.items() if k not in {"title", "default"}}
            return [contract(v) for v in value] if isinstance(value, list) else value
        return contract(super().model_json_schema(**kwargs))

    @field_serializer("spec")
    def supplied_fields(self, value):
        return value.model_dump(mode="json", exclude_unset=True)

    draft_id: str | None = None
    revision: int | None = None


def register(service, workspace, registry):
    from .domain_flows.service import DomainFlows
    from .domain_flows.reports import recommend
    from .libraries import Libraries
    from .environments import Environments

    flows = DomainFlows(service)
    libs = Libraries(service.settings)

    def add(name, description, model, handler, read=True, *, deferred=True):
        registry.register(
            ToolSpec(
                name,
                description,
                model.model_json_schema,
                handler,
                read,
                False,
                model,
                deferred=deferred,
                group="science",
            )
        )

    def capabilities(environment_id="local", library_id=None):
        env = Environments(service.settings).require(environment_id)
        return {
            "environment": {
                k: env[k] for k in ("environment_id", "display_name", "protocol")
            },
            "algorithms": libs.summary(environment_id, library_id),
        }

    def discover(**args):
        value = libs.discover(**args)
        if "domains" in value:
            value["next_step"] = "Filter discover_algorithms by library_id, task_type or query for candidates."
        elif value["algorithms"]:
            value["next_step"] = value['algorithms'][0].get('next_step') or (
                "Use discover_tools(group='science'), then batch load_tools for native contracts, datasets, "
                "experiment cards and results. Read the contract before configuring."
            )
        else:
            value["next_step"] = "No candidates on this page. Adjust the filters or offset; omit filters to see domain/task labels."
        return value

    def describe(**args):
        from .agent.context import Artifacts

        full = libs.describe(**args)
        value = {
            k: full[k]
            for k in (
                "algorithm_id",
                "library_id",
                "provider_id",
                "environment_id",
                "variant",
                "family",
                "required_observations",
                "required_observation_domains",
                "default_parameters",
                "config_schema",
                "iteration_unit",
                "supported_devices",
                "readiness",
                "runtime_requirements",
                "implemented",
                "dependency_installed",
                "missing_dependencies",
                "python_executable",
                "dependency_install_command",
                "runnable",
                "availability",
                "execution_status",
                "next_step",
                "runtime_status",
                "deployment_blockers",
                "task_types",
                "outputs",
                "input_specs",
                "spatial_dimensions",
                "applicability",
                "unsupported",
                "model_requirements",
                "controls",
                "weights",
                "limitations",
                "source",
                "detail_available",
                "detail_message",
                "catalog_status",
                "catalog_revision",
                "catalog_snapshot_id",
                "source_revision",
            )
            if k in full
        }
        ref = Artifacts(workspace.projects.sessions, workspace.sid, None).spill(
            full, threshold=0
        )
        value["full_reference"] = {k: v for k, v in ref.items() if k != "preview"}
        return value

    def draft(spec, draft_id=None, revision=None):
        old = flows.records.get("draft", draft_id) if draft_id else None
        if old and old["session_id"] != workspace.sid:
            raise PermissionError("Draft belongs to another session")
        previous = WorkflowDraft.saved_fields(old) if old else {}
        from jsonschema import validate
        from jsonschema.exceptions import ValidationError
        library_id = spec.get("library_id", previous.get("library_id", "usct"))
        environment_id = spec.get("environment_id", previous.get("environment_id", "local"))
        for method in spec.get("methods", []):
            parameters = method.get("parameters", {})
            description = libs.configuration(
                library_id, method.get("algorithm_id", "straight_cgls"),
                method.get("variant"), parameters, environment_id,
            )
            schema = description.get("config_schema")
            if description.get("detail_available") is False or not isinstance(schema, dict):
                raise ValueError(description.get("detail_message") or (
                    "Install or attach the selected library on this environment, then read "
                    "describe_catalog_algorithm before configuring the method."
                ))
            parameters = canonical_parameters(parameters, description.get("parameter_aliases", {}))
            method["parameters"] = parameters
            for key, argument in parameters.items():
                field = schema.get("properties", {}).get(key)
                if field is None or field.get("exposure") == "internal":
                    raise ValueError(f"Unknown/internal solver parameter: {key}. Use dataset.shape and dataset.transducers for geometry; methods[].run_controls for stopping. Read describe_catalog_algorithm for solver fields, then resubmit the corrected draft.")
                try:
                    validate(argument, {"$defs": schema.get("$defs", {}), **field})
                except ValidationError as error:
                    raise ValueError(f"parameters.{key}: {error.message}") from error
        for key in ("dataset", "observation"):
            if key in spec and key in previous:
                spec[key] = {**previous[key], **spec[key]}
        if library_id in {"mri", "deconvolution"}:
            from .domain_flows.evaluation import explicit_evaluation_fields
            spec["evaluation_overrides"] = explicit_evaluation_fields(previous, spec)
        value = flows.draft(
            {
                **previous,
                **spec,
                "session_id": workspace.sid,
                "persona_id": workspace.session["settings"]["persona_id"],
            },
            draft_id,
            revision,
        )
        check = flows.validate(value["id"])
        return {
            "draft_id": value["id"],
            "revision": value["revision"],
            "status": "waiting_for_configuration",
            "message": "用户可在对话中的实验配置卡检查并确认。",
            "configuration_check": {"valid": check["valid"], "field_errors": check["field_errors"],
                                    "matrix_size": check["matrix_size"],
                                    "required_seconds": check["reserved_walltime_ceiling"]},
        }

    def owned(workflow_id):
        row = flows.read(workflow_id)
        if row["project_id"] != workspace.project.id:
            raise PermissionError("Workflow belongs to another project")
        if row.get("visibility", "local_sensitive") not in service.settings.model_external_classes:
            raise PermissionError("Workflow visibility excludes this model audience")
        return row

    def read(workflow_id, view="summary"):
        draft = flows.records.get("draft", workflow_id)
        if draft:
            if draft["session_id"] != workspace.sid:
                raise PermissionError("Draft belongs to another session")
            return {"id": draft["id"], "revision": draft["revision"], "status": "draft",
                    "spec": {k: draft[k] for k in WorkflowSpec.model_fields if k in draft}}
        row = owned(workflow_id)
        if view == "summary":
            from .domain_flows.presentation import workflow_summary
            return workflow_summary(row)
        plan = row["plan"]
        dataset, observation = plan["dataset"], plan["observation"]
        evaluation = {k: plan.get(k) for k in
                      ("metric", "data_range", "evaluation_region", "water_tolerance_mps")}
        if plan["library_id"] in {"ct", "fttt", "eit"}:
            # Imported cases define their acquisition geometry.
            dataset = {k: dataset[k] for k in ("kind", "asset_id")}
            dataset["geometry_source"] = {"ct": "frozen_case_catalog", "fttt": "frozen_case_hdf5", "eit": "frozen_eit_case"}[plan["library_id"]]
            dataset["prepared_cases"] = row["nodes"].get("data", {}).get("receipt", {}).get("cases", [])
            observation = {k: observation[k] for k in ("strategy", "domain")}
            evaluation.pop("water_tolerance_mps")
        if plan["library_id"] == "eit":
            evaluation = {"metric": plan["metric"], "evaluation_region": "measurement_mask", "units": "V"}
        return {
            k: row.get(k)
            for k in ("id", "status", "paused", "run_ids", "report_ref", "error")
        } | {
            "dataset": dataset,
            "observation": observation,
            "evaluation": evaluation,
            "methods": [
                {
                    k: m.get(k)
                    for k in (
                        "algorithm_id",
                        "variant",
                        "parameters",
                        "run_controls",
                        "device",
                    )
                }
                for m in row["plan"]["methods"]
            ],
            "results": [
                {
                    k: r.get(k)
                    for k in (
                        "run_id",
                        "algorithm",
                        "variant",
                        "status",
                        "error",
                        "elapsed_seconds",
                        "metrics",
                        "metric_special_values",
                        "regional_metrics",
                        "protocol",
                        "evaluation_reason",
                        "observation_diagnostics",
                        "phase_timings_seconds",
                        "parameter_resolution",
                        "evaluation_status",
                        "stop_reason",
                    )
                }
                for r in (row.get("report") or {}).get("results", [])[:12]
            ],
            "stages": {
                k: {a: v.get(a) for a in ("state", "node_id", "updated", "error")}
                for k, v in row["nodes"].items()
            },
        }

    def follow(workflow_id, patch, rationale, **kwargs):
        owned(workflow_id)
        return recommend(flows, workflow_id, patch, rationale, **kwargs)

    add(
        "discover_algorithms",
        "Discover scientific algorithms on demand. With no filters, list domain/task counts. "
        "Filter by library_id, task_type or query for bounded candidates and readiness; "
        "load describe_catalog_algorithm for a selected method's schema and defaults.",
        DiscoverArgs,
        discover,
        deferred=False,
    )
    add(
        "list_scientific_capabilities",
        "List the complete legacy algorithm summary and host readiness. Prefer discover_algorithms for bounded domain/task discovery; no Study required.",
        CatalogArgs,
        capabilities,
    )
    add(
        "describe_catalog_algorithm",
        "Read one algorithm native schema, defaults, variants and observation requirements. Obtain library_id/algorithm_id/variant from discover_algorithms first.",
        DescribeArgs,
        describe,
    )
    add(
        "list_datasets",
        "List user-registered datasets on this service host.",
        CatalogArgs,
        lambda **_: [row for row in flows.records.list("dataset")
                     if row.get("visibility", "local_sensitive") in service.settings.model_external_classes
                     and row.get("project_id") == workspace.project.id and not row.get("archived")],
    )
    from .data_assets import DataAssets
    def register_dataset(attachment_id, kind, array_attachments=None):
        assets = DataAssets(service.settings)
        item = assets.from_attachment(workspace.sid, attachment_id, kind, array_attachments)
        if kind in {"eit_case", "fttt_case", "nbpslice2d", "mri_case", "deconvolution_case"}:
            item = assets.inspect(item["id"])
        inspection = item.get("inspection", {})
        return {"id": item["id"], "name": item["name"],
                "workflow_dataset": {"kind": kind, "asset_id": item["id"]},
                "inspection": {key: inspection[key] for key in
                    ("case_id", "valid_measurements", "nodes", "triangles", "arrays", "shape", "minimum_mps", "maximum_mps", "preprocessing") if key in inspection}}


    add(
        'register_attachment_dataset',
        'Bind uploaded scientific data to this project without uploading again. '
        'MRI/deconvolution require a request JSON/YAML plus array_attachments mapping its relative filenames to same-session uploaded NPY/NPZ IDs; these are copied into a validated private case. '
        'When the user identifies NBPslices2D, register it directly as nbpslice2d; this checks it using the native reader and returns preprocessing conventions. '
        'Use the returned id as dataset.asset_id in propose_scientific_workflow; property_map needs explicit units, variable and spacing/FOV. This does not execute an experiment.',
        AttachmentDatasetArgs,
        register_dataset,
        False,
    )
    def register_project_dataset(path, kind):
        from .agent.workspace_io import resolve
        project = workspace.projects.project(workspace.project.id)
        if not project.trusted or project.executor_id != "local":
            raise PermissionError("Dataset registration requires a trusted project on this service host")
        source = resolve(project.root_uri, path)
        if kind in {"mri_case", "deconvolution_case"}:
            from .resources.imaging_data import referenced_files
            for member in referenced_files(source, kind.removesuffix("_case")):
                resolve(project.root_uri, str(member))
        item = DataAssets(service.settings).register(
            source_path=str(source), kind=kind, library_id=kind.removesuffix("_case"),
            project_id=project.id, visibility=project.data_class)
        return {"id": item["id"], "name": item["name"],
                "workflow_dataset": {"kind": kind, "asset_id": item["id"]}}

    add(
        "register_project_dataset",
        "Register an EIT water-tank NPZ/HDF5, a first-arrival FTTTCase HDF5, a CT catalog, public CT JSON/YAML request, source CT toy NPZ, or MRI/deconvolution request file inside this trusted local project. CT file requests are converted into private catalogs. "
        "Paths and all imaging array references must stay inside the project/request directory. "
        "Use the returned dataset.asset_id for a workflow draft; registration does not execute a solver.",
        ProjectDatasetArgs,
        register_project_dataset,
        False,
    )
    add(
        "propose_scientific_workflow",
        "Save/update a workflow draft for a configuration card; returns configuration_check with unresolved fields, not a claim that it can run. Use an actual registered dataset id from list_datasets/register_attachment_dataset/register_project_dataset, never a native case id or filename. CT uses dataset.kind=ct_case, existing/line_integral; EIT uses eit_case NPZ or HDF5, existing/boundary_voltage and voltage.rmse; FTTT uses fttt_case HDF5, existing/features; MRI uses mri_case, existing/kspace; deconvolution uses deconvolution_case, existing/image. MRI/deconvolution require explicit request files with input arrays and model metadata; calibration is not a reconstruction workflow. USCT ToF uses features, Born/FWI needs frequency observations. Leave solver parameters empty for native defaults. Total seconds must cover preparation plus methods×seeds×per_run_seconds (omitted totals are sized automatically). Fetch full references only for a specific unresolved field. Ends this turn waiting for user configuration; never authorizes execution.",
        DraftArgs,
        draft,
        False,
    )
    add(
        "read_workflow",
        "Read concise, named experiment results with formatted metrics and source links. Use view=configuration only for parameter inspection, debugging or preparing a changed experiment. A draft_id returns its current editable spec and revision.",
        ReadWorkflowArgs,
        read,
    )
    add(
        "propose_followup",
        "Propose an evidence-linked workflow branch; user acceptance creates a new editable draft.",
        FollowupArgs,
        follow,
        False,
    )
