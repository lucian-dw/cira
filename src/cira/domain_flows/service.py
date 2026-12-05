"""Drafts are model-editable; only the trusted UI confirms immutable plans."""

import json
from contextlib import contextmanager
from pathlib import Path
import time
from jsonschema.exceptions import ValidationError as SchemaError

from ..backends.parameters import canonical_parameters
from ..config import write_json
from ..environments import Environments
from ..host_jobs import HostJobs, command
from ..libraries import Libraries, binding_settings, require_map_command
from ..models import RunProposal
from ..projects import Projects, identifier
from ..scientific_store import Records, StaleRevision
from ..ssh_jobs import TERMINAL
from .compiler import compile_studies
from .models import WorkflowDraft, MethodPlan
from .timeline import timeline_plan
from .reuse import select_reuse, case_files, output_manifest, outputs_unchanged

DONE = {"completed", "completed_with_failures", "failed", "cancelled"}
METRICS = {
    "image.rmse": "root mean squared error",
    "voltage.rmse": "root mean squared error of signed boundary voltages on retained channels",
    "image.psnr": "peak signal-to-noise ratio",
    "image.ssim": "structural similarity index",
}


class InvalidPlan(ValueError):
    def __init__(self, errors):
        super().__init__("Invalid workflow plan")
        self.field_errors = errors


