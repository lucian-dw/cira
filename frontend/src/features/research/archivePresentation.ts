import {
  formatVariantLabel,
  workflowAlgorithm,
} from "../../lib/algorithmNames.ts";
import { metricLabel, formatNumber, regionLabels } from "../../lib/numberDisplay.ts";
import { evaluationLabels, recordTime, runLabel } from "../../lib/recordNames.ts";

type RecordData = Record<string, any>;

const WILDCARD_VALUES = new Set([
  "*",
  "any",
  "all",
  "unknown",
  "none",
  "null",
  "n/a",
]);

const MODALITY_LABELS: Record<string, string> = {
  usct: "USCT",
  fttt: "首达走时层析",
  eit: "电阻抗层析",
  ct: "CT",
  mri: "MRI",
  deconvolution: "反卷积",
  fake: "MOCK",
};

const OBSERVATION_DOMAIN_LABELS: Record<string, string> = {
  travel_time: "走时观测",
  traveltime: "走时观测",
  waveform: "波形观测",
  frequency: "频域观测",
  frequency_domain: "频域观测",
  line_integral: "线积分观测",
  sinogram: "正弦图观测",
  projection: "投影观测",
  kspace: "k 空间观测",
  k_space: "k 空间观测",
  image: "图像域观测",
  synthetic: "合成观测",
};

const PHYSICS_MODEL_LABELS: Record<string, string> = {
  eikonal: "程函模型",
  straight_ray_tomography: "直线射线模型",
  straight_ray: "直线射线模型",
  ray: "射线模型",
  born: "Born 散射模型",
  helmholtz: "全波形模型",
  full_wave: "全波形模型",
  wave: "波动模型",
  parallel_2d: "平行束模型",
  parallel: "平行束模型",
  fan_2d: "扇束模型",
  cone_3d: "锥束模型",
  cartesian: "Cartesian 采样",
  noncartesian: "非 Cartesian 采样",
  convolution: "卷积模型",
};

const SYMPTOM_LABELS: Record<string, string> = {
  model_mismatch: "模型失配",
  budget_stop: "预算停止",
  parameter_admission: "参数准入",
  convergence: "收敛特性",
  slow_convergence: "收敛偏慢",
  divergence: "数值发散",
  instability: "数值不稳定",
  artifact: "重建伪影",
  overfitting: "过拟合",
  noise: "噪声敏感",
  calibration: "标定核对",
  evaluation: "评价契约",
};

const PARTITION_LABELS: Record<string, string> = {
  validation: "验证集",
  test: "测试集",
  train: "训练集",
  private_test: "私有测试集",
};

const STOP_REASON_LABELS: Record<string, string> = {
  max_iter: "达到迭代上限",
  direct: "直接求解完成",
  maximum_iterations_reached: "达到迭代预算",
  max_iterations: "达到迭代上限",
  iteration_limit: "达到迭代上限",
  budget_exhausted: "达到运行上限",
  walltime_limit: "达到时间上限",
  time_limit: "达到时间上限",
  execution_error: "执行错误",
  cancelled: "已停止",
  converged: "求解器报告收敛",
  completed: "求解器已完成",
  schedule_complete: "完成设定频率序列",
  line_search_failed: "线搜索失败",
  backend_success_no_native_stop_reason: "后端已完成，未报告停止条件",
};

const EXPERIENCE_STATUS_LABELS: Record<
  string,
  { label: string; tone: "reviewed" | "candidate" | "warning" }
> = {
  reviewed: { label: "已审阅", tone: "reviewed" },
  candidate: { label: "待复核", tone: "candidate" },
  conflicted: { label: "存在冲突", tone: "warning" },
  invalidated: { label: "已失效", tone: "warning" },
  superseded: { label: "已替代", tone: "candidate" },
};

const METRIC_PRIORITY = ["voltage.rmse", "voltage.difference_rmse", "image.rmse", "image.psnr", "image.ssim", "image.mae"];

export type ExperienceTag = {
  key: string;
  label: string;
  tone: "domain" | "method" | "symptom" | "neutral";
};

