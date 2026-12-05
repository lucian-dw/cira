export type RiskSeverity = "neutral" | "info" | "warning" | "danger";

export type RiskMeta = {
  code: string;
  label: string;
  description: string;
  severity: RiskSeverity;
};

export type ApprovalScopeValue = "once" | "session" | "project";

export type ApprovalScopeOption = {
  value: ApprovalScopeValue;
  label: string;
  shortLabel: string;
  description: string;
};

export type ApprovalReceiptTone = "neutral" | "accent" | "warning" | "danger";

export type ApprovalReceiptMeta = {
  status: string;
  resolved: boolean;
  tone: ApprovalReceiptTone;
  label: string;
  detail: string;
};

export const RISK_LEVELS: Record<string, RiskMeta> = {
  R0: {
    code: "R0",
    label: "只读检查",
    description: "仅读取工作空间内容，不修改文件或产生副作用",
    severity: "neutral",
  },
  R1: {
    code: "R1",
    label: "工作区编辑",
    description: "在项目授权范围内修改工作区文件",
    severity: "info",
  },
  R2: {
    code: "R2",
    label: "写入或命令执行",
    description: "修改项目文件或在工作空间内执行受控命令",
    severity: "warning",
  },
  R3: {
    code: "R3",
    label: "高影响变更",
    description: "涉及删除、权限变更、仓库重置或较大范围修改",
    severity: "danger",
  },
  R4: {
    code: "R4",
    label: "高风险系统操作",
    description: "超出常规安全边界的高风险操作，受项目策略严格限制",
    severity: "danger",
  },
};

export const APPROVAL_SCOPE_OPTIONS: ApprovalScopeOption[] = [
  {
    value: "once",
    label: "仅允许这一次",
    shortLabel: "仅这一次",
    description: "仅放行当前动作，下次同类操作仍需确认",
  },
  {
    value: "session",
    label: "本会话内同类动作免审",
    shortLabel: "本会话免审",
    description: "24 小时内可在本会话复用相同操作、参数与执行条件的授权",
  },
  {
    value: "project",
    label: "本项目内同类动作免审",
    shortLabel: "本项目免审",
    description: "24 小时内可在本项目复用相同操作、参数与执行条件的授权",
  },
];

const TOOL_LABELS: Record<string, string> = {
  read_file: "读取文件",
  list_files: "浏览目录",
  search_files: "搜索代码",
  edit_file: "编辑文件",
  run_command: "执行命令",
  command_status: "查看命令状态",
  cancel_command: "取消命令",
  submit_experiment: "提交科学实验",
  propose_scientific_workflow: "生成实验方案",
  inspect_case: "检查算例数据",
  read_evidence: "查阅来源记录",
  web_search: "检索公开文献",
  web_fetch: "读取外部来源",
};

const EFFECT_LABELS: Record<string, string> = {
  read: "只读访问",
  write: "文件写入",
  command: "命令执行",
  state: "工作空间变更",
  experiment: "科学实验执行",
  network: "网络访问",
  delete: "删除数据",
};

const LOCAL_HOST_ALIASES = new Set([
  "",
  "local",
  "localhost",
  "127.0.0.1",
  "::1",
  "本地",
  "本地工作台",
  "当前工作台",
]);

function stripRemotePrefix(value: string): string {
  return value.trim().replace(/^(?:ssh|remote):/i, "").trim();
}

export function getRiskMeta(risk?: string | null): RiskMeta {
  const normalized = (risk ?? "").trim().toUpperCase();
  if (normalized && Object.hasOwn(RISK_LEVELS, normalized)) {
    return RISK_LEVELS[normalized];
  }
  if (!normalized) {
    return {
      code: "未分级",
      label: "待核验风险",
      description: "未声明风险等级，请核对目标目录与命令后再决定",
      severity: "warning",
    };
  }
  return {
    code: normalized,
    label: "未分级操作",
    description: "未识别的风险等级，请仔细核对执行环境与操作内容后再授权",
    severity: "warning",
  };
}

export function formatApprovalTool(tool?: string | null): string {
  const clean = (tool ?? "").trim();
  if (!clean) return "受控操作";
  return TOOL_LABELS[clean] ?? clean.replaceAll("_", " ");
}

