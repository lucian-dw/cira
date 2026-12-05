import { useEffect, useState } from "react";
import {
  Ban,
  CheckCircle2,
  Clock,
  FileCode2,
  FolderOpen,
  Globe,
  Laptop,
  LoaderCircle,
  Server,
  ShieldAlert,
  ShieldCheck,
  Terminal,
  XCircle,
} from "lucide-react";
import { api, type Approval, type Snapshot } from "../../lib/api";
import { submitDurably } from "../../lib/turnSubmission";
import { useWorkspaceLocation } from "../../lib/useWorkspaceLocation";
import Select from "../../components/ui/Select";
import {
  APPROVAL_SCOPE_OPTIONS,
  formatApprovalEffect,
  formatApprovalExecutor,
  formatApprovalStatus,
  formatApprovalTool,
  getRiskMeta,
  isApprovalPending,
  isRemoteExecutor,
  type ApprovalScopeValue,
} from "./approvalMeta";

export type ApprovalReceiptProps = {
  status: string;
  scope?: string | null;
  risk?: string | null;
  compact?: boolean;
};

export function ApprovalReceipt({
  status,
  scope,
  risk,
  compact = false,
}: ApprovalReceiptProps) {
  const receipt = formatApprovalStatus(status, scope);
  const riskMeta = risk ? getRiskMeta(risk) : null;
  const normalized = status.trim().toLowerCase();

  const Icon =
    normalized === "denied" || normalized === "failed"
      ? XCircle
      : normalized === "cancelled"
        ? Ban
        : normalized === "expired"
          ? Clock
          : CheckCircle2;

  return (
    <span
      className={`approval-receipt is-${receipt.tone}${compact ? " is-compact" : ""}`}
      title={
        riskMeta
          ? `${receipt.detail}（${riskMeta.label} · ${riskMeta.code}）`
          : receipt.detail
      }
    >
      <Icon size={compact ? 12 : 13} aria-hidden="true" />
      <span>{receipt.label}</span>
      {!compact && riskMeta && (
        <span className="approval-receipt-risk">{riskMeta.code}</span>
      )}
    </span>
  );
}

export type ApprovalCardProps = {
  approval: Approval;
  snapshot: Snapshot;
  refresh: () => Promise<void>;
  onError: (s: string) => void;
  workspaceHost?: string;
};

function summarizeTarget(approval: Approval): {
  command?: string;
  targets: string[];
  primaryText: string;
} {
  const body = approval.body;
  const rawCommand = body.args?.command;
  const command =
    typeof rawCommand === "string" && rawCommand.trim()
      ? rawCommand.trim()
      : undefined;
  const targets = (body.targets ?? [])
    .map((item) => String(item).trim())
    .filter((item) => item && item !== ".");
  const fallbackPath =
    typeof body.args?.path === "string" && body.args.path.trim()
      ? body.args.path.trim()
      : undefined;
  const effectiveTargets = targets.length
    ? targets
    : fallbackPath
      ? [fallbackPath]
      : [];
  const primaryText =
    command ??
    (effectiveTargets.length
      ? effectiveTargets.join(", ")
      : formatApprovalTool(body.tool));
  return { command, targets: effectiveTargets, primaryText };
}

