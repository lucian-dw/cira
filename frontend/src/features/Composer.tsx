import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
} from "react";
import {
  AlertTriangle,
  ArrowUp,
  Check,
  ChevronDown,
  CornerDownLeft,
  FlaskConical,
  LoaderCircle,
  LocateFixed,
  Paperclip,
  Play,
  PlugZap,
  ShieldAlert,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  Square,
  X,
  Zap,
} from "lucide-react";
import { api, ApiError, tokens, type Json, type Session, type Snapshot } from "../lib/api";
import { STORAGE_KEYS, readStorageJson, writeStorageJson } from "../lib/storageKeys";
import { useSubmissionFeedback, type SubmissionFeedback } from "./submissionFeedback/state";
import RecoveryCard from "./submissionFeedback/RecoveryCard";
import type { Detail } from "./Conversation";
import Select from "../components/ui/Select";
import { submitDurably } from "../lib/turnSubmission";
import { composerState } from "../lib/composerState";
import { clipboardImages, imageAttachmentError, originalAttachmentUrl, previewAttachmentUrl, uploadAttachment } from "../lib/attachments";
import ImagePreview from "../components/ImagePreview";
import { useWorkspaceLocation } from "../lib/useWorkspaceLocation";
import { useTextQuotes, quoteInstruction } from "./textQuotes/quoteDraft";
import { QuoteSelection } from "./textQuotes/QuoteSelection";
import { QuoteShelf } from "./textQuotes/QuoteShelf";
import {
  EXPERIMENT_MODALITIES,
  POLICY_META,
  SlimReturnIcon,
  effortBars,
  formatEffortLabel,
  type ExperimentModalityId,
} from "./composer/composerMeta";
import { SteerQueueBar } from "./composer/SteerQueueBar";

export type { ExperimentModalityId };

const CONTEXT_HOVER_OPEN_MS = 160;
const CONTEXT_HOVER_CLOSE_MS = 180;

export type ComposerProps = {
  snapshot: Snapshot;
  profiles: Json[];
  apiConfigured: boolean;
  onError: (s: string) => void;
  refresh: () => Promise<void>;
  openDetail: (d: Detail) => void;
  onSent: () => void;
  pendingDraftCount?: number;
  onFocusPending?: () => void;
  onCreateExperiment?: (libraryId: ExperimentModalityId) => Promise<void> | void;
  creatingExperiment?: boolean;
};

