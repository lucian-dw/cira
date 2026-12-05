import { workflowAlgorithm } from "./algorithmNames.ts";

type RecordData = Record<string, any>;

// Presentation only: requests, links and stored references retain the original IDs.
export function runLabel(row: RecordData, library?: string): string {
  const spec = row.spec ?? row;
  const algorithm = spec.algorithm_id ?? spec.algorithm;
  const method = algorithm
    ? workflowAlgorithm(
        library ?? spec.backend,
        algorithm,
        spec.physics_variant ?? spec.variant,
        spec.display_name,
      ).compact_label
    : "实验";
  const sequence = String(row.run_id ?? "").match(/-r(\d+)-(\d+)-run$/);
  return sequence
    ? `${method} · 第 ${sequence[1]} 版 · 运行 ${sequence[2]}`
    : method;
}

export function recordTime(timestamp?: number): string {
  return timestamp == null
    ? ""
    : new Date(timestamp * 1000).toLocaleString("zh-CN", {
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
      });
}

export function workflowLabel(flow: RecordData): string {
  return `方案第 ${flow.draft_revision} 版`;
}

export const evaluationLabels: Record<string, string> = {
  valid: "评价有效",
  not_evaluated: "待评价",
  unavailable: "参考指标不可用",
  invalid: "评价未通过",
};

export const researchStages: Record<string, string> = {
  INTAKE: "准备研究",
  PREFLIGHT: "算法预检",
  BASELINE: "基线实验",
  EXPLORE: "探索实验",
  VERIFY: "独立验证",
  REPORT: "研究报告",
};

export function workflowTitle(value: RecordData): string {
  const plan = value.plan ?? value;
  const modalityFallback: Record<string, string> = {
    ct: "CT",
    mri: "MRI",
    deconvolution: "反卷积",
    usct: "USCT",
    fttt: "首达走时层析",
    eit: "电阻抗层析",
  };
  const dataset =
    ({
      nbpslice2d: "NBP",
      openbreastus: "OpenBreastUS",
      property_map: "声速图",
      ct_case: "CT",
      fttt_case: "首达走时层析",
      eit_case: "电阻抗层析",
      mri_case: "MRI",
      deconvolution_case: "反卷积",
    } as Record<string, string>)[plan.dataset?.kind] ??
    modalityFallback[String(plan.library_id ?? "").toLowerCase()] ??
    plan.library_id?.toUpperCase() ??
    "科学实验";
  const methods = [
    ...new Set(
      (plan.methods ?? []).map(
        (m: RecordData) =>
          workflowAlgorithm(
            plan.library_id,
            m.algorithm_id,
            m.variant,
            m.display_name,
          ).compact_label,
      ),
    ),
  ];
  return `${dataset} · ${methods.length <= 2 ? methods.join(" / ") : `${methods.length} 种方法比较`}`;
}

export function studyLabel(id: string, flows: RecordData[], index = 0): string {
  const flow = flows.find((row) => row.study_ids?.includes(id));
  if (!flow) return `研究 ${index + 1}`;
  const position = flow.study_ids.indexOf(id);
  const result = flow.report?.results?.find((row: RecordData) => row.run_id === flow.run_ids?.[position]);
  const method = result ? { algorithm_id: result.algorithm, variant: result.variant } : flow.plan.methods[position] ?? flow.plan.methods[0];
  return `${workflowTitle({ ...flow.plan, methods: [method] })} · 运行 ${position + 1}`;
}
