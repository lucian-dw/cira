import type {
  Project,
  SessionSettings,
  ActionEnvelope,
  EventEnvelope as ContractEvent,
} from "./contracts";
export type { Project, SessionSettings };
export type EventEnvelope = Required<ContractEvent>;
export type Json = Record<string, any>;
export interface Session {
  id: string;
  project_id: string;
  title: string;
  title_origin: string;
  title_revision: number;
  settings: Required<SessionSettings>;
  settings_revision: number;
  archived: boolean;
  pinned: boolean;
  deleted: boolean;
  active_task_id: string | null;
}
export type FileChange = { path: string; add: number; delete: number };
export interface Turn {
  change_refs?: FileChange[];
  turn_id: string;
  session_id: string;
  started: number;
  ended: number | null;
  finish_reason: string | null;
  partial_text: string;
  steps: number;
  provider: string;
  model: string;
  task_id?: string;
  origin?: string;
  error?: Json;
  active_seconds?: number;
  wait_seconds?: number;
}
export interface Intent {
  intent_id: string;
  turn_id: string;
  group_id?: string;
  call_id: string;
  call_index?: number;
  tool: string;
  arguments: Json;
  result: Json | null;
  status: string;
  created: number;
}
export interface Approval {
  id: string;
  status: string;
  intent_id: string;
  body: ActionEnvelope;
  review: Json | null;
  scope: string | null;
}
export interface SteeringState {
  task_id: string | null;
  turn_id: string | null;
  approval_id: string | null;
  actions: string[];
  pending: Json | null;
}
export interface Snapshot {
  session?: Json | null;
  metadata: Session;
  project: Project;
  turns: Turn[];
  messages: Json[];
  intents: Intent[];
  events: Json[];
  approvals: Approval[];
  capabilities: Json;
  window: Json;
  context: Json | null;
  budget: Json;
  cursor: number;
  live_cursor: number;
  tasks: Json[];
  submissions?: Json[];
  steering?: SteeringState | null;
  delivery_notices?: { inbox_id: string; text: string }[];
  report: Json | null;
  linked_study_ids: string[];
  inspector: {
    counts: { actions: number; files: number; commands: number };
    commands: {
      intent_id: string;
      turn_id: string;
      task_id: string | null;
      command: string;
      status: string;
      exit_code: number | null;
      output: string;
      error: unknown;
    }[];
    changes: { path: string; task_id: string; updated: number }[];
  };
}

export class ApiError extends Error {
  status: number;
  code?: string;
  details: Json;
  constructor(status: number, details: Json) {
    super(typeof details.error === "string" ? details.error : `HTTP ${status}`);
    this.name = "ApiError";
    this.status = status;
    this.code = details.code;
    this.details = details;
  }
}

function connectionError(error: unknown): never {
  if (error instanceof TypeError) throw new ApiError(0, {
    error: "工作台连接暂时中断。连接恢复后可继续查看会话。",
    detail: error.message,
  });
  throw error;
}

export async function api<T = any>(
  path: string,
  method = "GET",
  body?: unknown,
  signal?: AbortSignal,
  options?: { headers?: Record<string, string> },
): Promise<T> {
  let response!: Response;
  let text!: string;
  for (let attempt = 0; ; attempt++) {
    try {
      response = await fetch("/api" + path, {
        method, signal,
        headers: {
          ...(method === "GET" ? {} : {
            "Content-Type": "application/json",
            "X-Research-Client": "desktop",
          }),
          ...options?.headers,
        },
        body: body === undefined ? undefined : JSON.stringify(body),
      });
      text = await response.text();
      break;
    } catch (error) {
      // Only reads are replayed. A lost write receipt must be reconciled by its caller.
      if (method !== "GET" || !(error instanceof TypeError) || signal?.aborted || attempt >= 2)
        connectionError(error);
      await new Promise((resolve) => setTimeout(resolve, 500 * (attempt + 1)));
    }
  }
  let data: any;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    throw new ApiError(response.status, {
      error: `服务返回了无法读取的响应（HTTP ${response.status}）`,
    });
  }
  if (!response.ok) throw new ApiError(response.status, data ?? {});
  return data;
}
export const number = (value: number | null | undefined) =>
  value == null
    ? "—"
    : new Intl.NumberFormat("en-US", { maximumFractionDigits: 1 }).format(
        value,
      );
export const tokens = (value: number) =>
  value >= 1048576
    ? `${(value / 1048576).toFixed(1)}M`
    : value >= 1024
      ? `${Math.round(value / 1024)}K`
      : String(value);
export const duration = (seconds: number) =>
  seconds < 60
    ? `${seconds.toFixed(1)}s`
    : `${Math.floor(seconds / 60)}m ${Math.floor(seconds % 60)}s`;
export const statusLabel: Record<string, string> = {
  completed: "完成",
  completed_with_failures: "部分完成",
  running: "执行中",
  submitting: "提交中",
  resource_wait: "等待算力",
  prepared: "准备",
  dispatched: "执行中",
  waiting_approval: "等待审批",
  waiting_for_command: "等待命令",
  waiting_for_ssh: "等待远程命令",
  waiting_for_experiment: "等待实验",
  needs_input: "等待确认",
  model_error: "请求失败",
  tool_error: "工具执行失败",
  runtime_error: "运行环境异常",
  error: "执行失败",
  budget_exhausted: "达到运行上限",
  context_limit: "上下文需压缩",
  step_limit: "达到本轮步数上限",
  denied: "已拒绝",
  cancelled: "已停止",
  cancelled_before_dispatch: "未执行",
  cancelling: "正在请求停止",
  stopping: "正在停止，等待执行回执",
  inflight_after_cancel: "等待执行收尾",
  queued_steer: "已排队",
  queued_interrupt: "正在转向",
  applying: "正在转向",
  withdrawn: "已撤回",
  expired_queued: "上次未送达",
  steered: "已转向",
  preempted: "已转向",
  waiting_for_configuration: "等待配置实验",
  deadline: "超时",
  timed_out: "执行超时",
  failed: "失败",
  unknown: "待核对",
  interrupted: "已中断",
  reconciled: "已恢复",
};