export default function Composer({
  snapshot,
  profiles,
  apiConfigured,
  onError,
  refresh,
  openDetail,
  onSent,
  pendingDraftCount = 0,
  onFocusPending,
  onCreateExperiment,
  creatingExperiment = false,
}: ComposerProps) {
  const sid = snapshot.metadata.id;
  const setting = snapshot.metadata.settings;
  const [permissionReceipt, setPermissionReceipt] = useState<Session | null>(null);
  // Prefer the confirmed receipt until an equally recent snapshot arrives.
  const permissionMode =
    permissionReceipt?.id === sid &&
    permissionReceipt.settings_revision > snapshot.metadata.settings_revision
      ? permissionReceipt.settings.permission_mode
      : setting.permission_mode;
  const [draft, setDraft] = useState(
    () => localStorage.getItem("cira.draft." + sid) ?? "",
  );
  const [menu, setMenu] = useState<
    "experiment" | "model" | "permission" | "context" | null
  >(null);
  const [hoverContext, setHoverContext] = useState(false);
  const [confirmFullAccess, setConfirmFullAccess] = useState(false);
  const [agreedRisk, setAgreedRisk] = useState(false);
  const [busy, setBusy] = useState(false);
  const [attachments, setAttachments] = useState<Json[]>([]);
  const [withdrawingId, setWithdrawingId] = useState<string | null>(null);
  const [promotingId, setPromotingId] = useState<string | null>(null);
  const [dismissedExpiredIds, setDismissedExpiredIds] = useState<string[]>([]);
  const submitting = useRef(false);
  const { quotes, quoteDraft } = useTextQuotes(sid);
  const { feedback, feedbackStore } = useSubmissionFeedback(sid, snapshot.submissions);
  const [submissionNotice, setSubmissionNotice] = useState("");
  const [rejectedDraft, setRejectedDraft] = useState<string | null>(null);
  const hasPayloadRef = useRef(false);
  const [uploading, setUploading] = useState(false);
  const [uploadProgress, setUploadProgress] = useState({ name: "", percent: 0 });
  const [attachmentsLoading, setAttachmentsLoading] = useState(true);
  const [dragging, setDragging] = useState(false);
  const upload = useRef<AbortController | null>(null);
  const wrap = useRef<HTMLDivElement>(null);
  const workspace = useWorkspaceLocation();
  const host = workspace?.host || "当前工作台";
  const composing = useRef(false);
  const file = useRef<HTMLInputElement>(null);
  const area = useRef<HTMLTextAreaElement>(null);
  const menuRoot = useRef<HTMLDivElement>(null);
  const experimentTriggerRef = useRef<HTMLButtonElement>(null);
  const modelTriggerRef = useRef<HTMLButtonElement>(null);
  const permissionTriggerRef = useRef<HTMLButtonElement>(null);
  const contextTriggerRef = useRef<HTMLButtonElement>(null);
  const experimentPopoverRef = useRef<HTMLDivElement>(null);
  const modelPopoverRef = useRef<HTMLDivElement>(null);
  const permissionPopoverRef = useRef<HTMLDivElement>(null);
  const focusPopoverOnOpen = useRef(false);
  const hoverOpenTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const hoverCloseTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const clearContextHoverTimers = useCallback(() => {
    if (hoverOpenTimer.current) {
      clearTimeout(hoverOpenTimer.current);
      hoverOpenTimer.current = null;
    }
    if (hoverCloseTimer.current) {
      clearTimeout(hoverCloseTimer.current);
      hoverCloseTimer.current = null;
    }
  }, []);

  useEffect(() => () => clearContextHoverTimers(), [clearContextHoverTimers]);

  const closeMenu = useCallback(
    (restoreFocus = false) => {
      const current = menu;
      clearContextHoverTimers();
      setMenu(null);
      setConfirmFullAccess(false);
      setHoverContext(false);
      if (restoreFocus && current) {
        const trigger =
          current === "experiment"
            ? experimentTriggerRef.current
            : current === "model"
              ? modelTriggerRef.current
              : current === "permission"
                ? permissionTriggerRef.current
                : contextTriggerRef.current;
        requestAnimationFrame(() => trigger?.focus());
      }
    },
    [clearContextHoverTimers, menu],
  );

  useEffect(() => {
    if (!focusPopoverOnOpen.current) return;
    if (menu !== "experiment" && menu !== "model" && menu !== "permission")
      return;
    focusPopoverOnOpen.current = false;
    const container =
      menu === "experiment"
        ? experimentPopoverRef.current
        : menu === "model"
          ? modelPopoverRef.current
          : permissionPopoverRef.current;
    if (!container) return;
    const preferred =
      container.querySelector<HTMLButtonElement>(
        'button[data-menu-item="true"].selected:not(:disabled)',
      ) ??
      container.querySelector<HTMLButtonElement>(
        'button[data-menu-item="true"]:not(:disabled)',
      );
    requestAnimationFrame(() => preferred?.focus());
  }, [menu]);

  useEffect(() => {
    const controller = new AbortController();
    api<Json[]>(`/sessions/${sid}/attachments`, "GET", undefined, controller.signal)
      .then((saved) => {
        const removed = readStorageJson<string[]>(
          localStorage,
          STORAGE_KEYS.removedAttachments(sid),
          [],
        );
        setAttachments(
          saved.filter((item) => !removed.includes(item.attachment_id)),
        );
      })
      .catch((e) => {
        if (!controller.signal.aborted) onError(String(e));
      })
      .finally(() => {
        if (!controller.signal.aborted) setAttachmentsLoading(false);
      });
    return () => {
      controller.abort();
      upload.current?.abort();
    };
  }, [sid]);

  async function addFiles(files: File[]) {
    if (!files.length || upload.current || busy) return;
    const controller = new AbortController();
    upload.current = controller;
    setUploading(true);
    try {
      for (const chosen of files) {
        setUploadProgress({ name: chosen.name, percent: 0 });
        const attachment = await uploadAttachment(sid, chosen, {
          signal: controller.signal,
          onProgress: (percent) =>
            setUploadProgress({ name: chosen.name, percent }),
        });
        setAttachments((old) => [...old, attachment]);
      }
    } catch (error) {
      if (!controller.signal.aborted) onError(String(error));
    } finally {
      upload.current = null;
      setUploading(false);
    }
  }

  useEffect(() => {
    const target = wrap.current?.closest("main");
    if (!target) return;
    let depth = 0;
    const acceptsFiles = (event: DragEvent) =>
      event.dataTransfer?.types.includes("Files") &&
      !(event.target as Element).closest(".conversation-workflow");
    const over = (event: DragEvent) => {
      if (!acceptsFiles(event)) return;
      event.preventDefault();
      event.dataTransfer!.dropEffect =
        busy || uploading || attachmentsLoading ? "none" : "copy";
    };
    const enter = (event: DragEvent) => {
      if (acceptsFiles(event)) {
        depth++;
        setDragging(true);
      }
    };
    const leave = () => {
      if (--depth <= 0) {
        depth = 0;
        setDragging(false);
      }
    };
    const drop = (event: DragEvent) => {
      if (!acceptsFiles(event)) return;
      event.preventDefault();
      depth = 0;
      setDragging(false);
      if (!attachmentsLoading)
        void addFiles(Array.from(event.dataTransfer!.files));
    };
    target.addEventListener("dragover", over);
    target.addEventListener("dragenter", enter);
    target.addEventListener("dragleave", leave);
    target.addEventListener("drop", drop);
    return () => {
      target.removeEventListener("dragover", over);
      target.removeEventListener("dragenter", enter);
      target.removeEventListener("dragleave", leave);
      target.removeEventListener("drop", drop);
    };
  }, [busy, uploading, attachmentsLoading]);

  useEffect(() => {
    const append = (event: Event) => {
      const value = (event as CustomEvent<{ sid: string; evidence: Json }>)
        .detail;
      if (value.sid !== sid) return;
      setDraft(
        (old) =>
          `${old}${old ? "\n" : ""}请分析所选证据：${JSON.stringify(value.evidence)}`,
      );
      requestAnimationFrame(() => area.current?.focus());
    };
    window.addEventListener("cira:append-evidence", append);
    return () => window.removeEventListener("cira:append-evidence", append);
  }, [sid]);

  useEffect(() => {
    if (!menu) return;
    const dismiss = (event: PointerEvent) => {
      const target = event.target as Element | null;
      if (target?.closest?.(".ui-select-popup")) return;
      if (!menuRoot.current?.contains(target as Node)) {
        closeMenu(false);
      }
    };
    document.addEventListener("pointerdown", dismiss, true);
    return () => document.removeEventListener("pointerdown", dismiss, true);
  }, [menu, closeMenu]);

  useEffect(() => {
    if (!menu && !hoverContext && !confirmFullAccess) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.defaultPrevented) return;
      event.preventDefault();
      closeMenu(menu !== null || confirmFullAccess);
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [menu, hoverContext, confirmFullAccess, closeMenu]);

  useEffect(() => {
    localStorage.setItem("cira.draft." + sid, draft);
  }, [sid, draft]);

  useEffect(() => {
    if (area.current) {
      area.current.style.height = "auto";
      area.current.style.height =
        Math.min(180, area.current.scrollHeight) + "px";
    }
  }, [draft]);

  const {
    replying: live,
    awaitingApproval: approval,
    canSubmit,
    canSteer,
    canInterrupt,
    canWithdrawSteer,
    canPromoteSteer,
    canRejectAndSteer,
    rejectApprovalId,
    pendingSteer,
    canStopReply,
    canResume,
    stopping,
  } = composerState(snapshot);
  const imageError = imageAttachmentError(attachments, snapshot.capabilities.vision);
  const hasPayload = Boolean(draft.trim() || attachments.length || quotes.length);
  hasPayloadRef.current = hasPayload;
  const baseSendReady = !feedback && apiConfigured && !busy && !uploading && !attachmentsLoading && !imageError;
  const readyToSend = baseSendReady && canSubmit;
  const readyToSteer = baseSendReady && canSteer;
  const readyToInterrupt = baseSendReady && canInterrupt;
  const readyToRejectAndSteer = baseSendReady && canRejectAndSteer && Boolean(rejectApprovalId);
  const readyForAction = readyToSend || readyToSteer;
  const turning = pendingSteer?.status === "queued_interrupt" || pendingSteer?.status === "applying";
  const pendingStatus = turning ? "正在转向" : "已排队";
  const expiredSteer = [...(snapshot.submissions ?? [])]
    .reverse()
    .find(
      (item) =>
        (item.status === "expired_queued" ||
          (item.status === "failed" && (item.mode === "steer" || item.mode === "interrupt") && !item.turn_id)) &&
        !dismissedExpiredIds.includes(item.request_id),
    );

  const releaseRemovedAttachments = (ids: string[]) => {
    if (!ids.length) return;
    const key = STORAGE_KEYS.removedAttachments(sid);
    const restored = new Set(ids);
    const saved = readStorageJson<string[]>(localStorage, key, []);
    writeStorageJson(localStorage, key, saved.filter((id) => !restored.has(id)));
  };

  const reloadPendingAttachments = async () => {
    try {
      const saved = await api<Json[]>(`/sessions/${sid}/attachments`, "GET");
      const removed = readStorageJson<string[]>(
        localStorage,
        STORAGE_KEYS.removedAttachments(sid),
        [],
      );
      setAttachments(saved.filter((item) => !removed.includes(item.attachment_id)));
    } catch {
      /* Snapshot refresh remains authoritative. */
    }
  };

  const model = apiConfigured
    ? (snapshot.capabilities.model_alias ?? "已配置模型")
    : "未连接模型";
  const rawEffort =
    snapshot.capabilities.effective_effort ??
    snapshot.capabilities.requested_effort ??
    "default";
  const cleanEffort = formatEffortLabel(rawEffort);
  const bars = effortBars(rawEffort);

  const input = snapshot.window.current_input_tokens ?? 0;
  const max = snapshot.window.input_limit;
  const percent = max ? Math.min(100, Math.max(0, (100 * input) / max)) : 0;
  const roundedPercent = Math.round(percent);
  const contextPressure: "high" | "warn" | "normal" =
    percent >= 90 ? "high" : percent >= 75 ? "warn" : "normal";

  const update = async (change: Json) => {
    try {
      await api("/sessions/" + sid + "/settings", "PATCH", change);
      await refresh();
    } catch (e) {
      onError(String(e));
    }
  };

  async function deliver(record: SubmissionFeedback) {
    if (submitting.current) return;
    submitting.current = true;
    try {
      feedbackStore.save({ ...record, status: "sending", error: undefined });
      const key = "cira.submission." + sid;
      if (record.status !== "sending" && !localStorage.getItem(key)) localStorage.setItem(key, JSON.stringify(record.payload));
      const result = await submitDurably(sid, record.payload, api, localStorage, () => record.payload.request_id);
      if (feedbackStore.snapshot()?.payload.request_id === record.payload.request_id)
        feedbackStore.save({ ...record, payload: result.payload, status: "accepted" });
      onSent();
      if (result.receipt.error) onError(result.receipt.error);
    } catch (e) {
      const explicitReject =
        e instanceof ApiError &&
        e.status >= 400 &&
        e.status < 500 &&
        e.status !== 408 &&
        e.status !== 429;
      if (explicitReject) {
        const key = "cira.submission." + sid;
        const pendingRaw = localStorage.getItem(key);
        if (pendingRaw) {
          try {
            if (JSON.parse(pendingRaw).request_id === record.payload.request_id) localStorage.removeItem(key);
          } catch { /* ignore malformed transport record */ }
        }
        if (feedbackStore.snapshot()?.payload.request_id === record.payload.request_id)
          feedbackStore.save(null);
        releaseRemovedAttachments(record.payload.attachment_ids);
        if (!hasPayloadRef.current) {
          setDraft(record.draft || record.payload.instruction);
          if (record.quotes.length) record.quotes.forEach((quote) => quoteDraft.add(quote.text, quote.comment));
          if (record.attachments.length) setAttachments(record.attachments);
        } else if (record.payload.instruction) {
          setRejectedDraft(record.payload.instruction);
        }
        onError(e.message);
      } else if (feedbackStore.snapshot()?.payload.request_id === record.payload.request_id) {
        feedbackStore.save({ ...record, status: "unknown", error: String(e) });
      }
    } finally {
      submitting.current = false;
    }
    // A refresh failure cannot undo a durable acceptance.
    try { await refresh(); } catch (e) { onError(String(e)); }
  }

  async function send(resume = false, requestedMode?: "steer" | "interrupt") {
    const isRejectSteer = !resume && requestedMode === "interrupt" && readyToRejectAndSteer;
    const isInterrupt = !resume && !isRejectSteer && requestedMode === "interrupt" && readyToInterrupt;
    const isSteer = !resume && !isRejectSteer && !isInterrupt && readyToSteer && !readyToSend;
    if (resume) {
      if (!readyToSend) return;
    } else if (requestedMode === "interrupt") {
      if (!isRejectSteer && !isInterrupt) return;
    } else if (!readyForAction) {
      return;
    }
    if (submitting.current || feedbackStore.snapshot() || (!hasPayload && !resume)) return;
    const target = isSteer || isInterrupt || isRejectSteer ? snapshot.steering : null;
    const record: SubmissionFeedback = {
      payload: {
        instruction: quoteInstruction(quotes, draft),
        resume,
        attachment_ids: attachments.map((a) => a.attachment_id as string),
        request_id: crypto.randomUUID(),
        ...(isRejectSteer && target?.task_id && target?.turn_id && rejectApprovalId
          ? {
              mode: "interrupt" as const,
              expected_task_id: target.task_id,
              expected_turn_id: target.turn_id,
              expected_approval_id: rejectApprovalId,
            }
          : (isSteer || isInterrupt) && target?.task_id && target?.turn_id
            ? {
                mode: isInterrupt ? ("interrupt" as const) : ("steer" as const),
                expected_task_id: target.task_id,
                expected_turn_id: target.turn_id,
              }
            : {}),
      },
      draft,
      quotes: [...quotes],
      attachments: [...attachments],
      status: "sending",
    };
    try {
      // Save both representations before clearing any part of the editable draft.
      feedbackStore.save(record);
      const key = STORAGE_KEYS.removedAttachments(sid);
      writeStorageJson(localStorage, key, [
        ...readStorageJson<string[]>(localStorage, key, []),
        ...record.payload.attachment_ids,
      ]);
    } catch (e) { onError(String(e)); return; }
    setSubmissionNotice("");
    setDraft("");
    localStorage.setItem("cira.draft." + sid, "");
    setAttachments([]);
    quoteDraft.clear();
    void deliver(record);
  }

  async function withdrawQueuedSteer(item: Json) {
    if (!item?.request_id || withdrawingId || promotingId) return;
    setWithdrawingId(item.request_id);
    try {
      await api(`/sessions/${sid}/submissions/${item.request_id}`, "DELETE");
      releaseRemovedAttachments(item.attachment_ids ?? []);
      await reloadPendingAttachments();
      await refresh();
    } catch (e) {
      onError(String(e));
      try { await refresh(); } catch { /* ignore */ }
    } finally {
      setWithdrawingId(null);
    }
  }

  async function promoteQueuedSteer(item: Json) {
    if (!item?.request_id || promotingId || withdrawingId) return;
    setPromotingId(item.request_id);
    try {
      await api(`/sessions/${sid}/submissions/${item.request_id}/promote`, "POST", {});
      await refresh();
    } catch (e) {
      onError(String(e));
      try { await refresh(); } catch { /* ignore */ }
    } finally {
      setPromotingId(null);
    }
  }

  async function applyPermissionMode(mode: string) {
    if (busy) return;
    setBusy(true);
    try {
      const session = await api<Session>("/sessions/" + sid + "/permissions", "POST", {
        permission_mode: mode,
        confirmed: agreedRisk,
      });
      setPermissionReceipt(session);
      closeMenu(true);
      void refresh().catch((e) => onError(String(e)));
    } catch (e) {
      onError(String(e));
    } finally {
      setBusy(false);
    }
  }

  const handlePopoverKeyDown = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      closeMenu(true);
      return;
    }
    if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) return;
    const items = Array.from(
      event.currentTarget.querySelectorAll<HTMLButtonElement>(
        'button[data-menu-item="true"]:not(:disabled)',
      ),
    );
    if (!items.length) return;
    event.preventDefault();
    const currentIndex = items.findIndex((el) => el === document.activeElement);
    let nextIndex = 0;
    if (event.key === "Home") {
      nextIndex = 0;
    } else if (event.key === "End") {
      nextIndex = items.length - 1;
    } else if (event.key === "ArrowDown") {
      nextIndex = currentIndex < 0 ? 0 : (currentIndex + 1) % items.length;
    } else {
      nextIndex =
        currentIndex < 0
          ? items.length - 1
          : (currentIndex - 1 + items.length) % items.length;
    }
    items[nextIndex]?.focus();
  };

  const handleContextEnter = () => {
    if (hoverCloseTimer.current) {
      clearTimeout(hoverCloseTimer.current);
      hoverCloseTimer.current = null;
    }
    if (hoverContext || menu === "context") return;
    if (hoverOpenTimer.current) clearTimeout(hoverOpenTimer.current);
    hoverOpenTimer.current = setTimeout(() => {
      hoverOpenTimer.current = null;
      setHoverContext(true);
    }, CONTEXT_HOVER_OPEN_MS);
  };

  const handleContextLeave = () => {
    if (hoverOpenTimer.current) {
      clearTimeout(hoverOpenTimer.current);
      hoverOpenTimer.current = null;
    }
    if (hoverCloseTimer.current) clearTimeout(hoverCloseTimer.current);
    hoverCloseTimer.current = setTimeout(() => {
      hoverCloseTimer.current = null;
      setHoverContext(false);
    }, CONTEXT_HOVER_CLOSE_MS);
  };

  const focusPendingItem = () => {
    if (onFocusPending) {
      onFocusPending();
      return;
    }
    const reduced =
      window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches ?? false;
    const behavior: ScrollBehavior = reduced ? "instant" : "smooth";
    const approvalCard = document.querySelector<HTMLElement>(
      ".approval-card:not(.approval-card-resolved)",
    );
    const pendingDraft = document.querySelector<HTMLElement>(
      '.compact-experiment[data-pending-draft="true"]',
    );
    const target = (approval ? approvalCard : null) ?? approvalCard ?? pendingDraft;
    if (target) {
      target.scrollIntoView({ block: "center", behavior });
      const focusable = target.querySelector<HTMLElement>(
        "button:not(:disabled), h2[tabindex]",
      );
      focusable?.focus({ preventScroll: true });
    }
  };

  const currentPolicy =
    POLICY_META[permissionMode] ?? POLICY_META.ask_me;
  const CurrentPolicyIcon = currentPolicy.Icon;
  const reasoningChoices = snapshot.capabilities.reasoning_modes?.length
    ? snapshot.capabilities.reasoning_modes
    : ["default"];

  const hasPendingHitl = approval || pendingDraftCount > 0;
  const pendingSummary =
    approval && pendingDraftCount > 0
      ? `当前有待审批操作与 ${pendingDraftCount} 份待确认实验方案`
      : approval
        ? "当前有操作等待你的执行审批，处理后即可继续发送"
        : `当前有 ${pendingDraftCount} 份待确认实验方案，核对参数后可启动运行`;

  return (
    <div className="composer-wrap" ref={wrap}>
      <QuoteSelection sessionId={sid} disabled={busy} onAdd={(text, comment) => {
        quoteDraft.add(text, comment);
        requestAnimationFrame(() => area.current?.focus({ preventScroll: true }));
      }} />
      <QuoteShelf quotes={quotes} onRemove={quoteDraft.remove} disabled={busy} />
      {feedback?.status === "accepted" && <div className="submission-sync" role="status">
        消息已发送，正在同步会话。
        <button type="button" onClick={() => void refresh().catch(e => onError(String(e)))}>刷新会话</button>
      </div>}
      {feedback?.status === "unknown" && <RecoveryCard
        key={feedback.payload.request_id}
        feedback={feedback} busy={submitting.current} hasDraft={hasPayload}
        onRetry={() => void deliver(feedback)}
        onEdit={(text) => {
          if (hasPayload) return;
          const original = text === feedback.payload.instruction && feedback.quotes.length > 0;
          setDraft(original ? feedback.draft : text);
          if (original) feedback.quotes.forEach(quote => quoteDraft.add(quote.text, quote.comment));
          setAttachments(feedback.attachments);
          releaseRemovedAttachments(feedback.payload.attachment_ids);
          setSubmissionNotice("已放入消息副本；原请求核对完成前不会发送新消息。");
          requestAnimationFrame(() => area.current?.focus());
        }}
      />}
      {submissionNotice && <div role="status">{submissionNotice}</div>}
      <SteerQueueBar
        pendingSteer={pendingSteer}
        turning={turning}
        pendingStatus={pendingStatus}
        canPromoteSteer={canPromoteSteer}
        canWithdrawSteer={canWithdrawSteer}
        promotingId={promotingId}
        withdrawingId={withdrawingId}
        onPromote={(steer) => void promoteQueuedSteer(steer)}
        onWithdraw={(steer) => void withdrawQueuedSteer(steer)}
        rejectedDraft={rejectedDraft}
        hasPayload={hasPayload}
        onRestoreRejected={() => {
          if (!rejectedDraft) return;
          setDraft(rejectedDraft);
          setRejectedDraft(null);
        }}
        onDismissRejected={() => setRejectedDraft(null)}
        expiredSteer={expiredSteer ?? null}
        onRestoreExpired={(steer) => {
          if (hasPayload) return;
          releaseRemovedAttachments(steer.attachment_ids ?? []);
          if (steer.instruction) setDraft(steer.instruction);
          setDismissedExpiredIds((old) => [...old, steer.request_id]);
          void reloadPendingAttachments();
          requestAnimationFrame(() => area.current?.focus());
        }}
        onDismissExpired={(requestId) =>
          setDismissedExpiredIds((old) => [...old, requestId])
        }
      />
      {hasPendingHitl && (
        <div
          className={`composer-pending-bar ${approval ? "is-approval" : "is-draft"}`}
          role="region"
          aria-label="待确认项提醒"
        >
          <div className="composer-pending-copy">
            {approval ? (
              <ShieldAlert size={14} aria-hidden="true" />
            ) : (
              <SlidersHorizontal size={14} aria-hidden="true" />
            )}
            <span>{pendingSummary}</span>
          </div>
          <button
            type="button"
            className="composer-pending-locate"
            onClick={focusPendingItem}
          >
            <LocateFixed size={13} aria-hidden="true" />
            定位待确认项
          </button>
        </div>
      )}
      <div
        className={
          "composer " +
          (live ? "composer-streaming " : "") +
          (dragging ? "composer-dragging" : "")
        }
        onKeyDown={(e) => {
          if (e.key === "Escape" && (menu || hoverContext || confirmFullAccess)) {
            e.preventDefault();
            e.stopPropagation();
            closeMenu(menu !== null || confirmFullAccess);
          }
        }}
      >
        {dragging && (
          <div className="attachment-drop-hint" role="status">
            <Paperclip size={17} aria-hidden="true" />
            {uploading ? "文件正在上传" : `释放文件，上传至 ${host}`}
          </div>
        )}
        {attachments.length > 0 && (
          <div className="attachment-list">
            {attachments.map((a) => (
              <span key={a.attachment_id} className="attachment-pill">
                {a.kind === "image"
                  ? <ImagePreview src={previewAttachmentUrl(sid, a.attachment_id)} title={a.name} />
                  : <Paperclip size={11} aria-hidden="true" />}
                <a
                  href={originalAttachmentUrl(sid, a.attachment_id)}
                  download
                  title="下载保留的原文件"
                >
                  {a.name}
                </a>
                <small>
                  {a.kind === "array"
                    ? "科学数据"
                    : a.kind === "image"
                      ? "图片"
                      : a.extraction_status === "pending"
                        ? "按需读取"
                        : a.extraction_status === "unsupported"
                          ? "原文件"
                          : "文本"}
                </small>
                <button
                  type="button"
                  aria-label="移除附件"
                  onClick={() => {
                    const key = "cira.attachments.removed." + sid;
                    localStorage.setItem(
                      key,
                      JSON.stringify([
                        ...JSON.parse(localStorage.getItem(key) ?? "[]"),
                        a.attachment_id,
                      ]),
                    );
                    setAttachments((old) => old.filter((x) => x !== a));
                  }}
                >
                  <X size={11} aria-hidden="true" />
                </button>
              </span>
            ))}
          </div>
        )}

        {uploading && (
          <div className="attachment-upload" role="status">
            <span>{uploadProgress.name}</span>
            <small>
              {uploadProgress.percent < 100
                ? `${uploadProgress.percent}% · ${host}`
                : `正在保存 · ${host}`}
            </small>
            <button
              type="button"
              className="icon-button"
              aria-label="取消上传"
              onClick={() => upload.current?.abort()}
            >
              <X size={13} aria-hidden="true" />
            </button>
            <progress
              max={100}
              value={uploadProgress.percent}
              aria-label="附件上传进度"
            />
          </div>
        )}
        {!uploading && attachments.length > 0 && (
          <div className="attachment-location">已保存 · {host}</div>
        )}
        {imageError && <div className="form-error" role="alert">{imageError}</div>}

        <textarea
          ref={area}
          aria-label="消息"
          name="message"
          autoComplete="off"
          aria-describedby={approval ? "composer-availability" : undefined}
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onPaste={(event) => {
            const images = clipboardImages(event.clipboardData);
            if (!images.length) return;
            if (!event.clipboardData.getData("text/plain")) event.preventDefault();
            if (!attachmentsLoading) void addFiles(images);
          }}
          onCompositionStart={() => {
            composing.current = true;
          }}
          onCompositionEnd={() => {
            composing.current = false;
          }}
          placeholder="输入研究问题…"
          rows={2}
          onKeyDown={(e) => {
            if (
              e.key === "Enter" &&
              !e.shiftKey &&
              !e.nativeEvent.isComposing &&
              !composing.current
            ) {
              e.preventDefault();
              if (readyToRejectAndSteer && hasPayload) {
                if (e.ctrlKey || e.metaKey) {
                  void send(false, "interrupt");
                } else {
                  setSubmissionNotice("当前有待审批操作，请点击「拒绝并转向」或按 Ctrl/⌘+Enter 按新要求继续。");
                }
                return;
              }
              void send();
            }
          }}
        />

        <div className="composer-controls">
          <button
            type="button"
            className="icon-button subtle-btn"
            aria-label="添加聊天附件"
            title="添加附件、拖入文件或粘贴截图"
            disabled={uploading || busy || attachmentsLoading}
            onClick={() => file.current?.click()}
          >
            <Paperclip size={15} aria-hidden="true" />
          </button>
          <input
            ref={file}
            type="file"
            hidden
            multiple
            onChange={async (e) => {
              const inputEl = e.currentTarget;
              const selected = Array.from(inputEl.files ?? []);
              inputEl.value = "";
              await addFiles(selected);
            }}
          />

          {/* 0. 主动快捷「新建实验」4 模态入口 */}
          {onCreateExperiment && (
            <div
              className="control-anchor experiment-control"
              ref={menu === "experiment" ? menuRoot : undefined}
            >
              <button
                ref={experimentTriggerRef}
                type="button"
                className="composer-pill-btn composer-new-exp-btn"
                aria-haspopup="menu"
                aria-expanded={menu === "experiment"}
                disabled={busy || creatingExperiment}
                title="新建成像重建实验配置"
                onClick={() => {
                  setMenu(menu === "experiment" ? null : "experiment");
                  setConfirmFullAccess(false);
                }}
                onKeyDown={(e) => {
                  if (e.key === "ArrowDown" && menu !== "experiment") {
                    e.preventDefault();
                    focusPopoverOnOpen.current = true;
                    setMenu("experiment");
                    setConfirmFullAccess(false);
                  }
                }}
              >
                <FlaskConical
                  size={13}
                  className="accent-icon"
                  aria-hidden="true"
                />
                <span>{creatingExperiment ? "创建中…" : "新建实验"}</span>
                <ChevronDown
                  size={11}
                  className="muted-chevron"
                  aria-hidden="true"
                />
              </button>

              {menu === "experiment" && (
                <div
                  ref={experimentPopoverRef}
                  className="control-popover experiment-popover animate-popover"
                  role="menu"
                  aria-label="新建实验模态"
                  onKeyDown={handlePopoverKeyDown}
                >
                  <div className="popover-section-label">选择成像模态</div>
                  {EXPERIMENT_MODALITIES.map(({ id, label, desc, Icon }) => (
                    <button
                      key={id}
                      type="button"
                      role="menuitem"
                      data-menu-item="true"
                      className="model-option policy-option experiment-modality-option motion-instant"
                      disabled={creatingExperiment}
                      onClick={() => {
                        closeMenu(false);
                        void onCreateExperiment(id);
                      }}
                    >
                      <span className="policy-option-icon" aria-hidden="true">
                        <Icon size={15} />
                      </span>
                      <div>
                        <strong>{label}</strong>
                        <small>{desc}</small>
                      </div>
                    </button>
                  ))}
                </div>
              )}
            </div>
          )}

          {/* 1. 模型与思考强度胶囊 */}
          <div
            className="control-anchor model-control"
            ref={menu === "model" ? menuRoot : undefined}
          >
            <button
              ref={modelTriggerRef}
              type="button"
              className={
                "composer-pill-btn" + (!apiConfigured ? " is-unconfigured" : "")
              }
              aria-haspopup="menu"
              aria-expanded={menu === "model"}
              onClick={() => {
                if (!apiConfigured && profiles.length === 0) {
                  openDetail({
                    title: "API 连接",
                    kind: "connections",
                    data: {},
                  });
                  return;
                }
                setMenu(menu === "model" ? null : "model");
                setConfirmFullAccess(false);
              }}
              onKeyDown={(e) => {
                if (e.key === "ArrowDown" && menu !== "model") {
                  e.preventDefault();
                  if (!apiConfigured && profiles.length === 0) {
                    openDetail({
                      title: "API 连接",
                      kind: "connections",
                      data: {},
                    });
                    return;
                  }
                  focusPopoverOnOpen.current = true;
                  setMenu("model");
                  setConfirmFullAccess(false);
                }
              }}
              title={
                apiConfigured
                  ? "切换模型与思考强度"
                  : "点击前往配置模型 API 连接"
              }
            >
              <Sparkles size={13} className="accent-icon" aria-hidden="true" />
              <span className="model-name">{model}</span>
              {apiConfigured && (
                <>
                  <span className="pill-divider" aria-hidden="true">
                    ·
                  </span>
                  <span className="effort-badge">{cleanEffort}</span>
                  <span className="effort-bars" aria-hidden="true">
                    {[1, 2, 3].map((b) => (
                      <i
                        key={b}
                        className={"bar bar-" + b + (b <= bars ? " active" : "")}
                      />
                    ))}
                  </span>
                </>
              )}
              <ChevronDown size={11} className="muted-chevron" aria-hidden="true" />
            </button>

            {menu === "model" && (
              <div
                ref={modelPopoverRef}
                className="control-popover model-popover animate-popover"
                role="menu"
                aria-label="选择模型与思考强度"
                onKeyDown={handlePopoverKeyDown}
              >
                <div className="popover-section-label">选择模型</div>
                <div className="model-list">
                  {profiles.length > 0 ? (
                    profiles.map((p) => {
                      const isSelected =
                        snapshot.capabilities.endpoint === p.endpoint &&
                        snapshot.capabilities.model_alias === p.model_alias;
                      return (
                        <button
                          type="button"
                          role="menuitemradio"
                          aria-checked={isSelected}
                          data-menu-item="true"
                          className={
                            "model-option motion-instant " +
                            (isSelected ? "selected" : "")
                          }
                          key={p.connection_id}
                          onClick={() =>
                            void update({
                              connection_id: p.connection_id,
                              model: null,
                            })
                          }
                        >
                          <div>
                            <strong>{p.model_alias}</strong>
                            <small>{p.name}</small>
                          </div>
                          {isSelected && <Check size={14} aria-hidden="true" />}
                        </button>
                      );
                    })
                  ) : (
                    <p className="popover-empty-hint">
                      尚未保存模型连接，请先完成 API 配置。
                    </p>
                  )}
                </div>

                <div className="popover-section-label">思考强度</div>
                <div className="effort-choices" role="group" aria-label="思考强度">
                  {reasoningChoices.map((value: string) => (
                    <button
                      type="button"
                      data-menu-item="true"
                      aria-pressed={rawEffort === value}
                      className={
                        "motion-instant" + (rawEffort === value ? " selected" : "")
                      }
                      key={value}
                      onClick={() => void update({ requested_effort: value })}
                    >
                      {formatEffortLabel(value)}
                    </button>
                  ))}
                </div>

                <button
                  type="button"
                  data-menu-item="true"
                  className={
                    "menu-link motion-instant" +
                    (!apiConfigured ? " is-highlighted" : "")
                  }
                  onClick={() => {
                    closeMenu(false);
                    openDetail({
                      title: "API 连接",
                      kind: "connections",
                      data: {},
                    });
                  }}
                >
                  <PlugZap size={13} aria-hidden="true" />
                  {apiConfigured ? "管理模型连接" : "前往配置模型连接"}
                </button>
              </div>
            )}
          </div>

          {/* 2. Policy 执行权限策略选择器（Lucide 图标体系 + Full Access 风险确认流） */}
          <div
            className="control-anchor permission-control"
            ref={menu === "permission" ? menuRoot : undefined}
          >
            <button
              ref={permissionTriggerRef}
              type="button"
              className={
                "composer-pill-btn permission-select " +
                (permissionMode === "full_access"
                  ? "is-full-access"
                  : "")
              }
              aria-haspopup="menu"
              aria-expanded={menu === "permission"}
              onClick={() => {
                setMenu(menu === "permission" ? null : "permission");
                setConfirmFullAccess(false);
              }}
              onKeyDown={(e) => {
                if (e.key === "ArrowDown" && menu !== "permission") {
                  e.preventDefault();
                  focusPopoverOnOpen.current = true;
                  setMenu("permission");
                  setConfirmFullAccess(false);
                }
              }}
              aria-label={"权限模式：" + permissionMode}
            >
              <CurrentPolicyIcon
                size={13}
                className="policy-icon"
                aria-hidden="true"
              />
              <span>{currentPolicy.name}</span>
              <ChevronDown size={11} className="muted-chevron" aria-hidden="true" />
            </button>

            {menu === "permission" && (
              <div
                ref={permissionPopoverRef}
                className="control-popover permission-popover animate-popover"
                role="menu"
                aria-label="执行权限策略"
                onKeyDown={handlePopoverKeyDown}
              >
                <div className="popover-section-label">执行权限策略</div>
                {Object.entries(POLICY_META).map(([id, meta]) => {
                  const isCurrent = permissionMode === id;
                  const OptionIcon = meta.Icon;
                  return (
                    <button
                      type="button"
                      role="menuitemradio"
                      aria-checked={isCurrent}
                      data-menu-item="true"
                      className={
                        "model-option policy-option motion-instant " +
                        (isCurrent ? "selected " : "") +
                        (meta.risk ? "risk-option" : "")
                      }
                      key={id}
                      disabled={busy}
                      onClick={() => {
                        if (isCurrent) {
                          closeMenu(true);
                        } else if (id === "full_access") {
                          setConfirmFullAccess(true);
                          setAgreedRisk(false);
                        } else {
                          void applyPermissionMode(id);
                        }
                      }}
                    >
                      <span className="policy-option-icon" aria-hidden="true">
                        <OptionIcon size={15} />
                      </span>
                      <div>
                        <strong>
                          {meta.name}
                          {meta.risk && (
                            <span className="inline-risk-badge">高风险</span>
                          )}
                        </strong>
                        <small>{meta.desc}</small>
                      </div>
                      {isCurrent && <Check size={14} aria-hidden="true" />}
                    </button>
                  );
                })}

                {confirmFullAccess && (
                  <div
                    className="full-access-warning"
                    role="alertdialog"
                    aria-label="确认 Full access"
                  >
                    <div className="warning-head">
                      <AlertTriangle size={14} aria-hidden="true" />
                      <strong>开启 Full access 自动执行？</strong>
                    </div>
                    <p>
                      Agent 将在此项目环境中自动修改文件和执行命令。命令使用系统用户权限，科学范围与预算继续生效。
                    </p>
                    {snapshot.project?.root_uri && (
                      <code className="path-text">
                        {snapshot.project.root_uri}
                      </code>
                    )}
                    <label className="warning-check">
                      <input
                        type="checkbox"
                        checked={agreedRisk}
                        onChange={(e) => setAgreedRisk(e.target.checked)}
                      />
                      <span>我了解风险并同意授权自动执行</span>
                    </label>
                    <div className="warning-actions">
                      <button
                        type="button"
                        onClick={() => setConfirmFullAccess(false)}
                      >
                        取消
                      </button>
                      <button
                        type="button"
                        className="warning-confirm-btn"
                        disabled={!agreedRisk || busy}
                        onClick={() => void applyPermissionMode("full_access")}
                      >
                        <Zap size={12} aria-hidden="true" />
                        确认开启
                      </button>
                    </div>
                  </div>
                )}
              </div>
            )}
          </div>

          <div className="composer-spacer" />

          {/* 3. Context 比例圆环（160ms/180ms 悬浮防抖桥接 + 压缩预警指引） */}
          <div
            className="control-anchor context-control"
            ref={menu === "context" ? menuRoot : undefined}
            onMouseEnter={handleContextEnter}
            onMouseLeave={handleContextLeave}
          >
            <button
              ref={contextTriggerRef}
              type="button"
              className="context-ring"
              aria-label={`上下文工作窗口（已占用 ${roundedPercent}%）`}
              aria-expanded={menu === "context"}
              aria-haspopup="dialog"
              onClick={() => {
                clearContextHoverTimers();
                setHoverContext(false);
                setMenu(menu === "context" ? null : "context");
              }}
            >
              <span
                className="context-ring-meter"
                role="progressbar"
                aria-label="上下文占用比例"
                aria-valuenow={roundedPercent}
                aria-valuemin={0}
                aria-valuemax={100}
                aria-valuetext={`${roundedPercent}%（${tokens(input)} / ${tokens(max)}）`}
              >
                <svg viewBox="0 0 24 24" aria-hidden="true">
                  <circle cx="12" cy="12" r="8.5" className="ring-track" />
                  <circle
                    cx="12"
                    cy="12"
                    r="8.5"
                    className={
                      contextPressure === "high"
                        ? "ring-value pressure-high"
                        : contextPressure === "warn"
                          ? "ring-value pressure"
                          : "ring-value"
                    }
                    strokeDasharray={`${percent * 0.534} 53.4`}
                  />
                </svg>
              </span>
            </button>

            {(hoverContext || menu === "context") && (
              <div
                className="control-popover context-popover animate-popover"
                role="dialog"
                aria-label="上下文窗口详情"
              >
                <div className="popover-title">
                  <span>上下文占用</span>
                  <span
                    className={
                      contextPressure === "high"
                        ? "is-high"
                        : contextPressure === "warn"
                          ? "is-warn"
                          : undefined
                    }
                  >
                    {roundedPercent}% · {tokens(input)} / {tokens(max)}
                  </span>
                </div>
                <div className="context-bar" aria-hidden="true">
                  <span
                    className={
                      contextPressure === "high"
                        ? "pressure-high"
                        : contextPressure === "warn"
                          ? "pressure"
                          : undefined
                    }
                    style={{ width: Math.max(2, percent) + "%" }}
                  />
                </div>
                {contextPressure !== "normal" && (
                  <p
                    className={`context-pressure-note ${
                      contextPressure === "high" ? "is-high" : "is-warn"
                    }`}
                  >
                    <AlertTriangle size={12} aria-hidden="true" />
                    <span>
                      {contextPressure === "high"
                        ? "上下文占用较高，建议精简或等待自动压缩"
                        : "接近上下文上限，系统将在需要时自动压缩历史并保留原文引用"}
                    </span>
                  </p>
                )}
                <dl>
                  <div>
                    <dt>当前上下文</dt>
                    <dd>{input.toLocaleString()} tokens</dd>
                  </div>
                  <div>
                    <dt>输出预留</dt>
                    <dd>{tokens(snapshot.window.output_reserve)}</dd>
                  </div>
                  <div>
                    <dt>本会话累计</dt>
                    <dd>{tokens(snapshot.budget.spent_tokens)}</dd>
                  </div>
                </dl>
                {menu === "context" && (
                  <>
                    <label className="field-label">
                      窗口上限
                      <Select
                        aria-label="窗口上限"
                        value={String(setting.working_window_tokens)}
                        options={[65536, 131072, 262144].map((value) => ({
                          value: String(value),
                          label: tokens(value),
                        }))}
                        onValueChange={(value) =>
                          void update({ working_window_tokens: Number(value) })
                        }
                      />
                    </label>
                    <button
                      type="button"
                      className="menu-link"
                      onClick={() => {
                        closeMenu(false);
                        openDetail({
                          title: "上下文窗口",
                          kind: "settings",
                          data: { snapshot },
                        });
                      }}
                    >
                      <SlidersHorizontal size={13} aria-hidden="true" />
                      上下文设置
                    </button>
                  </>
                )}
              </div>
            )}
          </div>

          {stopping && (
            <span className="composer-stopping" role="status">
              正在停止…
            </span>
          )}
          {canResume && (
            <button
              type="button"
              className="composer-pill-btn resume-btn"
              disabled={!readyToSend}
              onClick={() => void send(true)}
            >
              <Play size={13} aria-hidden="true" /> 继续任务
            </button>
          )}
          {canStopReply && (
            <button
              type="button"
              className="send-button stop"
              aria-label={
                stopping
                  ? "正在停止，等待执行回执"
                  : approval
                    ? "取消待审批动作"
                    : "停止回复（不影响后台实验）"
              }
              title={
                stopping
                  ? "执行尚未结束，收到回执后可发送新消息"
                  : "停止回复（不影响后台实验）"
              }
              disabled={busy || stopping}
              onClick={async () => {
                setBusy(true);
                try {
                  await api("/sessions/" + sid + "/stop", "POST", {});
                  await refresh();
                } catch (e) {
                  onError(String(e));
                } finally {
                  setBusy(false);
                }
              }}
            >
              <Square size={13} fill="currentColor" aria-hidden="true" />
            </button>
          )}
          {canSteer && canInterrupt && !pendingSteer && (
            <button
              type="button"
              className="icon-button subtle-btn composer-steer-btn is-promote"
              disabled={!hasPayload || !readyToInterrupt}
              aria-label="立即转向"
              title="立即转向"
              onClick={() => void send(false, "interrupt")}
            >
              <SlimReturnIcon />
            </button>
          )}
          {canRejectAndSteer && rejectApprovalId && (
            <button
              type="button"
              className="composer-pill-btn interrupt-btn"
              disabled={!hasPayload || !readyToRejectAndSteer}
              title="拒绝当前待审批操作并按输入的新要求继续本任务"
              onClick={() => void send(false, "interrupt")}
            >
              <Zap size={12} aria-hidden="true" /> 拒绝并转向
            </button>
          )}
          <button
            type="button"
            className={"send-button" + (readyToSteer && !readyToSend ? " steer" : "")}
            aria-label={canSteer ? "排队纠偏" : "发送消息"}
            disabled={!hasPayload || !readyForAction}
            title={
              canSteer
                ? "排队纠偏（Enter）"
                : live && pendingSteer
                  ? "已有待处理纠偏，撤回或接手后可发送下一条"
                  : live
                    ? "当前回复结束后可发送"
                    : approval
                      ? canRejectAndSteer
                        ? "请处理审批，或点击「拒绝并转向」按新要求继续"
                        : "请先处理待审批动作"
                      : "发送消息"
            }
            onClick={() => void send()}
          >
            <ArrowUp size={17} aria-hidden="true" />
          </button>
        </div>
        {approval && (
          <span id="composer-availability" className="sr-only">
            {canRejectAndSteer ? "可输入新要求后拒绝并转向。" : "请先处理待审批操作。"}
          </span>
        )}
      </div>
    </div>
  );
}
