// Pure workflow contracts. No model intent is inferred from prose or client-side keywords.
type Row = Record<string, any>;
export const TERMINAL_WORKFLOW_STATES = new Set([
  "completed",
  "completed_with_failures",
  "failed",
  "cancelled",
]);
export function isActiveWorkflow(flow: Row) {
  return (
    flow.status === "cancelling" ||
    (!TERMINAL_WORKFLOW_STATES.has(flow.status) && !flow.paused)
  );
}
export function proposalAnchors(intents: Row[]): Map<string, string> {
  const result = new Map<string, string>();
  for (const intent of [...intents].sort((a, b) => a.created - b.created)) {
    const id = intent.result?.value?.draft_id;
    if (
      intent.tool === "propose_scientific_workflow" &&
      intent.status === "completed" &&
      typeof id === "string" &&
      id &&
      !result.has(id)
    )
      result.set(id, intent.turn_id);
  }
  return result;
}
export function proposalRevisionSignal(intents: Row[]) {
  return intents
    .filter(
      (intent) =>
        intent.tool === "propose_scientific_workflow" &&
        intent.status === "completed" &&
        typeof intent.result?.value?.draft_id === "string",
    )
    .map((intent) =>
      `${intent.result.value.draft_id}:${intent.result.value.revision}`,
    )
    .sort()
    .join("|");
}
/** Keep each method's edit buffers attached when an earlier method is removed. */
export function removeMethodFields<T>(fields: Record<string, T>, index: number) {
  return Object.fromEntries(
    Object.entries(fields).flatMap(([key, value]) => {
      const match = /^methods\.(\d+)\.(.*)$/.exec(key);
      if (!match || Number(match[1]) < index) return [[key, value]];
      if (Number(match[1]) === index) return [];
      return [[`methods.${Number(match[1]) - 1}.${match[2]}`, value]];
    }),
  );
}
export function validationMatches(
  validation: Row | null,
  draft: Row,
  dirty: boolean,
) {
  return (
    !dirty &&
    !!validation?.valid &&
    validation.draft_id === draft.id &&
    validation.revision === draft.revision
  );
}
export function confirmedWorkflowId(draftId: string, revision: number) {
  return `flow-${draftId.replace(/^draft-/, "")}-r${revision}`;
}
/** An explicit edit stays explicit even when its value equals the current default. */
export function editWorkflowSpec(spec: Row, changes: Row): Row {
  const next = { ...spec, ...changes };
  const fields = ["data_range", "evaluation_mode"];
  if (
    ["mri", "deconvolution"].includes(spec.library_id) &&
    fields.some((name) => Object.hasOwn(changes, name))
  ) {
    next.evaluation_overrides = [...new Set([
      ...(spec.evaluation_overrides ?? fields.filter((name) => Object.hasOwn(spec, name))),
      ...fields.filter((name) => Object.hasOwn(changes, name)),
    ])].sort();
  }
  return next;
}
export function draftPayload(spec: Row): Row {
  const keys = [
    "session_id",
    "environment_id",
    "library_id",
    "task_mode",
    "objective",
    "dataset",
    "observation",
    "methods",
    "seeds",
    "per_run_seconds",
    "preparation_seconds",
    "total_seconds",
    "concurrency",
    "comparison",
    "regeneration",
    "metric",
    "data_range",
    "evaluation_region",
    "evaluation_mode",
    "evaluation_overrides",
    "water_tolerance_mps",
    "persona_id",
    "parent_workflow_id",
    "parent_run_ids",
  ];
  return Object.fromEntries(
    keys
      .filter((key) => spec[key] !== undefined)
      .map((key) => [key, spec[key]]),
  );
}
export function parseNumericText(
  text: string,
  options: {
    integer?: boolean;
    min?: number;
    max?: number;
    exclusiveMin?: number;
    exclusiveMax?: number;
    nullable?: boolean;
  } = {},
): { value?: number | null; error?: string } {
  if (!text.trim())
    return options.nullable
      ? { value: null }
      : { error: "请填写数值。" };
  if (!/^[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?$/.test(text.trim()))
    return { error: "请输入完整的数值。" };
  const value = Number(text);
  if (!Number.isFinite(value)) return { error: "数值必须是有限值。" };
  if (options.integer && !Number.isInteger(value))
    return { error: "请输入整数。" };
  if (options.min != null && value < options.min)
    return { error: `不得小于 ${options.min}。` };
  if (options.max != null && value > options.max)
    return { error: `不得大于 ${options.max}。` };
  if (options.exclusiveMin != null && value <= options.exclusiveMin)
    return { error: `必须大于 ${options.exclusiveMin}。` };
  if (options.exclusiveMax != null && value >= options.exclusiveMax)
    return { error: `必须小于 ${options.exclusiveMax}。` };
  return { value };
}
export function parseNumericList(
  text: string,
  options: {
    integer?: boolean;
    min?: number;
    max?: number;
    exclusiveMin?: number;
    exclusiveMax?: number;
    nullable?: boolean;
    length?: number;
  } = {},
) {
  if (!text.trim() && options.nullable) return { value: null };
  const pieces = text.split(/[,，]/);
  if (options.length != null && pieces.length !== options.length)
    return { error: `请填写 ${options.length} 个逗号分隔的数值。` };
  const parsed = pieces.map((piece) => parseNumericText(piece, options));
  const error = parsed.find((item) => item.error)?.error;
  return error
    ? { error }
    : { value: parsed.map((item) => item.value as number) };
}
export function metricUnit(metric: string, protocol?: Row) {
  const normalize = (unit: string) => ["dimensionless_per_pixel", "dimensionless", "1"].includes(unit) ? "无量纲" : unit;
  const declared = protocol?.metric_units?.[metric];
  if (typeof declared === "string" && declared) return normalize(declared);
  if (metric === "voltage.rmse" || metric === "voltage.difference_rmse") return "V";
  if (metric === "image.psnr") return "dB";
  if (["image.ssim", "image.relative_l2"].includes(metric)) return "无量纲";
  if (["elapsed_seconds", "duration"].includes(metric)) return "s";
  const imageErrors = ["image.rmse", "image.mae", "image.mse", "image.bias"];
  if (!imageErrors.includes(metric) || (protocol?.metric && !imageErrors.includes(protocol.metric))) return "单位待核验";
  if (typeof protocol?.units !== "string" || !protocol.units) return "单位待核验";
  const unit = normalize(protocol.units);
  return metric === "image.mse" && unit !== "无量纲" ? `(${unit})²` : unit;
}

export const WORKFLOW_STAGES = [
  ["data", "准备数据"],
  ["acquisition", "准备观测"],
  ["observation", "提取观测"],
  ["validate", "算法预检"],
  ["reconstruct", "反演计算"],
  ["evaluate", "独立评价"],
  ["report", "报告与下一步"],
] as const;
/** k-Wave publishes substep receipts before the aggregate stage exists. */
export function workflowStage(
  flow: Row | undefined,
  id: string,
): Row | undefined {
  const direct = flow?.nodes?.[id];
  if (direct) return direct;
  const suffixes =
    id === "acquisition"
      ? ["prepare", "simulate"]
      : id === "observation"
        ? ["extract"]
        : [];
  return Object.entries(flow?.nodes ?? {})
    .map(([key, value]) => ({ ...(value as Row), node_id: key }))
    .find(
      (node: Row) =>
        /^kwave-/.test(node.node_id) &&
        suffixes.some((suffix) => node.node_id.endsWith(`-${suffix}`)) &&
        ["running", "failed"].includes(node.state),
    );
}

type TimelineStep = {
  id: string;
  label: string;
  node_ids: string[];
  mode: "execute" | "reuse";
  detail?: string;
  detail_node_ids?: string[];
  per_case_node_ids?: string[];
  source_run_ids?: string[];
};

const finished = new Set(["succeeded", "reused", "completed"]);
const inProgress = new Set(["running", "waiting_for_job", "resource_wait"]);

function stepReceipt(flow: Row, step: TimelineStep): Row {
  const cases: Row[] = flow.nodes?.data?.receipt?.cases ?? [];
  const caseIds = cases.flatMap((_, i) =>
    (step.per_case_node_ids ?? []).map((key) => key.replace("{index}", String(i))),
  );
  const required = [...step.node_ids, ...caseIds].map((key) => flow.nodes?.[key]);
  const receipts = [...required, ...(step.detail_node_ids ?? []).map((key) => flow.nodes?.[key])];
  const failed = receipts.find((r) => ["failed", "completed_with_failures"].includes(r?.state));
  if (failed) return { ...failed, state: "failed" };
  if (required.length && required.every((r) => finished.has(r?.state))) {
    return { state: required.every((r) => r.state === "reused") ? "reused" : "succeeded" };
  }
  const active = receipts.find((r) => inProgress.has(r?.state));
  if (active) return active;
  return { state: required.some((r) => finished.has(r?.state)) ? "running" : "pending" };
}

/** New records follow the confirmed plan. Historical records retain their seven-stage view. */
export function workflowTimeline(flow?: Row) {
  const plan = flow?.timeline_plan;
  const steps: TimelineStep[] = !flow ? [] : plan ? plan.steps : WORKFLOW_STAGES.map(([id, label]) => ({
    id, label, mode: "execute", node_ids: [id],
  }));
  const terminal = TERMINAL_WORKFLOW_STATES.has(flow?.status);
  return steps.map((step, index) => {
    const receipt = plan ? stepReceipt(flow!, step) : workflowStage(flow, step.id);
    const state: string = receipt?.state ?? "pending";
    const active = inProgress.has(state) && !terminal;
    return { ...step, index, state, done: finished.has(state), failed: state === "failed",
      active, running: active && !flow?.paused && flow?.status !== "cancelling",
      error: receipt?.error ?? receipt?.receipt?.error,
    };
  });
}
