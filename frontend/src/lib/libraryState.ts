export const installPhases: Record<string, string> = {
  download_source: "获取源码",
  update_source: "拉取最新源码",
  connect_existing: "读取源码",
  snapshot_source: "保存源码版本",
  prepare_python: "准备 Python",
  create_environment: "创建独立环境",
  install_dependencies: "安装依赖",
  sync_dependencies: "增量补装新增依赖",
  install_wust: "获取 WUST 运行时",
  verify_wave_runtime: "验证波形运行时",
  verify_dependencies: "验证依赖",
  discover_algorithms: "发现算法",
  generate_catalog: "生成版本目录",
  import_smoke: "验证环境",
  check_device: "检查计算设备",
  completed: "已就绪",
};

export function elapsedLabel(seconds: number) {
  const elapsed = Math.max(0, Math.floor(seconds));
  const hours = Math.floor(elapsed / 3600);
  const minutes = Math.floor((elapsed % 3600) / 60);
  return hours
    ? `${hours} 小时 ${minutes} 分`
    : minutes
      ? `${minutes} 分 ${elapsed % 60} 秒`
      : `${elapsed} 秒`;
}

type InstallJob = {
  mode?: string;
  environment_mode?: string;
  status?: string;
  phase?: string;
  started_at?: number;
  finished_at?: number;
  error?: string;
  update_summary?: {
    previous_upstream_revision?: string;
    upstream_revision?: string;
    reused_environment?: boolean;
    installed_packages?: string[];
    added_algorithms?: string[];
    removed_algorithms?: string[];
  };
};
type Binding = { status?: string; checked_at?: number };

export function firstInstallHint(job?: InstallJob) {
  return job?.status === "running" && job.environment_mode === "new" &&
    ["prepare_python", "create_environment", "install_dependencies"].includes(job.phase ?? "")
    ? "首次安装环境及依赖可能需要较长时间，请耐心等待。"
    : undefined;
}

export function libraryState(
  job?: InstallJob,
  binding?: Binding,
  now = Date.now() / 1000,
) {
  const phase = installPhases[job?.phase ?? ""] || "准备安装";
  const newerBinding =
    binding?.checked_at &&
    job?.finished_at &&
    binding.checked_at > job.finished_at;
  if (job?.status === "running")
    return {
      status: "running",
      label: "安装中",
      detail: `${phase} · 已用 ${elapsedLabel(now - (job.started_at ?? now))}`,
    };
  if (!newerBinding && ["failed", "timed_out"].includes(job?.status ?? ""))
    return {
      status: "failed",
      label: "安装失败",
      detail: `${phase}失败`,
      error: job?.error || "安装进程未完成，请查看日志",
    };
  if (binding?.status === "ready")
    return { status: "ready", label: "已就绪", detail: "环境已验证" };
  if (job?.status === "cancelled")
    return { status: "cancelled", label: "已取消", detail: "安装已取消" };
  return { status: "idle", label: "准备运行环境", detail: "环境待关联" };
}