export type ExperienceSection = {
  id: "observation" | "interpretation" | "action" | "hypothesis" | "counterexamples";
  label: string;
  content: string;
  items?: string[];
};

export type ExperienceScopeItem = {
  key: string;
  label: string;
  value: string;
};

export type PresentedExperienceCard = {
  summary: string;
  statusLabel: string;
  statusTone: "reviewed" | "candidate" | "warning";
  versionLabel: string;
  tags: ExperienceTag[];
  sections: ExperienceSection[];
  scope: ExperienceScopeItem[];
  sourceStudyIds: string[];
  sourceSessionIds: string[];
  hasSources: boolean;
};

export type DisplayMetric = {
  key: string;
  label: string;
  formatted: string;
  raw: number;
};

export type StatusTone = "success" | "warning" | "danger" | "neutral";

export type PresentedResultCard = {
  title: string;
  domainLabel: string;
  statusText: string;
  statusTone: StatusTone;
  evaluationText: string;
  evaluationTone: StatusTone;
  metaItems: string[];
  metrics: DisplayMetric[];
  sourceStudyIds: string[];
  hasSources: boolean;
};

export type PresentedReportRunRef = {
  title: string;
  runId: string;
  studyId: string;
  statusText: string;
  statusTone: StatusTone;
  evaluationText: string;
  evaluationTone: StatusTone;
  stopReasonText: string;
  simulated: boolean;
  metrics: DisplayMetric[];
};

export function isWildcardCondition(value: unknown): boolean {
  if (value == null) return true;
  const trimmed = String(value).trim();
  if (!trimmed) return true;
  return WILDCARD_VALUES.has(trimmed.toLowerCase());
}

export function isOpaqueVersionHash(value: unknown): boolean {
  if (value == null) return false;
  const trimmed = String(value).trim();
  if (!trimmed) return false;
  const stripped = trimmed.replace(/^sha(?:1|256):/i, "");
  if (/^[0-9a-f]{12,64}$/i.test(stripped) && /[0-9]/.test(stripped)) {
    return true;
  }
  return /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(
    trimmed,
  );
}

export function formatModalityLabel(value?: string | null): string {
  if (!value) return "";
  const trimmed = value.trim();
  const mapped = MODALITY_LABELS[trimmed.toLowerCase()];
  if (mapped) return mapped;
  return /^[a-z0-9_-]{1,8}$/i.test(trimmed) ? trimmed.toUpperCase() : trimmed;
}

export function formatPartitionLabel(value?: string | null): string {
  if (!value || isWildcardCondition(value)) return "";
  const trimmed = value.trim();
  return PARTITION_LABELS[trimmed.toLowerCase()] ?? trimmed;
}

function cleanConditionString(value: unknown): string {
  if (isWildcardCondition(value)) return "";
  const trimmed = String(value).trim();
  if (isOpaqueVersionHash(trimmed)) return "";
  return trimmed;
}

function formatConditionLabel(
  key: string,
  rawValue: string,
  conditions: RecordData,
): string {
  const lower = rawValue.toLowerCase();
  if (key === "modality") return formatModalityLabel(rawValue);
  if (key === "observation_domain") {
    return OBSERVATION_DOMAIN_LABELS[lower] ?? rawValue;
  }
  if (key === "physics_model") {
    return PHYSICS_MODEL_LABELS[lower] ?? rawValue;
  }
  if (key === "symptom") {
    return SYMPTOM_LABELS[lower] ?? rawValue;
  }
  if (key === "partition") {
    return formatPartitionLabel(rawValue);
  }
  if (key === "physics_variant") {
    const modality = cleanConditionString(conditions.modality).toLowerCase();
    return formatVariantLabel(modality, rawValue) || rawValue;
  }
  if (key === "algorithm") {
    const modality = cleanConditionString(conditions.modality).toLowerCase();
    const rawVariant = cleanConditionString(conditions.physics_variant);
    const variant =
      rawVariant && rawVariant.toLowerCase() !== "default"
        ? rawVariant
        : undefined;
    return workflowAlgorithm(modality, rawValue, variant).compact_label;
  }
  return rawValue;
}

