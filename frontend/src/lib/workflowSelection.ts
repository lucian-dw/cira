import type { Json } from "./api";

export function isClosedFormMethod(library: string, algorithm: string, description?: Json): boolean {
  if (description?.controls?.native && "iteration_parameter" in description.controls.native)
    return description.controls.native.iteration_parameter === null;
  if (description?.iteration_unit) return description.iteration_unit === "closed_form_reconstruction";
  if (description?.compute_budget && "iteration_control" in description.compute_budget)
    return description.compute_budget.iteration_control === null;
  return library === "ct" && ["fbp", "fdk"].includes(algorithm);
}

/** A dataset's physics must not be inferred from a USCT-only default. */
export function selectWorkflowDataset(spec: Json, kind: string, assets: Json[]) {
  const asset = assets.find((row) => row.library_id === spec.library_id &&
    row.kind === kind && !row.archived && row.visibility !== "private_test");
  const observation = { ...spec.observation };
  if (spec.library_id === "ct") {
    observation.strategy = "existing";
    observation.domain = "line_integral";
  } else if (["mri", "deconvolution"].includes(spec.library_id)) {
    observation.strategy = "existing";
    observation.domain = spec.library_id === "mri" ? "kspace" : "image";
  } else if (spec.library_id === "eit") {
    observation.strategy = "existing";
    observation.domain = "boundary_voltage";
  } else if (spec.library_id === "fttt") {
    observation.strategy = "existing";
    observation.domain = "features";
  } else if (kind === "case") {
    observation.strategy = "existing";
  } else if (observation.strategy === "existing") {
    observation.strategy = observation.domain === "frequency" ? "kwave" : "surrogate_tof";
  }
  return { dataset: { ...spec.dataset, kind, asset_id: asset?.id ?? null }, observation };
}

export function workflowObservationLabel(spec: Json): string {
  const observation = spec.observation ?? {};
  if (spec.library_id === "eit")
    return observation.strategy === "existing" && observation.domain === "boundary_voltage"
      ? "实测边界电压" : "请选择已有边界电压观测";
  if (spec.library_id === "fttt")
    return observation.strategy === "existing" && observation.domain === "features"
      ? "首达走时观测" : "请选择已有首达走时观测";
  if (spec.library_id === "ct")
    return observation.strategy === "existing" && observation.domain === "line_integral"
      ? "线积分投影" : "观测配置与 CT 不兼容";
  if (["mri", "deconvolution"].includes(spec.library_id)) {
    const domain = spec.library_id === "mri" ? "kspace" : "image";
    return observation.strategy === "existing" && observation.domain === domain
      ? (domain === "kspace" ? "已有 k-space 观测" : "已有退化图像")
      : `观测配置与 ${spec.library_id === "mri" ? "MRI" : "反卷积"} 不兼容`;
  }
  return ({surrogate_tof: "ToF 走时", kwave: "k-Wave", existing: "已有观测", import_pressure: "导入声压"} as Json)[observation.strategy] ?? "待配置观测";
}

export function workflowMethodDevice(row: Json, preferred: string = "cpu"): string {
  const devices: string[] = row.supported_devices ?? ["cpu", "cuda"];
  return devices.includes(preferred) ? preferred : devices[0];
}

/** Keep the uploaded medium; select the observation path required by the method. */
export function selectWorkflowMethod(
  spec: Json,
  index: number,
  row: Json,
  runtime: Json,
) {
  const method: Json = {
    ...spec.methods[index],
    algorithm_id: row.algorithm_id,
    variant: row.variant || null,
    parameters: {},
    advanced: [],
    origin_by_field: {},
    device: workflowMethodDevice(row, spec.methods[index]?.device),
    runtime_root:
      row.algorithm_id === "fwi_wust" ? runtime.runtime_root || null : null,
    matlab_executable:
      row.algorithm_id === "fwi_wust"
        ? runtime.matlab_executable || null
        : null,
  };
  delete method.native_description;
  method.run_controls = { ...method.run_controls };
  if (isClosedFormMethod(spec.library_id, row.algorithm_id, row)) {
    delete method.run_controls.max_iterations;
  } else {
    method.run_controls.max_iterations ??= 20;
  }
  const observation = { ...spec.observation };
  const required = row.required_observation_domains ?? [];
  if (required.length === 1 && !required.includes(observation.domain))
    observation.domain = required[0];
  if (
    row.required_observation_domains?.includes("frequency") &&
    observation.strategy === "surrogate_tof"
  ) {
    observation.strategy = spec.dataset.kind === "case" ? "existing" : "kwave";
    observation.domain = "frequency";
  }
  if (observation.strategy === "kwave") {
    observation.kwave_path ||= runtime.kwave_path || "";
    if (!observation.matlab || observation.matlab === "matlab")
      observation.matlab = runtime.matlab_executable || "matlab";
  }
  return {
    methods: spec.methods.map((old: Json, at: number) =>
      at === index ? method : old,
    ),
    observation,
  };
}

export function workflowDatasetKinds(spec: Json): string[] {
  if (spec.library_id === "eit") return ["eit_case"];
  if (spec.library_id === "fttt") return ["fttt_case"];
  if (spec.library_id === "mri") return ["mri_case"];
  if (spec.library_id === "deconvolution") return ["deconvolution_case"];
  const kinds = spec.library_id === "ct"
    ? ["ct_case"] : ["openbreastus", "nbpslice2d", "property_map", "case"];
  return spec.dataset?.kind === "synthetic" ? [...kinds, "synthetic"] : kinds;
}

export function workflowMethodSupported(row: Json): boolean {
  const tasks = row.task_types ?? (row.task_type ? [row.task_type] : []);
  return !row.deployment_blockers?.length && !row.missing_dependencies?.length && row.workflow_supported !== false &&
    (!tasks.length || tasks.some((task: string) => ["reconstruction", "blind_deconvolution"].includes(task)));
}

export function workflowMethodBlocker(row: Json): string {
  if (row.deployment_blockers?.length) return row.deployment_blockers.join("；");
  if (row.missing_dependencies?.length) return "缺少 " + row.missing_dependencies.join("、");
  return workflowMethodSupported(row) ? "" : "此任务类型尚未接入重建流程";
}