class DomainFlows:
    def __init__(self, service):
        self.service, self.settings, self.records = (
            service,
            service.settings,
            Records(service.settings),
        )
        self.projects = Projects(self.settings)
        self.libraries = Libraries(self.settings)

    def _reusable_task_id(self, task_id):
        """Return task_id only when it refers to an active/non-cancelled, non-stopping task."""
        if not task_id:
            return None
        try:
            task = self.projects.task(task_id)
        except KeyError:
            return None
        return None if task.get("status") in {"cancelled", "completed", "stopping"} else task_id

    def _session_is_stopping(self, sid):
        sessions = self.projects.sessions
        if sessions.stopped(sid) and sessions.stop_status(sid) == "stopping":
            return True
        with sessions.connect() as db:
            return bool(
                db.execute(
                    "SELECT 1 FROM agent_intents WHERE session_id=? AND status='inflight_after_cancel' LIMIT 1",
                    (sid,),
                ).fetchone()
            )

    def draft(self, spec, draft_id=None, expected=None):
        # Defaults are domain-specific. Explicit observation choices remain
        # visible and are rejected by validate(), never silently reinterpreted.
        spec = dict(spec)
        old = self.records.get("draft", draft_id) if draft_id else None
        if spec.get("library_id") == "eit":
            spec["dataset"] = {"kind": "eit_case", **spec.get("dataset", {})}
            spec["observation"] = {"strategy": "existing", "domain": "boundary_voltage", **spec.get("observation", {})}
            spec.setdefault("metric", "voltage.rmse")
            spec.setdefault("evaluation_region", "measurement_mask")
            spec.setdefault("methods", [{"algorithm_id": "lbfgsb_tv", "variant": "cem"}])
            spec.setdefault("objective", "Reconstruct mesh conductivity from boundary voltages")
        if spec.get("library_id") == "fttt":
            spec["dataset"] = {"kind": "fttt_case", **spec.get("dataset", {})}
            spec["observation"] = {"strategy": "existing", "domain": "features", **spec.get("observation", {})}
            spec.setdefault("methods", [{"algorithm_id": "inr"}])
            spec.setdefault("objective", "Reconstruct sound speed from first-arrival travel times")
        if spec.get("library_id") == "ct":
            dataset = dict(spec.get("dataset", {}))
            if dataset.get("kind", "case") == "case":
                dataset["kind"] = "ct_case"
            spec["dataset"] = dataset
            spec["observation"] = {"strategy": "existing", "domain": "line_integral",
                                   **spec.get("observation", {})}
            spec.setdefault("methods", [{"algorithm_id": "fbp", "run_controls": {}}])
        if spec.get("library_id") in {"mri", "deconvolution"}:
            library = spec["library_id"]
            spec["dataset"] = {"kind": library + "_case", **spec.get("dataset", {})}
            spec["observation"] = {"strategy": "existing", "domain": "kspace" if library == "mri" else "image",
                                   **spec.get("observation", {})}
            spec.setdefault("methods", [{"algorithm_id": "cg_sense" if library == "mri" else "richardson_lucy"}])
            spec.setdefault("objective", "Reconstruct " + library + " observations with independent evaluation")
            evaluation = {}
            asset_id = spec["dataset"].get("asset_id")
            asset = self.records.get("dataset", asset_id) if asset_id else None
            if asset and asset.get("library_id") == library:
                from ..resources.imaging_data import read_request
                evaluation = read_request(asset["source_path"], library).get("evaluation", {})
            from .evaluation import apply_imaging_defaults
            apply_imaging_defaults(spec, evaluation, old)
        value = WorkflowDraft.model_validate(spec).model_dump(mode="json")
        if "total_seconds" not in spec:
            value["total_seconds"] = max(value["total_seconds"], value["preparation_seconds"]
                + len(value["methods"]) * len(value["seeds"]) * value["per_run_seconds"])
        dataset = value["dataset"]
        if dataset["kind"] == "nbpslice2d" and dataset["asset_id"]:
            asset = self.records.get("dataset", dataset["asset_id"]) or {}
            convention = asset.get("inspection", {}).get("preprocessing", {})
            if convention:
                dataset.update(dataset_name=convention["sound_speed_variable"],
                               sound_speed_units=convention["source_units"],
                               image_axes=convention["image_axes"],
                               source_spacing_m=[convention["pixel_spacing_m_assumption"]] * 2)
        runtime = (self.libraries.binding(value["library_id"]) or {}).get("external_runtime", {})
        wave = value["observation"]
        if not wave["kwave_path"]:
            wave["kwave_path"] = runtime.get("kwave_path", "")
        if wave["matlab"] == "matlab":
            wave["matlab"] = runtime.get("matlab_executable") or "matlab"
        for method in value["methods"]:
            if method["algorithm_id"] == "fwi_wust":
                method["runtime_root"] = method["runtime_root"] or runtime.get("runtime_root")
                method["matlab_executable"] = method["matlab_executable"] or runtime.get("matlab_executable")
        session = self.projects.session(value["session_id"])
        if value["parent_workflow_id"]:
            parent = self.read(value["parent_workflow_id"])
            if parent["project_id"] != session["project_id"]:
                raise PermissionError("Parent workflow belongs to another project")
        reusable_task_id = self._reusable_task_id(session["active_task_id"])
        value.update(
            project_id=session["project_id"],
            task_id=reusable_task_id,
            status="editing",
        )
        value["environment_id"] = Environments(self.settings).require(
            value["environment_id"]
        )["environment_id"]
        if old and 'evaluation_region' not in old and 'evaluation_region' not in spec:
            value['evaluation_region'] = 'full_image'
        if old and expected is None:
            raise StaleRevision("Supply the draft revision when editing")
        row = self.records.put(
            "draft", draft_id or identifier("draft"), value, expected=expected
        )
        self.records.put("draft_history", row["id"] + "-r" + str(row["revision"]), row)
        self.records.event(
            {**row, "id": row["id"]},
            "workflow.config_requested",
            state="waiting_for_configuration",
        )
        return row

    def validate(self, draft_id, *, snapshot=None, binding=None):
        draft = snapshot if snapshot is not None else self.records.get("draft", draft_id)
        if draft is None:
            raise KeyError(draft_id)
        plan = WorkflowDraft.model_validate(
            WorkflowDraft.saved_fields(draft)
        ).model_dump(mode="json")
        errors = []
        if plan["parent_workflow_id"]:
            parent = self.read(plan["parent_workflow_id"])
            if parent["status"] not in {"completed", "completed_with_failures"}:
                errors.append(
                    {
                        "field": "parent_workflow_id",
                        "message": "Wait for the parent workflow to finish before reusing its results",
                    }
                )
        library = plan["library_id"]
        if library == "ct":
            if plan["dataset"]["kind"] != "ct_case":
                errors.append({"field": "dataset.kind", "message": "CT 需要已登记的 ct_case 投影 catalog"})
            if plan["observation"]["strategy"] != "existing":
                errors.append({"field": "observation.strategy", "message": "CT 使用已有线积分投影，不能生成 USCT 走时观测"})
            if plan["observation"]["domain"] != "line_integral":
                errors.append({"field": "observation.domain", "message": "CT 观测域必须为 line_integral"})
        if (library == "eit") != (plan["metric"] == "voltage.rmse"):
            errors.append({"field": "metric", "message": "Choose boundary-voltage RMSE for EIT and an image metric for image evaluation"})
        if library != "eit" and plan["evaluation_region"] == "measurement_mask":
            errors.append({"field": "evaluation_region", "message": "The retained-electrode measurement mask applies to EIT"})
        if library in {"mri", "deconvolution", "fttt", "eit"}:
            domains = {"mri": "kspace", "deconvolution": "image", "fttt": "features", "eit": "boundary_voltage"}
            for field, expected in (("dataset.kind", library + "_case"),
                                    ("observation.strategy", "existing"),
                                    ("observation.domain", domains[library])):
                section, key = field.split(".")
                if plan[section][key] != expected:
                    errors.append({"field": field, "message": "Imaging workflows require " + expected})
            if plan["evaluation_region"] == "foreground":
                errors.append({"field": "evaluation_region", "message": "Use the retained electrode measurements" if library == "eit" else "Imaging workflows require full_image evaluation"})
            modes = {"magnitude", "complex"} if library == "mri" else {"real"}
            if plan["evaluation_mode"] not in modes:
                errors.append({"field": "evaluation_mode", "message": "Choose " + "/".join(sorted(modes))})
            if plan["evaluation_mode"] == "complex" and plan["metric"] == "image.ssim":
                errors.append({"field": "metric", "message": "Complex MRI evaluation supports RMSE/PSNR, not SSIM"})
        binding = binding if binding is not None else self.libraries.binding(library)
        if not binding or binding.get("status") != "ready":
            errors.append(
                {
                    "field": "library_id",
                    "code": "capability_missing",
                    "message": "Install or verify the selected library",
                }
            )
        asset = (
            self.records.get("dataset", plan["dataset"]["asset_id"])
            if plan["dataset"]["asset_id"]
            else None
        )
        if plan["dataset"]["kind"] != "synthetic" and not asset:
            errors.append(
                {"field": "dataset.asset_id", "message": "Select a registered dataset"}
            )
        existing_domains = None
        imaging_request = None
        if asset:
            from ..data_assets import validated_source
            try:
                source = validated_source(asset["source_path"], asset["kind"], library)
                asset = {**asset, "source_path": str(source)}
                if library in {"mri", "deconvolution"}:
                    from ..resources.imaging_data import read_request
                    imaging_request = read_request(source, library)
                elif library == "ct":
                    for entry in json.loads(source.read_text(encoding="utf-8"))["cases"]:
                        metadata = json.loads((source.parent / entry["path"] / "case.json").read_text(encoding="utf-8"))
                        bounds = plan["dataset"]["public_image_bounds"] or metadata.get("public_image_bounds")
                        if bounds is not None and (len(bounds) != 2 or not bounds[0] < bounds[1]):
                            errors.append({"field": "dataset.public_image_bounds", "message": "公共取值范围必须是递增的两个数；该范围不会自动施加为优化约束"})
                            break
                elif asset["kind"] == "case" and plan["observation"]["strategy"] == "existing":
                    import h5py
                    from ..backends.io import h5node

                    with h5py.File(source, "r") as handle:
                        measurement = h5node(handle, "measurement")
                        domain = measurement.attrs["domain"]
                        existing_domains = {domain}
                        if domain == "frequency":
                            has_delays = h5node(measurement, "delta_tof_s", optional=True) is not None
                            can_pick = plan["observation"]["pulse_duration_s"] and all(
                                h5node(measurement, name, optional=True) is not None
                                for name in ("time_data", "water_reference_time", "time_axis_s")
                            )
                            if has_delays or can_pick:
                                existing_domains.add("features")
            except (OSError, ValueError, KeyError, TypeError) as error:
                errors.append({"field":"dataset.asset_id", "message":str(error)})
        if asset and asset.get("project_id") not in {None, draft["project_id"]}:
            errors.append({"field": "dataset.asset_id", "message": "Dataset belongs to another project"})
        if asset and asset["visibility"] == "private_test":
            errors.append({"field": "dataset.asset_id", "message": "Private test data cannot be used for exploratory workflows"})
        if asset and asset["library_id"] != library:
            errors.append(
                {"field": "dataset.asset_id", "message": "Dataset/backend mismatch"}
            )
        dataset = plan["dataset"]
        if asset and asset["kind"] != dataset["kind"] and plan["observation"]["strategy"] != "import_pressure":
            errors.append({"field": "dataset.asset_id", "message": "Dataset type does not match the registered asset"})
        if dataset["kind"] == "property_map":
            if library == "usct" and binding and binding.get("status") == "ready":
                try:
                    require_map_command(binding, "data", "prepare", "--dataset", "property_map")
                except ValueError as error:
                    errors.append({"field": "dataset.kind", "code": "capability_missing", "message": str(error)})
            if (dataset["source_spacing_m"] is None) == (dataset["field_of_view_m"] is None):
                errors.append({"field": "dataset.source_spacing_m",
                               "message": "Declare source spacing or source field of view, not both"})
            for name in ("source_spacing_m", "field_of_view_m"):
                if dataset[name] is not None and any(v <= 0 for v in dataset[name]):
                    errors.append({"field": "dataset." + name, "message": "Physical dimensions must be positive"})
            if asset and Path(asset["source_path"]).suffix.lower() == ".mat" and not dataset["dataset_name"]:
                errors.append({"field": "dataset.dataset_name", "message": "Select the MAT sound-speed variable"})
        if plan["dataset"]["kind"] == "openbreastus" and (
            not plan["dataset"]["files"]
            or not (plan["dataset"]["source_spacing_m"] or plan["dataset"]["spacing_m"])
            or not plan["dataset"]["dataset_name"]
        ):
            errors.append(
                {
                    "field": "dataset",
                    "message": "Confirm volume files, slice axes, dataset name and spacing",
                }
            )
        if (
            plan["observation"]["strategy"] == "kwave"
            and not plan["observation"]["kwave_path"]
        ):
            errors.append(
                {
                    "field": "observation.kwave_path",
                    "message": "Select the k-Wave installation",
                }
            )
        if plan["observation"]["strategy"] == "kwave":
            wave = plan["observation"]
            import shutil
            if not shutil.which(wave["matlab"]):
                errors.append({"field": "observation.matlab", "message": "请选择此服务器上的 MATLAB 可执行文件"})
            if wave["kwave_path"] and not (Path(wave["kwave_path"]) / "kWaveGrid.m").is_file():
                errors.append({"field": "observation.kwave_path", "message": "所选目录中未找到 kWaveGrid.m"})
            frequencies = wave["frequencies_hz"]
            if (wave["source_frequency_hz"] > wave["maximum_frequency_hz"]
                    or not frequencies or any(
                        not 0 < f <= wave["maximum_frequency_hz"] for f in frequencies
                    )):
                errors.append({
                    "field": "observation.frequencies_hz",
                    "message": "Source and extraction frequencies must be positive and within the simulated maximum frequency",
                })
            lo, hi = wave["speed_bounds_mps"]
            if not 0 < lo <= plan["dataset"]["reference_sound_speed_mps"] <= hi:
                errors.append({
                    "field": "observation.speed_bounds_mps",
                    "message": "Arrival speed bounds must be positive and contain the reference sound speed",
                })
        for index, method in enumerate(plan["methods"]):
            try:
                if method["algorithm_id"] == "fwi_wust":
                    for name, label in (("sound_speed_bounds_mps", "声速边界"), ("pml_m", "PML 厚度")):
                        if method["parameters"].get(name) is None:
                            errors.append({"field": f"methods.{index}.parameters.{name}", "message": "请设置 FWI 的" + label})
                    import shutil
                    if not method["runtime_root"] or not (Path(method["runtime_root"]) / "Runtime/python/wust_runtime.py").is_file():
                        raise ValueError("请在 USCT 算法库中关联 WUST 运行时")
                    if not method["matlab_executable"] or not shutil.which(method["matlab_executable"]):
                        raise ValueError("请关联 MATLAB 可执行文件")
                if imaging_request is not None and method["variant"] is None:
                    model = imaging_request["model"]
                    method["variant"] = model["sampling" if library == "mri" else "boundary"]
                desc = self.libraries.configuration(
                    library, method["algorithm_id"], method["variant"], method["parameters"],
                    # A legacy catalog upgrade must not advance the captured binding revision.
                    **({"binding": binding} if binding else {}),
                )
                if desc.get("detail_available") is False:
                    raise ValueError(desc.get('detail_message') or "Install or verify the selected library before configuring a method")
                if desc.get("deployment_blockers"):
                    raise ValueError("; ".join(desc["deployment_blockers"]))
                if desc.get('missing_dependencies'):
                    raise ValueError(desc['next_step'])
                devices = desc.get("supported_devices", ["cpu"])
                if method["device"] not in devices:
                    errors.append({"field": f"methods.{index}.device",
                                   "message": "此算法支持的计算设备：" + "、".join(d.upper() for d in devices)})
                    continue
                if library in {"ct", "fttt"} and method["device"] == "cuda" and (binding or {}).get("gpu_status") != "ready":
                    raise ValueError("请在所选算法库中选择 CUDA 目标并验证运行环境")
                if library == "fttt" and method["device"] == "cuda" and not self.settings.resource_gpu_devices:
                    errors.append({"field": f"methods.{index}.device", "message":
                        "请在工作台配置的 resource_gpu_devices 中指定可用于实验的 GPU 编号，重启工作台后运行；也可选择 CPU。"})
                    continue
                if (
                    method["device"].startswith("cuda")
                    and method["algorithm_id"] == "born"
                    and binding
                    and binding.get("gpu_status") == "unavailable"
                ):
                    raise ValueError(
                        "CUDA environment is not ready: "
                        + binding["gpu_probe"]["error"]
                    )
                if library in {"mri", "deconvolution"}:
                    task_types = desc.get("task_types") or ["reconstruction"]
                    if not set(task_types) & {"reconstruction", "blind_deconvolution"}:
                        raise ValueError("Calibration outputs need a dedicated calibration workflow")
                    if imaging_request is not None:
                        from ..backends.imaging import validate_model
                        validate_model(desc, imaging_request['model'])
                        request_type = imaging_request.get("task_type", "reconstruction")
                        if request_type not in task_types:
                            raise ValueError("Selected algorithm does not support the request file task_type: " + request_type)
                method["variant"] = desc["variant"]
                if desc.get("iteration_unit") == "closed_form_reconstruction":
                    method["run_controls"].pop("max_iterations", None)
                required = desc.get("required_observation_domains", [])
                strategy = plan["observation"]["strategy"]
                if existing_domains is not None:
                    if required and not existing_domains.intersection(required):
                        errors.append({
                            "field": f"methods.{index}.observation",
                            "message": f"已有算例提供 {', '.join(sorted(existing_domains))}；此方法需要 "
                                       f"{', '.join(required)}，请选择相应观测的算例或准备观测数据",
                        })
                elif required and plan["observation"]["domain"] not in required and not (
                    strategy in {"kwave", "import_pressure"} and required[0] in {"features", "frequency"}
                ):
                    errors.append({
                        "field": f"methods.{index}.observation",
                        "message": "请选择与方法匹配的频域声压或 ToF 走时观测",
                    })
                from jsonschema import validate

                defaults = desc.get("default_parameters", {})
                schema = desc.get("config_schema", {})
                fields = schema.get("properties", {})
                method["parameters"] = canonical_parameters(method["parameters"], desc.get("parameter_aliases", {}))
                parameter_path = f"methods.{index}.parameters"
                for key, value in method["parameters"].items():
                    parameter_path = f"methods.{index}.parameters.{key}"
                    field = fields.get(key)
                    if field is None or field.get("exposure") == "internal":
                        raise ValueError("Unavailable/internal parameter: " + key)
                    if (
                        field.get("exposure") == "advanced"
                        and key not in method["advanced"]
                    ):
                        raise ValueError(
                            "Advanced parameter needs explicit confirmation: " + key
                        )
                    validate(value, {"$defs": schema.get("$defs", {}), **field})
                method["origin_by_field"] = {
                    **{k: "native_default" for k in defaults},
                    **{
                        k: method["origin_by_field"].get(k, "user_override")
                        for k in method["parameters"]
                    },
                }
                method["parameters"] = {**defaults, **method["parameters"]}
                parameter_path = f"methods.{index}.parameters"
                validate(method["parameters"], schema)
                method["native_description"] = {
                    k: desc.get(k)
                    for k in (
                        "algorithm_id",
                        "variant",
                        "iteration_unit",
                        "required_observations",
                        "required_observation_domains",
                        "runtime_requirements",
                    )
                }
            except SchemaError as e:
                errors.append({"field": parameter_path, "message": e.message})
            except (ValueError, KeyError, RuntimeError) as e:
                errors.append({"field": f"methods.{index}", "message": str(e)})
        count = len(plan["methods"]) * len(plan["seeds"])
        if (
            plan["preparation_seconds"] + count * plan["per_run_seconds"]
            > plan["total_seconds"]
        ):
            errors.append(
                {
                    "field": "total_seconds",
                    "message": "Total wall-time allocation is smaller than preparation plus solver allocations",
                }
            )
        plan.update(
            binding={k: v for k, v in binding.items() if k != "algorithms"}
            if binding
            else None,
            asset=asset,
            execution_profile=self.settings.execution,
        )
        return {
            "valid": not errors,
            "field_errors": errors,
            "draft_id": draft_id,
            "revision": draft["revision"],
            "plan_ref": draft_id + ":" + str(draft["revision"]),
            "plan": plan,
            "matrix_size": count,
            "reserved_walltime_ceiling": plan["preparation_seconds"]
            + count * plan["per_run_seconds"],
        }

    def confirm(self, draft_id, revision):
        # The submitted revision is also the lock/idempotency identity. Repeated
        # clicks and response recovery cannot freeze or launch another plan.
        with self._control_lock(self.submission_id(draft_id, revision)):
            return self._confirm(draft_id, revision)

    def _confirm(self, draft_id, revision):
        key = self.submission_id(draft_id, revision)
        existing = self.records.get("workflow", key)
        if existing:
            return existing
        draft = self.records.get("draft", draft_id)
        if draft is None or draft["revision"] != revision:
            raise StaleRevision("stale_revision: confirm the displayed revision")
        validation = self.validate(draft_id, snapshot=draft)
        if not validation["valid"]:
            raise InvalidPlan(validation["field_errors"])
        if self.settings.execution not in {"local-trusted", "linux-bwrap"}:
            raise ValueError(
                "Select and confirm an execution profile in environment settings"
            )
        plan = validation["plan"]
        if validation["revision"] != revision or plan["execution_profile"] != self.settings.execution:
            raise StaleRevision("stale_revision: confirmation inputs changed")
        checks = [("draft", draft_id, revision)]
        binding = plan.get("binding")
        if binding:
            frozen = self.libraries.freeze_binding(binding)
            if frozen.get("catalog_snapshot"):
                checked = self.validate(draft_id, snapshot=draft, binding=frozen)
                if not checked["valid"]:
                    raise InvalidPlan(checked["field_errors"])
                if checked["plan"]["methods"] != plan["methods"]:
                    raise StaleRevision("Capability contract changed; review the method configuration before confirming again")
                from ..experiments.native import selected_binding
                frozen = selected_binding(frozen, [
                    (plan["library_id"], method["algorithm_id"], method["variant"])
                    for method in plan["methods"]
                ])
            plan["binding"] = frozen
            checks.append(("binding", binding["library_id"], binding.get("revision", 0)))
        if plan.get("asset"):
            checks.append(("dataset", plan["asset"]["id"], plan["asset"]["revision"]))
        from .inputs import freeze_input
        plan["asset"] = freeze_input(plan["asset"], plan["dataset"], plan["library_id"],
                                     self.settings.data_root / "workflows" / key)
        plan["input_files"] = {}
        if plan["observation"]["strategy"] == "import_pressure" and plan["observation"]["grid_file"]:
            plan["input_files"]["grid_file"] = freeze_input(
                {"source_path": plan["observation"]["grid_file"]}, {"files": []}, "usct",
                self.settings.data_root / "workflows" / key,
            )
        plan["reuse"] = select_reuse(plan, draft["project_id"], self.records, self.settings.data_root)
        if plan["reuse"]:
            parent = self.records.get("workflow", plan["reuse"]["source_workflow_id"])
            if self._reuses_reconstruction(plan, parent):
                plan["reuse"]["reconstruction_run_ids"] = list(parent["run_ids"])
            checks.append(("workflow", plan["reuse"]["source_workflow_id"], plan["reuse"]["source_revision"]))
        plan.update(
            authorization_ref="user-confirmed:" + validation["plan_ref"],
            plan_ref=validation["plan_ref"],
        )
        if self._session_is_stopping(draft["session_id"]):
            raise ValueError("当前会话正在停止上一任务，请等待停止完成后再确认实验")
        reusable_task_id = self._reusable_task_id(draft.get("task_id"))
        allocated_new_task = reusable_task_id is None
        task_id = reusable_task_id or identifier("task")
        try:
            row = self.records.put(
                "workflow",
                key,
                {
                    "plan": plan,
                    "timeline_plan": timeline_plan(plan),
                    "draft_id": draft_id,
                    "draft_revision": revision,
                    "project_id": draft["project_id"],
                    "session_id": draft["session_id"],
                    "task_id": task_id,
                    "status": "ready",
                    "visibility": (plan["asset"] or {}).get(
                        "visibility", "synthetic_public"
                    ),
                    "paused": False,
                    "control_epoch": 0,
                    "started": time.time(),
                    "nodes": {},
                    "study_ids": [],
                    "run_ids": [],
                },
                expected=0,
                checks=checks,
            )
        except StaleRevision:
            existing = self.records.get("workflow", key)
            if existing:
                return existing
            raise
        if allocated_new_task:
            self.projects.start_task(
                draft["session_id"], plan["objective"], task_id=task_id
            )
        self.projects.sessions.clear_stop(draft["session_id"])
        self.records.event(
            row,
            "workflow.confirmed",
            state="ready",
            refs=[{"kind": "plan", "id": plan["plan_ref"]}],
        )
        return row

    @staticmethod
    def submission_id(draft_id, revision):
        if not isinstance(revision, int) or isinstance(revision, bool) or revision < 1:
            raise ValueError("revision must be a positive integer")
        return "flow-" + draft_id.removeprefix("draft-") + "-r" + str(revision)

    def submission(self, draft_id, revision):
        return self.records.get("workflow", self.submission_id(draft_id, revision))

    def read(self, key):
        row = self.records.get("workflow", key)
        if row is None:
            raise KeyError(key)
        return row

    @contextmanager
    def _control_lock(self, key):
        # Serialize only dispatch handoff/control intent, never solver lifetime or
        # a database transaction. File lock coordinates separate worker processes.
        from ..filelock import lock_file
        directory = self.settings.workspace / "workflow-locks"
        directory.mkdir(parents=True, exist_ok=True)
        if Path(key).name != key:
            raise ValueError("Invalid workflow identity")
        name = key + ".lock"
        with (directory / name).open("a") as handle:
            lock_file(handle)
            yield

    def save(self, row):
        value = self.records.put("workflow", row["id"], row, expected=row["revision"])
        row.clear()
        row.update(value)
        return row

    def _dispatch_check(self, row):
        current = self.read(row["id"])
        if (current["revision"] != row["revision"] or current["paused"]
                or current["status"] in DONE | {"cancelling"}):
            raise StaleRevision("workflow_control_changed: reload before dispatch")

    def control(self, key, action):
        if action not in {"pause", "resume", "cancel"}:
            raise ValueError("Unknown workflow control")
        with self._control_lock(key):
            # Worker writes are CAS guarded; retry a control intent against its
            # fresh row rather than overwriting intervening evidence.
            while True:
                row = self.read(key)
                if row["status"] in {"completed", "completed_with_failures", "cancelled"}:
                    return row
                if row["status"] == "cancelling":
                    break
                row["control_epoch"] = row.get("control_epoch", 0) + 1
                if action == "cancel":
                    row.update(status="cancelling", cancel_requested_at=time.time())
                else:
                    row["paused"] = action == "pause"
                    if action == "resume" and row["status"] == "failed":
                        row["status"] = "ready"
                        row.pop("error", None)
                        for name, node in list(row["nodes"].items()):
                            if node["state"] != "failed":
                                continue
                            if node.get("job_id"):
                                attempt = node.get("attempt_id", 1) + 1
                                history = node.get("attempts", []) + [
                                    {k: v for k, v in node.items() if k != "attempts"}
                                ]
                                row["nodes"][name] = {
                                    "node_id": name, "state": "pending", "attempt_id": attempt,
                                    "job_id": key + "-" + name + "-a" + str(attempt),
                                    "attempts": history,
                                }
                            else:
                                row["nodes"].pop(name)
                try:
                    self.save(row)
                    break
                except StaleRevision:
                    continue
            if row["status"] != "cancelling":
                for sid in row["study_ids"]:
                    try:
                        state = self.service.store.state(sid)
                    except KeyError:
                        continue  # Reserved compilation identity, not created yet.
                    state.paused = row["paused"]
                    self.service.store.save_state(state)
        self.records.event(row, "workflow." + action, state=row["status"])
        return self._cancel_pending(row) if row["status"] == "cancelling" else row

    def _cancel_pending(self, row):
        pending = []
        for node in row["nodes"].values():
            if node.get("job_id") and node["state"] == "running":
                try:
                    receipt = HostJobs(self.settings, row["id"]).cancel(node["job_id"])
                    node["cancel_receipt"] = receipt
                    if receipt["status"] not in TERMINAL:
                        pending.append(node["job_id"])
                    else:
                        node["state"] = receipt["status"]
                except (OSError, ValueError, RuntimeError, KeyError) as error:
                    # Missing/uncertain handoff is not proof of process termination.
                    pending.append(node["job_id"])
                    node["cancel_error"] = str(error)
        for rid in row["run_ids"]:
            try:
                result = self.service.get(rid)
            except (KeyError, ValueError):
                # A compiled proposal has no process until submit; the dispatch
                # lock + cancelling state now prevents its initial submission.
                continue
            if result["status"] not in {"completed", "failed", "cancelled"}:
                try:
                    self.service.cancel(rid)
                    result = self.service.get(rid)
                except (OSError, ValueError, RuntimeError, KeyError):
                    pending.append(rid)
                    continue
                if result["status"] not in {"completed", "failed", "cancelled"}:
                    pending.append(rid)
        row["cancel_pending"] = pending
        if not pending:
            row.update(status="cancelled", ended=time.time())
            for node in row["nodes"].values():
                if node["state"] in {"running", "waiting_for_job", "resource_wait"}:
                    node.update(state="cancelled", updated=row["ended"])
        try:
            return self.save(row)
        except StaleRevision:
            return self.read(row["id"])

    def node(self, row, key, state, **receipt):
        previous = row["nodes"].get(key, {})
        row["nodes"][key] = {
            **previous,
            "node_id": key,
            "state": state,
            "updated": time.time(),
            **receipt,
        }
        self.save(row)
        if previous.get("state") != state:
            self.records.event(
                row,
                "stage."
                + (
                    "completed"
                    if state in {"succeeded", "reused", "completed_with_failures"}
                    else "failed"
                    if state == "failed"
                    else "started"
                ),
                node_id=key,
                state=state,
                refs=receipt.get("refs", []),
            )

    def _command(self, row, key, argv, *, output, source=None, gpu=False):
        jobs = HostJobs(self.settings, row["id"])
        node = row["nodes"].get(key, {})
        if node.get("state") in {"succeeded", "reused"}:
            return True
        job_id = node.get("job_id", row["id"] + "-" + key)
        with self._control_lock(row["id"]):
            self._dispatch_check(row)
            if node.get("state") != "running":
                self.node(
                    row, key, "running", job_id=job_id,
                    attempt_id=node.get("attempt_id", 1),
                    command=[str(v) for v in argv],
                )
            receipt = jobs.run(
                "local", job_id=job_id, command=command(argv), cwd=str(output),
                timeout_seconds=row["plan"]["preparation_seconds"],
                wait_seconds=0, gpu=gpu,
            )
        self.node(
            row,
            key,
            "succeeded"
            if receipt["status"] == "completed"
            else "failed"
            if receipt["status"] in TERMINAL
            else "running",
            receipt=receipt,
        )
        if receipt["status"] in TERMINAL and receipt["status"] != "completed":
            row.update(status="failed", error=receipt)
            self.save(row)
        return receipt["status"] == "completed"

    def advance(self, key):
        row = self.read(key)
        current_node = None

        def mark(node_id):
            nonlocal current_node
            current_node = node_id

        try:
            return self._advance(row, mark)
        except StaleRevision:
            raise
        except Exception as error:
            saved = self.read(key)
            if saved["revision"] != row["revision"] or saved["status"] in DONE | {"cancelling"} or saved["paused"]:
                return saved
            saved.update(status="failed", error=str(error))
            if current_node is None:
                return self.save(saved)
            self.node(saved, current_node, "failed", error=str(error))
            return saved

    def _advance(self, row, mark):
        key = row["id"]
        if row["status"] == "cancelling":
            return self._cancel_pending(row)
        if row["status"] in DONE or row["paused"]:
            return row
        plan = row["plan"]
        if time.time() - row["started"] > plan["total_seconds"]:
            row = self.control(key, "cancel")
            row["error"] = "Confirmed total wall-time exceeded; completed evidence is preserved"
            if row["status"] == "cancelled":
                row["status"] = "failed"
            return self.save(row)
        mark("data")
        binding = plan["binding"]
        root = self.settings.data_root / "workflows" / key
        root.mkdir(parents=True, exist_ok=True)
        script = Path(__file__).parents[1] / "resources/scientific_data.py"
        reuse = plan.get("reuse") or {}
        if reuse and "data" not in row["nodes"] and not outputs_unchanged(reuse["outputs"]):
            row.update(status="failed", error="Confirmed stage outputs changed or disappeared; review and confirm a new draft.")
            self.node(row, "data", "failed", error=row["error"])
            return self.read(key)
        source_id = reuse.get("source_workflow_id")
        parent = self.records.get("workflow", source_id) if source_id else None
        reusable = "observation" in reuse.get("stages", [])
        wave_reusable = "acquisition_directories" in reuse
        if "reconstruction_run_ids" in reuse or (
            "timeline_plan" not in row and self._reuses_reconstruction(plan, parent)
        ):
            return self._reevaluate(row, parent, mark)
        if "data" in reuse.get("stages", []) and "data" not in row["nodes"]:
            self.node(row, "data", "reused", receipt=reuse["data_receipt"],
                      outputs=parent["nodes"]["data"]["outputs"], source_workflow=source_id)
        if "data" not in row["nodes"] or row["nodes"]["data"]["state"] not in {
            "succeeded",
            "reused",
        }:
            request = {
                "plan": plan,
                "source_path": (plan["asset"] or {}).get("source_path"),
                "output": str(root),
                "checkout": (binding["source_path"] if binding.get("source_manifest") else binding.get("source_checkout", binding["source_path"])),
            }
            path = root / "request.json"
            write_json(path, request)
            if not self._command(
                row, "data", [binding["python_executable"], script, path], output=root
            ):
                return self.read(key)
            data = json.loads((root / "receipt.json").read_text(encoding="utf-8"))
            self.node(row, "data", "succeeded", receipt=data, outputs=output_manifest(case_files(data["cases"])))
        data = row["nodes"]["data"]["receipt"]
        if "cases" not in data:
            data = json.loads((root / "receipt.json").read_text(encoding="utf-8"))
            self.node(row, "data", "succeeded", receipt=data, outputs=output_manifest(case_files(data["cases"])))
        if plan["observation"]["strategy"] == "kwave" and reusable:
            for index, directory in enumerate(reuse["acquisition_directories"]):
                for phase in ("prepare", "simulate", "extract"):
                    node_id = f"kwave-{index}-{phase}"
                    mark(node_id)
                    if node_id not in row["nodes"]:
                        self.node(row, node_id, "reused", source_workflow=source_id, output_dir=directory,
                                  outputs=parent["nodes"][node_id].get("outputs"))
            data = {
                **data,
                "cases": reuse["observation_sources"],
                "physics_scope": "kwave_2d_lossless_constant_density",
            }
        elif plan["observation"]["strategy"] == "kwave":
            extracted = []
            for index, case in enumerate(data["cases"]):
                mark(f"kwave-{index}-prepare")
                output = root / ("kwave-" + str(index))
                output.mkdir(exist_ok=True)
                acquisition_directory = (
                    Path(reuse["acquisition_directories"][index]) if wave_reusable else output
                )
                for phase in ("prepare", "simulate", "extract"):
                    node_id = "kwave-" + str(index) + "-" + phase
                    mark(node_id)
                    if (
                        wave_reusable
                        and phase != "extract"
                        and node_id not in row["nodes"]
                    ):
                        self.node(
                            row,
                            node_id,
                            "reused",
                            source_workflow=source_id,
                            output_dir=str(acquisition_directory),
                            outputs=parent["nodes"][node_id].get("outputs"),
                        )
                    if row["nodes"].get(node_id, {}).get("state") in {
                        "succeeded",
                        "reused",
                    }:
                        continue
                    self.node(
                        row,
                        "observation" if phase == "extract" else "acquisition",
                        "running",
                    )
                    request = {
                        "plan": plan,
                        "source_path": case["source"],
                        "output": str(output),
                        "checkout": (binding["source_path"] if binding.get("source_manifest") else binding.get("source_checkout", binding["source_path"])),
                        "action": "kwave_" + phase,
                        "acquisition_directory": str(acquisition_directory),
                        "case_file": key + "-pressure.h5",
                    }
                    file = output / (phase + ".json")
                    write_json(file, request)
                    if not self._command(
                        row,
                        node_id,
                        [binding["python_executable"], script, file],
                        output=output,
                        gpu=phase == "simulate" and plan["observation"].get("kwave_backend", "cpu") == "gpu",
                    ):
                        return self.read(key)
                    self.node(
                        row, node_id, "succeeded", output_dir=str(acquisition_directory),
                        **({"outputs": output_manifest([acquisition_directory / "pressure.mat",
                                                       acquisition_directory / "manifest.json"])}
                           if phase == "simulate" else {}),
                    )
                mark(f"kwave-{index}-extract")
                extracted += json.loads((output / "receipt.json").read_text(encoding="utf-8"))["cases"]
            data = {
                **data,
                "cases": extracted,
                "physics_scope": "kwave_2d_lossless_constant_density",
            }
        if plan["observation"]["strategy"] == "kwave":
            mark("observation")
            failed_qc = [case.get("simulation_qc") for case in data["cases"]
                         if (case.get("simulation_qc") or {}).get("passed") is not True]
            if failed_qc:
                row.update(status="failed", error="k-Wave QC failed or is missing; inversion was not submitted.")
                self.node(row, "observation", "failed", error=row["error"], simulation_qc=failed_qc)
                return self.read(key)
        if row["nodes"].get("acquisition", {}).get("state") not in {
            "succeeded",
            "reused",
        }:
            mark("acquisition")
            acquisition = self.records.put(
                "acquisition",
                key + "-acquisition",
                {
                    "dataset": plan["dataset"],
                    "project_id": row["project_id"],
                    "visibility": row.get("visibility", "synthetic_public"),
                    "origin": data["physics_scope"],
                    "cases": data["cases"],
                    "environment_id": plan["environment_id"],
                },
            )
            self.node(
                row,
                "acquisition",
                "reused"
                if "acquisition" in reuse.get("stages", [])
                else "succeeded",
                refs=[{"kind": "acquisition", "id": acquisition["id"]}],
                source_workflow=source_id if "acquisition" in reuse.get("stages", []) else None,
            )
        if row["nodes"].get("observation", {}).get("state") not in {
            "succeeded",
            "reused",
        }:
            mark("observation")
            view = self.records.put(
                "observation",
                key + "-view",
                {
                    "acquisition_id": key + "-acquisition",
                    "project_id": row["project_id"],
                    "visibility": row.get("visibility", "synthetic_public"),
                    "config": plan["observation"],
                    "sources": data["cases"],
                },
            )
            self.node(
                row,
                "observation",
                "reused" if reusable else "succeeded",
                refs=[{"kind": "observation", "id": view["id"]}],
                outputs=output_manifest(case_files(data["cases"])),
                source_workflow=source_id if reusable else None,
            )
        if not row.get("compilation_complete", bool(row["run_ids"])):
            mark("validate")
            self._compile_studies(row, data["cases"])
        if row["nodes"].get("validate", {}).get("state") not in {"succeeded", "reused"}:
            mark("validate")
            self.node(row, "validate", "running")
            receipts = []
            for sid, rid in zip(row["study_ids"], row["run_ids"]):
                receipts.append(
                    self.service.validate(
                        sid, RunProposal.model_validate(row["proposals"][rid])
                    )
                )
            self.node(row, "validate", "succeeded", receipts=receipts)
        for sid, rid in zip(row["study_ids"], row["run_ids"]):
            mark("validate")
            proposal = RunProposal.model_validate(row["proposals"][rid])
            prepared = self.service._prepare_batch(sid, [proposal])
            mark("reconstruct")
            with self._control_lock(row["id"]):
                self._dispatch_check(row)
                self.service.submit(
                    sid,
                    proposal,
                    session_id=row["session_id"],
                    _prepared=prepared,
                )
                if "reconstruct" not in row["nodes"]:
                    self.node(row, "reconstruct", "running")
        from .traces import reached_evaluation

        results = [self.service.get(rid) for rid in row["run_ids"]]
        reconstructed = [reached_evaluation(item) for item in results]
        if any(
            r["status"] not in {"completed", "failed", "cancelled"} for r in results
        ):
            if all(reconstructed) and "evaluate" not in row["nodes"]:
                self.node(row, "reconstruct", "succeeded")
                self.node(row, "evaluate", "running")
            row.update(status="waiting_for_job")
            self.save(row)
            return row
        for item, solver_done in zip(results, reconstructed):
            if item["status"] == "failed" and solver_done:
                result = item["result"]
                result["evaluation_status"] = "invalid"
                result["validation"].update(evaluation_status="invalid", reason=result["error"] or result["stop_reason"])
        self.node(
            row,
            "reconstruct",
            "succeeded" if all(reconstructed) else "completed_with_failures",
            results=results,
        )
        mark("evaluate")
        self._record_evaluation(row, results)
        from .reports import finish

        mark("report")
        return finish(self, row, results)

    def _reuses_reconstruction(self, plan, parent):
        return (parent is not None and plan.get("parent_workflow_id") == parent["id"]
                and "observation" in (plan.get("reuse") or {}).get("stages", [])
                and self._evaluation_only(plan, parent["plan"])
                and all(run["status"] == "completed" for run in parent["nodes"].get("reconstruct", {}).get("results", []))
                and all(parent["nodes"].get(name, {}).get("state") in {"succeeded", "reused"}
                        for name in ("validate", "reconstruct")))

    def _record_evaluation(self, row, results):
        evaluations = []
        refs = []
        for item in results:
            result = item.get("result") or {}
            if item["status"] != "completed" and result.get("evaluation_status") != "invalid":
                continue  # Evaluation runs only after a successful reconstruction.
            run_id = item["run_id"]
            revision = item.get("evaluation_override")
            evidence = revision["evaluation"] if revision else result.get("validation", {})
            evaluations.append({
                "run_id": run_id,
                "status": evidence.get("evaluation_status") or result.get("evaluation_status", "not_evaluated"),
                "metrics": evidence.get("metrics", result.get("metrics", {})),
                **{key: evidence[key] for key in ("reason", "reason_code", "units") if key in evidence},
            })
            refs.append({"kind": "evaluation", "id": revision["record_id"]} if revision
                        else {"kind": "run", "id": run_id})
        if evaluations:
            failed = [item for item in evaluations if item["status"] not in {"valid", "unavailable"}]
            self.node(row, "evaluate", "failed" if failed else "succeeded", evaluations=evaluations,
                      refs=refs, **({"error": failed[0].get("reason") or "Evaluation failed"} if failed else {}))

    @staticmethod
    def _evaluation_only(plan, parent):
        def methods(value):
            # Compare frozen facts; a newer editable schema must not reinterpret old runs.
            defaults = MethodPlan().model_dump(exclude={"origin_by_field"})
            return [
                {**defaults, **{k: m[k] for k in defaults if k in m}}
                for m in value["methods"]
            ]

        return (
            plan["seeds"] == parent["seeds"]
            and methods(plan) == methods(parent)
            and tuple(plan.get(key) for key in ("metric", "data_range", "evaluation_region", "water_tolerance_mps", "evaluation_mode"))
            != tuple(parent.get(key) for key in ("metric", "data_range", "evaluation_region", "water_tolerance_mps", "evaluation_mode"))
        )

    def _reevaluate(self, row, parent, mark):
        from ..evaluation import reevaluate
        from .evaluation import protocol_options
        from .reports import finish

        mark("reconstruct")
        original_runs = (row["plan"].get("reuse") or {}).get("reconstruction_run_ids", parent["run_ids"])
        row.update(run_ids=original_runs, study_ids=parent["study_ids"])
        for kind, suffix in (("acquisition", "-acquisition"), ("observation", "-view")):
            source = self.records.get(kind, parent["id"] + suffix)
            if source:
                self.records.put(
                    kind,
                    row["id"] + suffix,
                    {**source, "source_ref": {"kind": kind, "id": source["id"]}},
                )
        for name in ("data", "acquisition", "observation", "validate", "reconstruct"):
            if name not in row["nodes"]:
                receipt = {k: v for k, v in parent["nodes"][name].items() if k in {"receipt", "refs", "outputs"}}
                if name == "reconstruct":
                    receipt["refs"] = [{"kind": "run", "id": rid} for rid in row["run_ids"]]
                self.node(row, name, "reused", source_workflow=parent["id"], **receipt)
        mark("evaluate")
        self.node(row, "evaluate", "running")
        records = row.setdefault("evaluation_revisions", {})
        results = []
        for rid in row["run_ids"]:
            item = self.service.get(rid)
            if item["status"] != "completed":
                results.append(item)
                continue
            if rid not in records:
                protocol = self.service.store.spec(
                    item["study_id"]
                ).evaluation.model_copy(
                    update={
                        **protocol_options(row["plan"], json.loads(self.service.store.job(rid)['spec'])['inputs']),
                        "protocol_id": row["id"] + "-evaluation",
                        "metric": row["plan"]["metric"],
                        "definition": METRICS[row["plan"]["metric"]],
                        "data_range": row["plan"]["data_range"],
                        "direction": "minimize"
                        if row["plan"]["metric"] in {"image.rmse", "voltage.rmse"}
                        else "maximize",
                    }
                )
                records[rid] = reevaluate(self.service, rid, protocol)
                self.save(row)
            results.append({**item, "evaluation_override": records[rid]})
        self._record_evaluation(row, results)
        mark("report")
        return finish(self, row, results)

    def _compile_studies(self, row, cases):
        compile_studies(self, row, cases, metrics=METRICS)

    def tick(self):
        for row in self.records.list("workflow"):
            if row["status"] in DONE or (row["paused"] and row["status"] != "cancelling"):
                continue
            try:
                self.advance(row["id"])
            except StaleRevision:
                # Control/revision conflict is expected, not a solver failure.
                continue

def hydrate_cases(settings):
    for row in Records(settings).list("workflow_case"):
        settings.cases[row["id"]] = {
            k: v for k, v in row.items() if k not in {"id", "revision", "updated"}
        }
    return settings