function dedupeStrings(values: unknown): string[] {
  if (!Array.isArray(values)) return [];
  const seen = new Set<string>();
  const out: string[] = [];
  for (const item of values) {
    const text = typeof item === "string" ? item.trim() : "";
    if (!text || seen.has(text)) continue;
    seen.add(text);
    out.push(text);
  }
  return out;
}

function formatReadableNarrative(raw: unknown): string {
  if (typeof raw !== "string") return "";
  const trimmed = raw.trim();
  if (!trimmed) return "";
  if (trimmed.startsWith("{") && trimmed.endsWith("}")) {
    try {
      const parsed = JSON.parse(trimmed) as RecordData;
      if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
        const parts: string[] = [];
        if (parsed.execution) parts.push(`执行状态：${String(parsed.execution)}`);
        if (parsed.evaluation) {
          parts.push(
            `评价状态：${evaluationLabels[String(parsed.evaluation)] ?? String(parsed.evaluation)}`,
          );
        }
        if (parsed.stop_reason) {
          parts.push(
            `停止条件：${STOP_REASON_LABELS[String(parsed.stop_reason)] ?? String(parsed.stop_reason)}`,
          );
        }
        if (parsed.metrics && typeof parsed.metrics === "object") {
          const metrics = extractDisplayMetrics(parsed.metrics);
          if (metrics.length) {
            parts.push(
              `指标：${metrics.map((m) => `${m.label} ${m.formatted}`).join(" · ")}`,
            );
          }
        }
        if (parsed.parameters && typeof parsed.parameters === "object") {
          const params = Object.entries(parsed.parameters)
            .slice(0, 6)
            .map(([k, v]) => `${k}=${typeof v === "object" ? JSON.stringify(v) : String(v)}`);
          if (params.length) parts.push(`参数：${params.join("，")}`);
        }
        if (parsed.seed != null) parts.push(`随机种子：${String(parsed.seed)}`);
        if (parsed.error) parts.push(`错误：${String(parsed.error)}`);
        if (parts.length) return parts.join("；");
      }
    } catch {
      // Fall back to original string if not valid JSON.
    }
  }
  return trimmed;
}

export function extractDisplayMetrics(
  metrics?: Record<string, unknown> | null,
): DisplayMetric[] {
  if (!metrics || typeof metrics !== "object") return [];
  return Object.entries(metrics)
    .filter(
      ([, value]) => typeof value === "number" && Number.isFinite(value),
    )
    .sort(([a], [b]) => {
      const ia = METRIC_PRIORITY.indexOf(a.toLowerCase());
      const ib = METRIC_PRIORITY.indexOf(b.toLowerCase());
      if (ia !== -1 && ib !== -1) return ia - ib;
      if (ia !== -1) return -1;
      if (ib !== -1) return 1;
      return a.localeCompare(b);
    })
    .map(([key, value]) => ({
      key,
      label: metricLabel(key),
      formatted: formatNumber(value as number, key),
      raw: value as number,
    }));
}

function getStatusTone(status?: string | null): StatusTone {
  switch (status) {
    case "completed":
    case "succeeded":
    case "reused":
      return "success";
    case "failed":
    case "model_error":
    case "denied":
    case "deadline":
      return "danger";
    case "cancelled":
    case "cancelling":
    case "interrupted":
    case "budget_exhausted":
    case "resource_wait":
    case "waiting_approval":
      return "warning";
    default:
      return "neutral";
  }
}

function getEvaluationTone(status?: string | null): StatusTone {
  switch (status) {
    case "valid":
      return "success";
    case "invalid":
      return "danger";
    case "unavailable":
      return "warning";
    default:
      return "neutral";
  }
}