export function ApprovalCard({
  approval,
  snapshot,
  refresh,
  onError,
  workspaceHost,
}: ApprovalCardProps) {
  const workspace = useWorkspaceLocation();
  const [scope, setScope] = useState<ApprovalScopeValue>(() => {
    const initial = approval.scope;
    return initial === "session" || initial === "project" ? initial : "once";
  });
  const [busy, setBusy] = useState<"" | "allow" | "deny" | "steer">("");
  const [receipt, setReceipt] = useState<Approval | null>(null);
  const [steerOpen, setSteerOpen] = useState(false);
  const [steerText, setSteerText] = useState("");

  useEffect(() => {
    setReceipt(null);
    setBusy("");
    setSteerOpen(false);
    setSteerText("");
    const nextScope = approval.scope;
    setScope(
      nextScope === "session" || nextScope === "project" ? nextScope : "once",
    );
  }, [approval.id]);

  const body = approval.body;
  const riskMeta = getRiskMeta(body.risk);
  const resolvedHost =
    workspaceHost ?? (workspace?.mode === "remote" ? workspace.host : undefined);
  const executorId = body.executor_id || snapshot.project?.executor_id;
  const executorLabel = formatApprovalExecutor(executorId, resolvedHost);
  const remote = isRemoteExecutor(executorId, resolvedHost);
  const toolLabel = formatApprovalTool(body.tool);
  const effectLabel = formatApprovalEffect(body.effect, body.tool);
  const { command, targets, primaryText } = summarizeTarget(approval);
  const networkTargets = (body.network ?? []).filter(Boolean);
  const reviewReason =
    typeof approval.review?.reason === "string"
      ? approval.review.reason.trim()
      : "";

  const current = receipt?.id === approval.id && isApprovalPending(approval.status) ? receipt : approval;
  const effectiveStatus = current.status;
  const effectiveScope = current.scope;
  const pending = isApprovalPending(effectiveStatus);

  const canRejectAndSteer = Boolean(
    pending &&
      effectiveStatus === "awaiting_user" &&
      snapshot.steering?.actions?.includes("reject_and_steer") &&
      snapshot.steering?.approval_id === approval.id &&
      snapshot.steering?.task_id &&
      snapshot.steering?.turn_id,
  );

  async function decide(decision: "allow" | "deny") {
    if (busy) return;
    setBusy(decision);
    try {
      const decisionReceipt = await api<Approval>("/approvals/" + approval.id + "/decide", "POST", {
        decision,
        scope,
      });
      setReceipt(decisionReceipt);
      await refresh();
    } catch (e) {
      onError(String(e));
    } finally {
      setBusy("");
    }
  }

  async function rejectAndSteer() {
    const instruction = steerText.trim();
    if (busy || !instruction || !canRejectAndSteer || !snapshot.steering?.task_id || !snapshot.steering?.turn_id) return;
    setBusy("steer");
    try {
      const result = await submitDurably(
        snapshot.metadata.id,
        {
          mode: "interrupt",
          expected_task_id: snapshot.steering.task_id,
          expected_turn_id: snapshot.steering.turn_id,
          expected_approval_id: approval.id,
          instruction,
          attachment_ids: [],
          resume: false,
        },
        api,
        localStorage,
        () => crypto.randomUUID(),
      );
      setSteerOpen(false);
      setSteerText("");
      if (result.receipt.error) onError(result.receipt.error);
      window.dispatchEvent(new Event("cira:capabilities-changed"));
      await refresh();
    } catch (e) {
      onError(String(e));
      try { await refresh(); } catch { /* ignore */ }
    } finally {
      setBusy("");
    }
  }

  if (!pending) {
    return (
      <div
        className="approval-card approval-card-resolved"
        role="status"
        aria-live="polite"
      >
        <div className="approval-resolved-row">
          <ApprovalReceipt
            status={effectiveStatus}
            scope={effectiveScope}
            risk={body.risk}
          />
          <span className="approval-resolved-env">{executorLabel}</span>
        </div>
        <code className="approval-resolved-target" title={primaryText}>
          {primaryText}
        </code>
      </div>
    );
  }

  const HeadingIcon =
    riskMeta.severity === "warning" || riskMeta.severity === "danger"
      ? ShieldAlert
      : ShieldCheck;
  const ActionIcon = body.tool === "run_command" ? Terminal : FileCode2;
  const EnvIcon = remote ? Server : Laptop;

  return (
    <section
      className="approval-card"
      data-risk-severity={riskMeta.severity}
      aria-label="权限审批"
    >
      <header className="approval-heading">
        <div className="approval-title-group">
          <HeadingIcon size={16} aria-hidden="true" />
          <strong>
            {effectiveStatus === "awaiting_review"
              ? "需要安全审查确认"
              : "需要执行确认"}
          </strong>
        </div>
        <span
          className={`risk-tag is-${riskMeta.severity}`}
          title={riskMeta.description}
        >
          <span>{riskMeta.label}</span>
          <code className="risk-code">{riskMeta.code}</code>
        </span>
      </header>

      <dl className="approval-meta">
        <div>
          <dt>
            <ActionIcon size={12} aria-hidden="true" />
            <span>操作类型</span>
          </dt>
          <dd>
            {toolLabel}
            {effectLabel && effectLabel !== toolLabel ? ` · ${effectLabel}` : ""}
          </dd>
        </div>

        <div>
          <dt>
            <EnvIcon size={12} aria-hidden="true" />
            <span>执行环境</span>
          </dt>
          <dd>
            <span className={`approval-env-badge${remote ? " is-remote" : ""}`}>
              {executorLabel}
            </span>
          </dd>
        </div>

        {body.cwd && (
          <div className="approval-meta-wide">
            <dt>
              <FolderOpen size={12} aria-hidden="true" />
              <span>工作目录</span>
            </dt>
            <dd>
              <code className="approval-path">{body.cwd}</code>
            </dd>
          </div>
        )}

        {command && targets.length > 0 && (
          <div className="approval-meta-wide">
            <dt>
              <FileCode2 size={12} aria-hidden="true" />
              <span>涉及路径</span>
            </dt>
            <dd>
              <code className="approval-path">{targets.join("，")}</code>
            </dd>
          </div>
        )}

        {networkTargets.length > 0 && (
          <div className="approval-meta-wide">
            <dt>
              <Globe size={12} aria-hidden="true" />
              <span>网络访问</span>
            </dt>
            <dd>
              <code className="approval-path">{networkTargets.join("，")}</code>
            </dd>
          </div>
        )}
      </dl>

      <div className="approval-target-block">
        <span className="approval-target-label">
          {command ? "待执行命令" : targets.length > 0 ? "目标路径" : "目标动作"}
        </span>
        <code className="approval-target">{primaryText}</code>
      </div>

      {reviewReason && (
        <p className="approval-review-reason">
          <strong>Auto-review 审查意见：</strong>
          <span>{reviewReason}</span>
        </p>
      )}

      <div className="approval-actions">
        <div className="approval-scope-field">
          <Select
            aria-label="批准范围"
            value={scope}
            onValueChange={(next) =>
              setScope(
                next === "session" || next === "project" ? next : "once",
              )
            }
            disabled={!!busy}
            options={APPROVAL_SCOPE_OPTIONS.map((opt) => ({
              value: opt.value,
              label: opt.label,
              description: opt.description,
            }))}
          />
        </div>
        <div className="approval-decision-buttons">
          {canRejectAndSteer && (
            <button
              type="button"
              className="approval-deny-btn approval-steer-btn"
              disabled={!!busy}
              onClick={() => setSteerOpen((open) => !open)}
            >
              拒绝并转向
            </button>
          )}
          <button
            type="button"
            className="approval-deny-btn"
            disabled={!!busy}
            onClick={() => void decide("deny")}
          >
            {busy === "deny" ? (
              <>
                <LoaderCircle size={13} className="spinner" aria-hidden="true" />
                正在拒绝…
              </>
            ) : (
              "拒绝此操作"
            )}
          </button>
          <button
            type="button"
            className="primary approval-allow-btn"
            disabled={!!busy}
            onClick={() => void decide("allow")}
          >
            {busy === "allow" ? (
              <>
                <LoaderCircle size={13} className="spinner" aria-hidden="true" />
                正在批准…
              </>
            ) : (
              "批准并继续"
            )}
          </button>
        </div>
      </div>
      {canRejectAndSteer && steerOpen && (
        <div className="approval-steer-box" role="region" aria-label="拒绝此操作并转向">
          <input
            type="text"
            className="approval-steer-input"
            value={steerText}
            disabled={busy === "steer"}
            placeholder="说明希望改做的新要求（将拒绝此操作并在本任务中接续）"
            onChange={(e) => setSteerText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.nativeEvent.isComposing && steerText.trim()) {
                e.preventDefault();
                void rejectAndSteer();
              } else if (e.key === "Escape") {
                setSteerOpen(false);
              }
            }}
          />
          <button
            type="button"
            className="primary approval-allow-btn"
            disabled={!!busy || !steerText.trim()}
            onClick={() => void rejectAndSteer()}
          >
            {busy === "steer" ? (
              <>
                <LoaderCircle size={13} className="spinner" aria-hidden="true" />
                正在转向…
              </>
            ) : (
              "确认拒绝并转向"
            )}
          </button>
        </div>
      )}
    </section>
  );
}

export default ApprovalCard;
