import { useMemo } from "react";
import {
  AlertCircle,
  ChevronRight,
  Play,
  PlugZap,
  RotateCw,
} from "lucide-react";
import { CopyButton } from "../../lib/Markdown";
import Disclosure from "../../components/ui/Disclosure";

export type ErrorLike = {
  message?: string;
  status?: number | string | null;
  code?: string;
  detail?: string;
  suggestion?: string;
  [key: string]: unknown;
};

export type ErrorRecoveryCardProps = {
  /** Backend error object (e.g. `turn.error`) or plain error string. */
  error: ErrorLike | string;
  /** Optional heading override. */
  title?: string;
  /** Optional fallback recovery guidance when `error.suggestion` is empty. */
  suggestion?: string;
  /** Optional recovery action handlers. */
  onRetry?: () => void;
  retryLabel?: string;
  onResume?: () => void;
  resumeLabel?: string;
  onOpenConnections?: () => void;
  connectionsLabel?: string;
  /** Disables recovery buttons while an action is running. */
  busy?: boolean;
  /** Set true only for newly surfaced live errors so historical turns do not re-announce. */
  live?: boolean;
  className?: string;
};

function defaultSuggestionForStatus(
  status: number | string | null | undefined,
): string {
  const code = typeof status === "string" ? Number(status) : status;
  if (!code || !Number.isFinite(code)) return "";
  if (code === 401 || code === 403) {
    return "请检查当前 API 连接的密钥、权限范围或模型访问配置，确认后重试。";
  }
  if (code === 404) {
    return "当前配置的模型标识或服务端点不可用，请检查 API 连接设置。";
  }
  if (code === 429) {
    return "模型服务暂时触发速率或额度限制，建议稍后重试或切换其他可用连接。";
  }
  if (code >= 500 && code < 600) {
    return "上游模型服务暂时返回异常，稍后重试或继续任务通常可恢复。";
  }
  return "";
}

export default function ErrorRecoveryCard({
  error,
  title,
  suggestion,
  onRetry,
  retryLabel = "重新尝试",
  onResume,
  resumeLabel = "继续任务",
  onOpenConnections,
  connectionsLabel = "检查 API 连接",
  busy = false,
  live = false,
  className = "",
}: ErrorRecoveryCardProps) {
  const normalized: ErrorLike = useMemo(() => {
    if (typeof error === "string") {
      if (error.trim() === "approval_required") {
        return {
          message: "当前操作需要人工审批",
          detail: "原轮次已暂停等待审批，之前的排队指令未执行。",
          suggestion: "请先处理待审批操作，或在输入框重新说明替代方向后点击「拒绝并转向」。",
        };
      }
      return { message: "请求未能完成", detail: error };
    }
    return error ?? { message: "请求未能完成" };
  }, [error]);

  const resolvedTitle =
    title?.trim() ||
    (typeof normalized.message === "string" && normalized.message.trim()) ||
    "执行过程中出现异常";

  const statusValue =
    normalized.status !== undefined &&
    normalized.status !== null &&
    String(normalized.status).trim() !== "" &&
    String(normalized.status) !== "0"
      ? String(normalized.status)
      : "";

  const errorCode =
    typeof normalized.code === "string" && normalized.code.trim()
      ? normalized.code.trim()
      : "";

  const detailText =
    typeof normalized.detail === "string" &&
    normalized.detail.trim() &&
    normalized.detail.trim() !== resolvedTitle
      ? normalized.detail.trim()
      : "";

  const suggestionText =
    (typeof normalized.suggestion === "string" &&
      normalized.suggestion.trim()) ||
    suggestion?.trim() ||
    defaultSuggestionForStatus(normalized.status);

  const techJson = useMemo(() => {
    try {
      return JSON.stringify(normalized, null, 2);
    } catch {
      return String(error);
    }
  }, [normalized, error]);

  const hasActions = Boolean(onRetry || onResume || onOpenConnections);

  return (
    <div
      className={`error-card error-recovery-card${className ? ` ${className}` : ""}`}
      role={live ? "alert" : "region"}
      aria-label={resolvedTitle}
    >
      <div className="error-card-head">
        <span className="error-card-icon" aria-hidden="true">
          <AlertCircle size={16} />
        </span>
        <strong className="error-card-title">{resolvedTitle}</strong>
        {statusValue && (
          <span className="error-status-badge">HTTP {statusValue}</span>
        )}
        {errorCode && <span className="error-code-badge">{errorCode}</span>}
      </div>

      {detailText && <p className="error-card-detail">{detailText}</p>}

      {suggestionText && (
        <p className="error-card-suggestion">
          <span className="error-suggestion-label">建议下一步：</span>
          {suggestionText}
        </p>
      )}

      {hasActions && (
        <div className="error-card-actions">
          {onRetry && (
            <button
              type="button"
              className="error-action-btn is-primary"
              disabled={busy}
              onClick={onRetry}
            >
              <RotateCw size={13} aria-hidden="true" />
              <span>{retryLabel}</span>
            </button>
          )}
          {onResume && (
            <button
              type="button"
              className="error-action-btn"
              disabled={busy}
              onClick={onResume}
            >
              <Play size={13} aria-hidden="true" />
              <span>{resumeLabel}</span>
            </button>
          )}
          {onOpenConnections && (
            <button
              type="button"
              className="error-action-btn"
              disabled={busy}
              onClick={onOpenConnections}
            >
              <PlugZap size={13} aria-hidden="true" />
              <span>{connectionsLabel}</span>
            </button>
          )}
        </div>
      )}

      <Disclosure
        className="error-card-tech"
        trigger={({ open, buttonProps }) => (
          <button {...buttonProps} className="error-card-tech-trigger">
            <ChevronRight
              size={12}
              aria-hidden="true"
              className={`ui-disclosure-chevron${open ? " is-open" : ""}`}
            />
            <span>{open ? "收起技术详情" : "查看技术详情"}</span>
          </button>
        )}
      >
        <div className="error-card-tech-body">
          <pre>{techJson}</pre>
          <div className="error-card-tech-footer">
            <CopyButton
              text={techJson}
              label="复制诊断信息"
              buttonText="复制诊断信息"
            />
          </div>
        </div>
      </Disclosure>
    </div>
  );
}