export function presentExperienceCard(
  item: RecordData,
  maxTags = 4,
): PresentedExperienceCard {
  const conditions: RecordData =
    item?.conditions && typeof item.conditions === "object"
      ? item.conditions
      : {};

  const candidateTags: ExperienceTag[] = [];
  const seenLabels = new Set<string>();
  const pushTag = (
    key: string,
    label: string,
    tone: ExperienceTag["tone"],
  ) => {
    const trimmed = label.trim();
    if (!trimmed) return;
    const norm = trimmed.toLowerCase();
    if (seenLabels.has(norm)) return;
    seenLabels.add(norm);
    candidateTags.push({ key, label: trimmed, tone });
  };

  const modalityRaw = cleanConditionString(conditions.modality);
  if (modalityRaw) {
    pushTag("modality", formatConditionLabel("modality", modalityRaw, conditions), "domain");
  }

  const algorithmRaw = cleanConditionString(conditions.algorithm);
  if (algorithmRaw) {
    pushTag(
      "algorithm",
      formatConditionLabel("algorithm", algorithmRaw, conditions),
      "method",
    );
  }

  const observationRaw = cleanConditionString(conditions.observation_domain);
  if (observationRaw) {
    pushTag(
      "observation_domain",
      formatConditionLabel("observation_domain", observationRaw, conditions),
      "neutral",
    );
  }

  const physicsRaw = cleanConditionString(conditions.physics_model);
  const symptomRaw = cleanConditionString(conditions.symptom);

  // Show physics model directly on card face when algorithm is absent or room remains;
  // prioritize symptom ahead of physics model when algorithm already conveys the model family.
  if (physicsRaw && !algorithmRaw) {
    pushTag(
      "physics_model",
      formatConditionLabel("physics_model", physicsRaw, conditions),
      "neutral",
    );
  }

  if (symptomRaw) {
    pushTag(
      "symptom",
      formatConditionLabel("symptom", symptomRaw, conditions),
      "symptom",
    );
  }

  if (physicsRaw && algorithmRaw) {
    pushTag(
      "physics_model",
      formatConditionLabel("physics_model", physicsRaw, conditions),
      "neutral",
    );
  }

  const partitionRaw = cleanConditionString(conditions.partition);
  if (partitionRaw) {
    pushTag(
      "partition",
      formatConditionLabel("partition", partitionRaw, conditions),
      "neutral",
    );
  }

  const tags = candidateTags.slice(0, Math.max(0, maxTags));

  // Build readable scope summary for the expanded detail disclosure (no wildcards, no SHA hashes, no internal project_id).
  const scopeDefinitions: Array<[string, string]> = [
    ["modality", "成像领域"],
    ["algorithm", "重建方法"],
    ["physics_model", "物理模型"],
    ["physics_variant", "模型变体"],
    ["observation_domain", "观测域"],
    ["symptom", "关注现象"],
    ["units", "重建量纲"],
    ["observation_units", "观测单位"],
    ["partition", "数据分区"],
    ["case_id", "案例标识"],
    ["protocol_id", "评价协议"],
  ];

  const scope: ExperienceScopeItem[] = [];
  for (const [key, label] of scopeDefinitions) {
    const raw = cleanConditionString(conditions[key]);
    if (!raw) continue;
    if (key === "physics_variant" && raw.toLowerCase() === "default") continue;
    const formatted = formatConditionLabel(key, raw, conditions);
    if (!formatted || isOpaqueVersionHash(formatted)) continue;
    scope.push({ key, label, value: formatted });
  }

  const observation = formatReadableNarrative(item?.observation);
  const interpretation = formatReadableNarrative(item?.interpretation);
  const action = formatReadableNarrative(item?.action);
  const hypothesis = formatReadableNarrative(item?.hypothesis);
  const counterexamples = dedupeStrings(item?.counterexamples);

  const sections: ExperienceSection[] = [];
  if (observation) {
    sections.push({
      id: "observation",
      label: "观察记录",
      content: observation,
    });
  }
  if (interpretation) {
    sections.push({
      id: "interpretation",
      label: "研究解读",
      content: interpretation,
    });
  }
  if (action) {
    sections.push({
      id: "action",
      label: "建议动作",
      content: action,
    });
  }
  if (hypothesis) {
    sections.push({
      id: "hypothesis",
      label: "研究假设",
      content: hypothesis,
    });
  }
  if (counterexamples.length) {
    sections.push({
      id: "counterexamples",
      label: "反例与边界",
      content: counterexamples.join("；"),
      items: counterexamples,
    });
  }

  const summary =
    interpretation || observation || hypothesis || action || "暂无摘要说明。";

  const statusMeta =
    EXPERIENCE_STATUS_LABELS[String(item?.status ?? "")] ?? {
      label: "待复核",
      tone: "candidate" as const,
    };

  const sourceStudyIds = dedupeStrings(item?.source_study_ids);
  const sourceSessionIds = dedupeStrings(item?.source_session_ids);

  return {
    summary,
    statusLabel: statusMeta.label,
    statusTone: statusMeta.tone,
    versionLabel: `v${item?.version ?? 1}`,
    tags,
    sections,
    scope,
    sourceStudyIds,
    sourceSessionIds,
    hasSources: sourceStudyIds.length > 0 || sourceSessionIds.length > 0,
  };
}