export function formatApprovalEffect(
  effect?: string | null,
  tool?: string | null,
): string {
  const cleanEffect = (effect ?? "").trim().toLowerCase();
  const cleanTool = (tool ?? "").trim();
  if (cleanEffect === "state") {
    if (cleanTool === "edit_file") return "文件写入";
    if (cleanTool === "run_command" || cleanTool === "cancel_command") {
      return "命令执行";
    }
  }
  if (cleanEffect && Object.hasOwn(EFFECT_LABELS, cleanEffect)) {
    return EFFECT_LABELS[cleanEffect];
  }
  return cleanEffect || "受控操作";
}

export function formatApprovalScope(
  scope?: string | null,
): { label: string; shortLabel: string } {
  const clean = (scope ?? "").trim().toLowerCase();
  const match = APPROVAL_SCOPE_OPTIONS.find((item) => item.value === clean);
  if (match) {
    return { label: match.label, shortLabel: match.shortLabel };
  }
  if (!clean) {
    return { label: "仅允许这一次", shortLabel: "仅这一次" };
  }
  return { label: scope!.trim(), shortLabel: scope!.trim() };
}

export function isApprovalPending(status?: string | null): boolean {
  const normalized = (status ?? "").trim().toLowerCase();
  return normalized === "awaiting_user" || normalized === "awaiting_review";
}

export function formatApprovalStatus(
  status?: string | null,
  scope?: string | null,
): ApprovalReceiptMeta {
  const normalized = (status ?? "").trim().toLowerCase();
  const hasScope = !!(scope && scope.trim());
  const scopeMeta = hasScope ? formatApprovalScope(scope) : null;

  switch (normalized) {
    case "awaiting_user":
      return {
        status: normalized,
        resolved: false,
        tone: "warning",
        label: "等待你的确认",
        detail: "请核对执行环境、目录与目标操作后再决定",
      };
    case "awaiting_review":
      return {
        status: normalized,
        resolved: false,
        tone: "warning",
        label: "等待安全审查确认",
        detail: "审查流程需你确认后才继续执行",
      };
    case "approved":
    case "allowed":
      return {
        status: normalized,
        resolved: true,
        tone: "accent",
        label: scopeMeta ? `已批准（${scopeMeta.shortLabel}）` : "已批准",
        detail: scopeMeta ? scopeMeta.label : "已授权并继续执行",
      };
    case "dispatching":
      return {
        status: normalized,
        resolved: true,
        tone: "accent",
        label: scopeMeta
          ? `已批准 · 执行中（${scopeMeta.shortLabel}）`
          : "已批准 · 执行中",
        detail: "已授权并派发至执行环境",
      };
    case "completed":
      return {
        status: normalized,
        resolved: true,
        tone: "accent",
        label: scopeMeta
          ? `已批准并完成（${scopeMeta.shortLabel}）`
          : "已批准并完成",
        detail: "操作已按授权执行完成",
      };
    case "denied":
      return {
        status: normalized,
        resolved: true,
        tone: "danger",
        label: "已拒绝此操作",
        detail: "未执行该操作，Agent 将依据拒绝结果继续处理",
      };
    case "cancelled":
      return {
        status: normalized,
        resolved: true,
        tone: "neutral",
        label: "已取消审批",
        detail: "请求已取消，未执行任何副作用操作",
      };
    case "expired":
      return {
        status: normalized,
        resolved: true,
        tone: "warning",
        label: "审批已过期",
        detail: "当前审批已失效，如需执行请重新发起",
      };
    case "failed":
      return {
        status: normalized,
        resolved: true,
        tone: "danger",
        label: "已批准但执行失败",
        detail: "操作已获授权，但执行返回错误状态",
      };
    default:
      return {
        status: normalized || "unknown",
        resolved: true,
        tone: "neutral",
        label: status?.trim() || "状态待核对",
        detail: "请查看步骤回执确认执行状态",
      };
  }
}

export function formatApprovalExecutor(
  executorId?: string | null,
  workspaceHost?: string | null,
): string {
  const execHost = stripRemotePrefix(executorId ?? "");
  if (execHost && !LOCAL_HOST_ALIASES.has(execHost.toLowerCase())) {
    return `远程 · ${execHost}`;
  }
  const wsHost = stripRemotePrefix(workspaceHost ?? "");
  if (wsHost && !LOCAL_HOST_ALIASES.has(wsHost.toLowerCase())) {
    return `远程 · ${wsHost}`;
  }
  return "本地工作台";
}

export function isRemoteExecutor(
  executorId?: string | null,
  workspaceHost?: string | null,
): boolean {
  return formatApprovalExecutor(executorId, workspaceHost) !== "本地工作台";
}
