import type { Json } from "./api";

export const imagingModalities = ["ct", "mri", "deconvolution"] as const;
export const modalityLabels: Record<string, string> = {
  ct: "CT",
  mri: "MRI",
  deconvolution: "反卷积",
  usct: "USCT",
  fttt: "FTTT",
  eit: "EIT",
};

/** Domain identity stays distinct from the shared, backwards-compatible installation key. */
export function installationLibrary(library: string): string {
  return imagingModalities.some((modality) => modality === library) ? "ct" : library;
}

export function algorithmKey(entry: Json): string {
  return `${entry.library_id}:${entry.algorithm_id}:${entry.variant ?? ""}`;
}

export function catalogDetailMessage(entry?: Json): string {
  if (entry?.availability === "unsupported_by_active_source")
    return "关联 imaging-lab 源码与环境以使用此模态。";
  if (entry?.catalog_status === "index_only")
    return "仅内置索引；安装或关联算法库后，生成当前版本的详细目录。";
  if (entry?.catalog_status === "stale")
    return "详细目录已过期；请重新关联源码与环境，生成当前版本的目录。";
  if (entry?.catalog_status === "missing")
    return "详细目录待生成；读取算法参数时将尝试生成，也可重新关联源码与环境。";
  if (entry?.detail_available === false)
    return "详细目录暂不可用；请检查算法库的源码与环境。";
  return "";
}

export function algorithmReadiness(entry: Json): string {
  if (entry.availability === "unsupported_by_active_source") return "当前源码待升级";
  if (entry.missing_dependencies?.length) return `缺少 ${entry.missing_dependencies.join("、")}`;
  if (entry.availability === "dependency_missing") return "需补充运行依赖";
  if (entry.catalog_status === "index_only") return "环境待配置";
  if (entry.catalog_status === "stale") return "详细目录已过期";
  if (entry.detail_available === false) return "详细目录待生成";
  if (entry.deployment_blockers?.length) return "当前部署尚不支持";
  if (entry.runnable === false) return "当前条件不满足";
  if (entry.readiness === "not_configured") return "环境待配置";
  if (entry.readiness === "requires_runtime") return "需补充运行时";
  if (entry.runnable === true) return "当前条件检查通过";
  return "数据与运行条件待核验";
}