export function presentResultCard(
  item: RecordData,
  statusLabels: Record<string, string> = {},
): PresentedResultCard {
  const isMock = Boolean(item?.simulated || item?.spec?.backend === "fake");
  const domainLabel = isMock
    ? "MOCK"
    : formatModalityLabel(item?.spec?.backend ?? "");

  const statusKey = String(item?.status ?? "");
  const statusText = statusLabels[statusKey] ?? (statusKey || "未知状态");

  const evalKey = String(item?.result?.evaluation_status ?? "");
  const evaluationText = evaluationLabels[evalKey] ?? "待评价";

  const timeText = recordTime(item?.created);
  const caseId = cleanConditionString(
    item?.spec?.inputs?.native_case_id ?? item?.spec?.case_id,
  );
  const regionKey = item?.spec?.evaluation?.region;
  const regionText = regionKey ? (regionLabels[regionKey] ?? regionKey) : "";
  const partitionText = formatPartitionLabel(item?.spec?.evaluation?.partition);
  const unitsText = cleanConditionString(item?.spec?.evaluation?.units);

  const metaItems = [
    timeText,
    caseId,
    regionText,
    partitionText,
    unitsText,
  ].filter(Boolean);

  const sourceStudyIds = dedupeStrings(item?.study_id ? [item.study_id] : []);

  return {
    title: runLabel(item),
    domainLabel,
    statusText,
    statusTone: getStatusTone(statusKey),
    evaluationText,
    evaluationTone: getEvaluationTone(evalKey),
    metaItems,
    metrics: extractDisplayMetrics(item?.result?.metrics),
    sourceStudyIds,
    hasSources: sourceStudyIds.length > 0,
  };
}

export function presentReportRunRef(
  run: RecordData,
  statusLabels: Record<string, string> = {},
): PresentedReportRunRef {
  const statusKey = String(run?.status ?? "");
  const statusText = statusLabels[statusKey] ?? (statusKey || "未知状态");

  const evalKey = String(run?.evaluation_status ?? "");
  const evaluationText = evalKey
    ? (evaluationLabels[evalKey] ?? evalKey)
    : "待评价";

  const stopKey = String(run?.stop_reason ?? "");
  const stopReasonText = stopKey
    ? (STOP_REASON_LABELS[stopKey] ?? stopKey)
    : "";

  const label = runLabel(run);
  const title =
    label !== "实验"
      ? label
      : run?.run_id
        ? `运行 ${String(run.run_id).slice(0, 12)}`
        : "实验运行";

  return {
    title,
    runId: String(run?.run_id ?? ""),
    studyId: String(run?.study_id ?? ""),
    statusText,
    statusTone: getStatusTone(statusKey),
    evaluationText,
    evaluationTone: getEvaluationTone(evalKey),
    stopReasonText,
    simulated: Boolean(run?.simulated),
    metrics: extractDisplayMetrics(run?.metrics),
  };
}
