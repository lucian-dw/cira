import { displayName } from "../lib/brand";
import CiraLogo from "../components/CiraLogo";
import { cleanRemoteHost } from "../lib/useWorkspaceLocation";
import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ArrowDown,
  BookOpen,
  MessageSquare,
  ScanLine,
  SlidersHorizontal,
} from "lucide-react";
import {
  api,
  type Approval,
  type Json,
  type Snapshot,
} from "../lib/api";
import SubmissionEcho from "./submissionFeedback/SubmissionEcho";
import { useSubmissionFeedback } from "./submissionFeedback/state";
import { submitDurably, sameTurnPayload } from "../lib/turnSubmission";
import { selectedAttachments, originalAttachmentUrl, previewAttachmentUrl } from "../lib/attachments";
import ImagePreview from "../components/ImagePreview";
import Markdown, { CopyButton } from "../lib/Markdown";
import TaskChanges from "./conversation/TaskChanges";
import WorkflowPanel from "./WorkflowPanel";
import RunCard from "./workflows/RunCard";
import type { WorkflowController } from "../lib/useScientificWorkflows";
import { proposalAnchors } from "../lib/workflowState";
import { resultReferences } from "../lib/resultPresentation";
import { buildWebSourceCatalog, extractInlineWebCitations, type WebCitationItem, type WebSourceMeta } from "../lib/webCitations";
import { composerState } from "../lib/composerState";
import { useWorkspaceLocation } from "../lib/useWorkspaceLocation";
import { useSmartAutoScroll } from "../lib/useSmartAutoScroll";
import { useReducedMotion } from "../lib/useReducedMotion";
import { correlateTurnThoughts, PENDING_APPROVAL_STATUSES, stripThinkBlocks } from "./conversation/thinkingUtils";
import TraceGroup, {
  numericReceipt,
  revealStep,
} from "./conversation/TraceTimeline";
import { WebCitationDock } from "./conversation/WebCitationWidgets";
import ErrorRecoveryCard from "./conversation/ErrorRecoveryCard";
import ToolAccessNotice from "./conversation/ToolAccessNotice";
import ApprovalCard, { ApprovalReceipt } from "./conversation/ApprovalCard";

export { numericReceipt, revealStep };

export type Detail = {
  title: string;
  kind:
    | "text"
    | "changes"
    | "report"
    | "project-report"
    | "professional"
    | "research-archive"
    | "connections"
    | "settings"
    | "rename"
    | "costs"
    | "study-approval"
    | "project-settings";
  data: any;
};

const RESUMABLE_FINISH_REASONS = new Set([
  "step_limit",
  "deadline",
  "interrupted",
  "cancelled",
  "model_error",
  "tool_error",
  "runtime_error",
  "context_limit",
]);

export function isConnectionOrAuthError(err: unknown): boolean {
  if (!err) return false;
  if (typeof err === "string") {
    return /api[_ -]?key|unauthoriz|forbidden|auth|credential|not configured|密钥|未配置|api 连接|连接模型/i.test(
      err,
    );
  }
  if (typeof err !== "object") return false;
  const record = err as Record<string, unknown>;
  if (record.type === "RUNTIME_ERROR" || record.type === "TOOL_ERROR") {
    return false;
  }
  if (record.type === "AUTH_ERROR" || record.type === "REQUEST_ERROR") {
    return true;
  }
  const status = Number(record.status);
  if ([401, 403, 404].includes(status)) return true;
  const haystack = [
    record.code,
    record.message,
    record.detail,
    record.suggestion,
  ]
    .filter((value): value is string => typeof value === "string")
    .join(" ");
  return /api[_ -]?key|unauthoriz|forbidden|auth|credential|not configured|model.*not.*found|endpoint|密钥|未配置|api 连接|连接模型/i.test(
    haystack,
  );
}

const QUICK_GOAL_PROMPTS = [
  {
    id: "ct-sparse-tv",
    Icon: ScanLine,
    title: "复现 CT 重建对照",
    prompt: "我要复现 CT 的 TV-FISTA 与 FBP 算法，在稀疏角下对比条纹抑制",
  },
  {
    id: "paper-reproduce",
    Icon: BookOpen,
    title: "检索论文并复现算法",
    prompt:
      "请帮我检索近期计算成像反问题代表论文，梳理核心算法与公式，并在当前项目中搭建可复现的基线实现",
  },
] as const;

export default function Conversation({
  snapshot,
  workflow,
  openDetail,
  refresh,
  onError,
  loadOlder,
  onSetup,
  onResult,
  onOpenRail,
  draftFocusRequest,
}: {
  snapshot: Snapshot;
  workflow: WorkflowController;
  openDetail: (d: Detail) => void;
  refresh: () => Promise<void>;
  onError: (s: string) => void;
  loadOlder: () => Promise<void>;
  onSetup: () => void;
  onResult: (studyId: string) => void;
  onOpenRail?: (draftId: string) => void;
  draftFocusRequest?: { id: string; key: number } | null;
  connected: boolean;
}) {
  const quickSubmitting = useRef(false);
  const [quickBusy, setQuickBusy] = useState(false);
  const [quickNotice, setQuickNotice] = useState("");
  const { feedback } = useSubmissionFeedback(snapshot.metadata.id, snapshot.submissions);
  const scroll = useRef<HTMLDivElement>(null);
  const flowRef = useRef<HTMLDivElement>(null);
  const [editingDraft, setEditingDraft] = useState<string | null>(null);
  const [focusedDraftId, setFocusedDraftId] = useState<string | null>(null);
  const [hoveredCitation, setHoveredCitation] = useState<{ turnId: string; index: number } | null>(null);

  const reducedMotion = useReducedMotion();
  const reducedMotionRef = useRef(reducedMotion);
  reducedMotionRef.current = reducedMotion;

  const workspace = useWorkspaceLocation();
  const executorHost =
    cleanRemoteHost(snapshot.project?.executor_id) ??
    (workspace && workspace.mode !== "local"
      ? cleanRemoteHost(workspace.host)
      : undefined);

  const { showLatest, scrollToLatest, preserveScrollDuring, unpin } =
    useSmartAutoScroll({
      sessionKey: snapshot.metadata.id,
      containerRef: scroll,
      contentRef: flowRef,
      showLatestThreshold: 140,
    });

  useEffect(() => {
    const onRevealStep = () => {
      unpin();
    };
    window.addEventListener("cira:reveal-step", onRevealStep);
    return () => window.removeEventListener("cira:reveal-step", onRevealStep);
  }, [unpin]);

  const anchors = proposalAnchors(snapshot.intents);
  const hasWorkflow = !!(workflow.drafts.length || workflow.flows.length);
  const references = resultReferences(workflow.flows);
  const persona = snapshot.metadata.settings.persona_id ?? "researcher";
  const { canSubmit } = composerState(snapshot);

  const turns = useMemo(
    () => [...snapshot.turns].sort((a, b) => a.started - b.started),
    [snapshot.turns],
  );

  // Accumulate chronological web receipts across turns so steered, preempted, and follow-up
  // turns retain source titles and saved-snapshot previews for earlier web_fetch / artifact reads.
  const webCatalogByTurn = useMemo(() => {
    const byTurn = new Map<string, typeof snapshot.intents>();
    for (const intent of snapshot.intents) {
      if (
        intent.tool !== "web_search" &&
        intent.tool !== "web_fetch" &&
        intent.tool !== "read_context_artifact"
      ) {
        continue;
      }
      const list = byTurn.get(intent.turn_id);
      if (list) list.push(intent);
      else byTurn.set(intent.turn_id, [intent]);
    }
    const catalogs = new Map<string, Map<string, WebSourceMeta>>();
    const accumulated: typeof snapshot.intents = [];
    for (const turn of turns) {
      const turnWeb = byTurn.get(turn.turn_id);
      if (turnWeb?.length) {
        turnWeb.sort(
          (a, b) => a.created - b.created || (a.call_index ?? 0) - (b.call_index ?? 0),
        );
        accumulated.push(...turnWeb);
      }
      if (accumulated.length > 0) {
        catalogs.set(turn.turn_id, buildWebSourceCatalog(accumulated));
      }
    }
    return catalogs;
  }, [turns, snapshot.intents]);

  // Track seen turn IDs per session so switching sessions or loading older history
  // never replays fresh-turn enter animations.
  const loadingOlderRef = useRef(false);
  const seenTurnsRef = useRef<{
    sessionId: string;
    ids: Set<string>;
    freshIds: Set<string>;
    maxStarted: number;
  }>({
    sessionId: snapshot.metadata.id,
    ids: new Set(snapshot.turns.map((t) => t.turn_id)),
    freshIds: new Set(),
    maxStarted: snapshot.turns.reduce(
      (max, t) => (t.started > max ? t.started : max),
      -Infinity,
    ),
  });

  if (seenTurnsRef.current.sessionId !== snapshot.metadata.id) {
    seenTurnsRef.current = {
      sessionId: snapshot.metadata.id,
      ids: new Set(snapshot.turns.map((t) => t.turn_id)),
      freshIds: new Set(),
      maxStarted: snapshot.turns.reduce(
        (max, t) => (t.started > max ? t.started : max),
        -Infinity,
      ),
    };
  } else {
    let nextMax = seenTurnsRef.current.maxStarted;
    for (const turn of turns) {
      if (!seenTurnsRef.current.ids.has(turn.turn_id)) {
        seenTurnsRef.current.ids.add(turn.turn_id);
        if (!loadingOlderRef.current && turn.started >= nextMax) {
          seenTurnsRef.current.freshIds.add(turn.turn_id);
        }
      }
      if (turn.started > nextMax) nextMax = turn.started;
    }
    seenTurnsRef.current.maxStarted = nextMax;
  }

  const onDraft = (draft: Json) => setEditingDraft(draft.id);

  const openProjectReport = useCallback((path: string) => {
    openDetail({ title: "实验报告", kind: "project-report", data: { session_id: snapshot.metadata.id, path } });
  }, [openDetail, snapshot.metadata.id]);

  const openEvidence = (url: string) => {
    const runId = url.replace(/^evidence:(?:\/\/)?run\//, "");
    const flow = workflow.flows.find((value) => value.run_ids?.includes(runId));
    const index = flow?.run_ids.indexOf(runId) ?? -1;
    if (flow?.study_ids?.[index]) {
      onResult(flow.study_ids[index]);
      return;
    }
    openDetail({
      title: "实验详情",
      kind: "text",
      data: {
        text: url,
        evidence_url: url,
        session_id: snapshot.metadata.id,
      },
    });
  };

  useEffect(() => {
    if (!draftFocusRequest) return;
    unpin();
    setEditingDraft(draftFocusRequest.id);
    setFocusedDraftId(draftFocusRequest.id);
    const scrollTarget = () => {
      document
        .getElementById(`workflow-${draftFocusRequest.id}`)
        ?.scrollIntoView({
          block: "center",
          behavior: reducedMotionRef.current ? "instant" : "smooth",
        });
    };
    scrollTarget();
    const frame = requestAnimationFrame(scrollTarget);
    const timer = setTimeout(() => {
      setFocusedDraftId((current) =>
        current === draftFocusRequest.id ? null : current,
      );
    }, 1800);
    return () => {
      cancelAnimationFrame(frame);
      clearTimeout(timer);
    };
  }, [draftFocusRequest, unpin]);

  const openConnections = useCallback(() => {
    openDetail({ title: "API 连接", kind: "connections", data: {} });
  }, [openDetail]);

  const renderApproval = useCallback(
    (approval: Approval) => (
      <ApprovalCard
        approval={approval}
        snapshot={snapshot}
        refresh={refresh}
        onError={onError}
        workspaceHost={executorHost}
      />
    ),
    [snapshot, refresh, onError, executorHost],
  );

  const renderResolvedApproval = useCallback(
    (approval: Approval) => (
      <ApprovalReceipt
        status={approval.status}
        scope={approval.scope}
        risk={approval.body.risk}
        compact
      />
    ),
    [],
  );

  const renderDraft = (draft: Json) => (
    <div
      key={draft.id}
      id={`workflow-${draft.id}`}
      className={`conversation-workflow${focusedDraftId === draft.id ? " is-focused" : ""}`}
    >
      <WorkflowPanel
        draft={draft}
        flows={workflow.flows.filter((flow) => flow.draft_id === draft.id)}
        controller={workflow}
        persona={persona}
        autoEdit={editingDraft === draft.id}
        focusSignal={
          draftFocusRequest?.id === draft.id ? draftFocusRequest?.key : undefined
        }
        dockMode="inline"
        onSetup={onSetup}
        onResult={onResult}
        onDraft={onDraft}
        onOpenRail={onOpenRail}
      />
    </div>
  );

  const sendQuickPrompt = async (promptText: string) => {
    if (quickSubmitting.current) return;
    quickSubmitting.current = true;
    setQuickBusy(true);
    setQuickNotice("");
    const payload = {
      instruction: promptText,
      resume: false,
      attachment_ids: [],
    };
    try {
      const result = await submitDurably(
        snapshot.metadata.id,
        payload,
        api,
        localStorage,
        () => crypto.randomUUID(),
      );
      if (result.recovered || !sameTurnPayload(result.payload, payload)) {
        setQuickNotice(
          "已找回上一条请求；当前快捷提示尚未发送。再次选择才会发送新请求。",
        );
      }
      if (result.receipt.error) onError(result.receipt.error);
      await refresh();
    } catch (e) {
      onError(String(e));
    } finally {
      quickSubmitting.current = false;
      setQuickBusy(false);
    }
  };

  const resumeTurn = async () => {
    if (quickSubmitting.current) return;
    quickSubmitting.current = true;
    setQuickBusy(true);
    setQuickNotice("");
    const payload = {
      instruction: "",
      resume: true,
      attachment_ids: [],
    };
    try {
      const result = await submitDurably(
        snapshot.metadata.id,
        payload,
        api,
        localStorage,
        () => crypto.randomUUID(),
      );
      if (result.recovered || !sameTurnPayload(result.payload, payload)) {
        setQuickNotice("已找回上一条请求；当前继续指令尚未重复发送。");
      }
      if (result.receipt.error) onError(result.receipt.error);
      await refresh();
    } catch (e) {
      onError(String(e));
    } finally {
      quickSubmitting.current = false;
      setQuickBusy(false);
    }
  };

  const pendingSubmissions = (snapshot.submissions ?? []).filter((submission) => {
    // start_turn inserts the user message and binds turn_id atomically in one transaction.
    if (submission.turn_id != null) return false;
    // Unclaimed steers cancelled on stop or superseded by manual approval are surfaced in Composer.
    if (
      (submission.mode === "steer" || submission.mode === "interrupt") &&
      (submission.status === "cancelled" || submission.error === "approval_required")
    ) {
      return false;
    }
    return ["accepted", "running", "failed", "interrupted", "cancelled"].includes(
      submission.status,
    );
  });

  const visibleTurns = new Set(turns.map((turn) => turn.turn_id));
  const visibleIntents = new Set(snapshot.intents
    .filter((step) => visibleTurns.has(step.turn_id))
    .map((step) => step.intent_id));
  const standaloneApprovals = snapshot.approvals.filter(
    (approval) => PENDING_APPROVAL_STATUSES.has(approval.status) && !visibleIntents.has(approval.intent_id),
  );

  return (
    <div className="conversation-viewport">
    <div ref={scroll} className="conversation-scroll" data-quote-session={snapshot.metadata.id}>
      <div ref={flowRef} className="document-flow research-workspace">
        {quickNotice && <div role="status">{quickNotice}</div>}

        {snapshot.messages.length >= 60 && (
          <button
            type="button"
            className="load-earlier"
            onClick={async () => {
              loadingOlderRef.current = true;
              try {
                await preserveScrollDuring(loadOlder);
              } finally {
                loadingOlderRef.current = false;
              }
            }}
          >
            加载更早的对话
          </button>
        )}

        {!turns.length && !hasWorkflow && !feedback && !pendingSubmissions.length && (
          <div className="empty-conversation">
            <CiraLogo
              variant="hero"
              height={58}
              className="conversation-logo"
              label={displayName}
            />
            <h1>探索成像与反问题</h1>
            <div
              className="quick-reproduce-prompts quick-goal-grid"
              role="group"
              aria-label="快捷研究起点"
            >
              {QUICK_GOAL_PROMPTS.map(({ id, Icon, title, prompt }) => (
                <button
                  key={id}
                  type="button"
                  className="quick-goal-card motion-hover-lift"
                  disabled={quickBusy}
                  onClick={() => void sendQuickPrompt(prompt)}
                >
                  <Icon
                    size={15}
                    strokeWidth={1.85}
                    className="quick-goal-icon"
                    aria-hidden="true"
                  />
                  <span className="quick-goal-title">{title}</span>
                </button>
              ))}
            </div>
          </div>
        )}

        {turns.map((turn, turnIndex) => {
          const rows = snapshot.messages.filter(
            (m) => m.turn_id === turn.turn_id,
          );
          const user = rows.find(
            (m) =>
              m.message.role === "user" && !m.group_id.startsWith("external-"),
          );
          const userText = user?.message.text.split("\nSelected attachments (source data):")[0] ?? "";
          const steps = snapshot.intents
            .filter((i) => i.turn_id === turn.turn_id)
            .sort(
              (a, b) =>
                a.created - b.created ||
                (a.call_index ?? 0) - (b.call_index ?? 0),
            );
          const correlated = correlateTurnThoughts(turn, rows, steps);
          const diagnosticText = [turn.error?.message, turn.error?.detail];
          const visibleAnswer = diagnosticText.includes(correlated.visibleAnswer.trim()) ? "" : correlated.visibleAnswer;
          const webCitations = visibleAnswer.includes("](http")
            ? extractInlineWebCitations(visibleAnswer, webCatalogByTurn.get(turn.turn_id))
            : undefined;
          const activeCitationIndex =
            hoveredCitation && hoveredCitation.turnId === turn.turn_id
              ? hoveredCitation.index
              : null;
          const handleCitationHover = (index: number | null) =>
            setHoveredCitation(index == null ? null : { turnId: turn.turn_id, index });
          const provisional = !turn.finish_reason;
          const hasTrace =
            steps.length > 0 ||
            Object.keys(correlated.stepThoughts).length > 0 ||
            correlated.standaloneThoughts.length > 0 ||
            !turn.finish_reason;
          const isLatestTurn = turnIndex === turns.length - 1;
          const isFreshTurn = seenTurnsRef.current.freshIds.has(turn.turn_id);
          const turnResumable =
            isLatestTurn &&
            canSubmit &&
            RESUMABLE_FINISH_REASONS.has(turn.finish_reason ?? "");

          const turnDrafts = workflow.drafts.filter(
            (draft) => anchors.get(draft.id) === turn.turn_id,
          );
          const abandonedFragments = (() => {
            if (!turn.finish_reason) return [];
            const events = snapshot.events ?? [];
            const groupIds = Array.from(
              new Set(
                events
                  .filter(
                    (ev) => ev.type === "stream.abandoned" && ev.turn_id === turn.turn_id && ev.group_id,
                  )
                  .map((ev) => String(ev.group_id)),
              ),
            );
            return groupIds
              .map((gid) => {
                const raw = events
                  .filter(
                    (ev) =>
                      ev.type === "text_delta" &&
                      ev.turn_id === turn.turn_id &&
                      ev.group_id === gid &&
                      typeof ev.delta === "string",
                  )
                  .map((ev) => ev.delta as string)
                  .join("");
                const text = stripThinkBlocks(raw, true).trim();
                return { groupId: gid, text };
              })
              .filter((item) => item.text.length > 0);
          })();

          return (
            <Fragment key={turn.turn_id}>
              <section
                className="conversation-turn"
                data-enter={isFreshTurn ? "fresh" : undefined}
                aria-label="对话轮次"
              >
              {user &&
                !["receipt", "analysis", "workflow"].includes(
                  turn.origin ?? "",
                ) && (
                  <div className="user-message-row">
                    {userText.trim() && <CopyButton text={userText} label="复制消息" className="user-message-copy" />}
                    <div className="user-bubble">
                      {turn.origin === "steer" && (
                        <span className="steer-origin-badge">运行中纠偏</span>
                      )}
                      <p data-quote-source="true">{userText}</p>
                      {selectedAttachments(user.message.text).map(
                        (attachment) => (
                          <span key={attachment.attachment_id} className="attachment-pill">
                            {attachment.kind === "image" && (
                              <ImagePreview src={previewAttachmentUrl(snapshot.metadata.id, attachment.attachment_id)} title={attachment.name} />
                            )}
                            <a
                              href={originalAttachmentUrl(snapshot.metadata.id, attachment.attachment_id)}
                              download
                              title="下载保留的原文件"
                            >
                              {attachment.name}
                            </a>
                          </span>
                        ),
                      )}
                    </div>
                  </div>
                )}

              <div className="assistant-message">
                {hasTrace && (
                  <TraceGroup
                    turn={turn}
                    steps={steps}
                    rows={rows}
                    correlatedThoughts={correlated}
                    snapshot={snapshot}
                    openDetail={openDetail}
                    refresh={refresh}
                    onError={onError}
                    executorHost={executorHost}
                    renderApproval={renderApproval}
                    renderResolvedApproval={renderResolvedApproval}
                  />
                )}

                <ToolAccessNotice steps={steps} project={snapshot.project} openDetail={openDetail} />

                {visibleAnswer && (
                  <div
                    className={provisional ? "assistant-provisional trace-standalone-body" : "assistant-prose"}
                    data-enter={provisional || isFreshTurn ? "fresh" : undefined}
                    data-quote-source="true"
                  >
                    <Markdown
                      sessionId={snapshot.metadata.id}
                      onProjectReport={openProjectReport}
                      text={visibleAnswer}
                      streaming={!turn.finish_reason}
                      references={references}
                      webCitations={webCitations}
                      activeCitationIndex={activeCitationIndex}
                      onCitationHover={handleCitationHover}
                      onCitationSnapshot={(item: WebCitationItem) => {
                        if (!item.artifactId) return;
                        openDetail({
                          title: item.locator ? `${item.title} (${item.locator})` : item.title,
                          kind: "text",
                          data: {
                            session_id: snapshot.metadata.id,
                            artifact_id: item.artifactId,
                            offset: item.offset ?? 0,
                            source_url: item.url,
                          },
                        });
                      }}
                      onEvidence={openEvidence}
                    />
                  </div>
                )}

                {abandonedFragments.map((fragment) => (
                  <div key={fragment.groupId} className="turn-abandoned-fragment" role="note">
                    <div className="turn-abandoned-label">生成已中断，未加入模型历史</div>
                    <div className="turn-abandoned-body">
                      <Markdown
                        sessionId={snapshot.metadata.id}
                        onProjectReport={openProjectReport}
                        text={fragment.text}
                        streaming={false}
                        references={references}
                        onEvidence={openEvidence}
                      />
                    </div>
                  </div>
                ))}

                {!visibleAnswer &&
                  abandonedFragments.length === 0 &&
                  (turn.finish_reason === "steered" || turn.finish_reason === "preempted") && (
                    <div className="turn-steer-handoff" role="status">
                      {turn.finish_reason === "preempted"
                        ? "已中断当前步骤，按新要求继续。"
                        : "已收尾当前步骤，按新要求继续。"}
                    </div>
                  )}

                {turn.error && (
                  <ErrorRecoveryCard
                    error={turn.error}
                    busy={quickBusy}
                    live={isLatestTurn}
                    onOpenConnections={
                      isConnectionOrAuthError(turn.error)
                        ? openConnections
                        : undefined
                    }
                    onResume={turnResumable ? () => void resumeTurn() : undefined}
                  />
                )}

                {turn.finish_reason && turn.task_id && !!turn.change_refs?.length && (
                  <TaskChanges changes={turn.change_refs} onOpen={() => openDetail({
                    title: "代码改动", kind: "changes", data: { task_id: turn.task_id },
                  })} />
                )}

                {turn.finish_reason && visibleAnswer && (
                  <div className="answer-actions">
                    <CopyButton text={visibleAnswer} label="复制回答" />
                    {turn.task_id && (
                      <button
                        type="button"
                        className="text-link"
                        onClick={() =>
                          openDetail({
                            title: "任务验证报告",
                            kind: "report",
                            data: { task_id: turn.task_id },
                          })
                        }
                      >
                        验证摘要
                      </button>
                    )}
                    {webCitations && webCitations.items.length > 0 && (
                      <>
                        <span className="answer-actions-divider" aria-hidden="true" />
                        <WebCitationDock
                          items={webCitations.items}
                          activeIndex={activeCitationIndex}
                          onHover={handleCitationHover}
                          onOpenSnapshot={(item) => {
                            if (!item.artifactId) return;
                            openDetail({
                              title: item.locator ? `${item.title} (${item.locator})` : item.title,
                              kind: "text",
                              data: {
                                session_id: snapshot.metadata.id,
                                artifact_id: item.artifactId,
                                offset: item.offset ?? 0,
                                source_url: item.url,
                              },
                            });
                          }}
                        />
                      </>
                    )}
                  </div>
                )}

                {isLatestTurn && turn.finish_reason === "needs_input" && (
                  <div className="turn-guidance-notice" role="status">
                    <MessageSquare size={14} aria-hidden="true" />
                    <span>
                      当前等待你补充或确认研究条件，可在下方输入框回复后继续推进。
                    </span>
                  </div>
                )}

                {isLatestTurn &&
                  turn.finish_reason === "waiting_for_configuration" && (
                    <div className="turn-guidance-notice" role="status">
                      <SlidersHorizontal size={14} aria-hidden="true" />
                      <span>
                        实验方案已生成，点击「配置实验」核对数据、观测与重建参数，或直接运行启动实验。
                      </span>
                    </div>
                  )}
              </div>
              </section>
              {turnDrafts.map(renderDraft)}
            </Fragment>
          );
        })}

        {workflow.drafts
          .filter(
            (draft) =>
              !anchors.has(draft.id) ||
              !turns.some((turn) => turn.turn_id === anchors.get(draft.id)),
          )
          .map(renderDraft)}

        {workflow.flows
          .filter(
            (flow) =>
              !workflow.drafts.some((draft) => draft.id === flow.draft_id),
          )
          .map((flow) => (
            <RunCard
              key={flow.id}
              flow={flow}
              controller={workflow}
              onResult={onResult}
              onDraft={onDraft}
            />
          ))}

        {workflow.stale && (
          <div className="experiment-warning" role="status">
            实验记录暂时无法更新，当前状态可能已过时。
            <button
              type="button"
              className="text-link"
              onClick={() => void workflow.refresh()}
            >
              重新核对
            </button>
            <details>
              <summary>诊断信息</summary>
              {workflow.error}
            </details>
          </div>
        )}

        {workflow.catalogError && hasWorkflow && (
          <div className="experiment-warning">
            算法目录暂不可读。已有配置仍保留。
            <button
              type="button"
              className="text-link"
              onClick={() => void workflow.refreshCapabilities()}
            >
              重新读取目录
            </button>
          </div>
        )}

        {standaloneApprovals.map((approval) => (
          <ApprovalCard
            key={approval.id}
            approval={approval}
            snapshot={snapshot}
            refresh={refresh}
            onError={onError}
            workspaceHost={executorHost}
          />
        ))}

        {(snapshot.delivery_notices ?? []).map((notice) => (
          <div key={notice.inbox_id} className="experiment-stream-notice" role="status">{notice.text}</div>
        ))}
        {pendingSubmissions.map((submission) => {
          const matchingErrorEvent = [...(snapshot.events ?? [])]
            .reverse()
            .find((event) => {
              if (event.type !== "error" || !event.diagnostic) return false;
              if (submission.task_id) {
                return event.task_id === submission.task_id;
              }
              return (
                !event.turn_id &&
                !event.task_id &&
                Boolean(submission.error) &&
                event.error === submission.error
              );
            });
          const structuredError =
            matchingErrorEvent?.diagnostic ?? submission.error;
          return (
            <section className="conversation-turn" key={submission.request_id}>
              <div className="user-message-row">
                {submission.instruction?.trim() && (
                  <CopyButton text={submission.instruction} label="复制消息" className="user-message-copy" />
                )}
                <div className="user-bubble">
                  <p data-quote-source="true">{submission.instruction || "继续当前任务"}</p>
                </div>
              </div>
              {submission.error ? (
                <ErrorRecoveryCard
                  error={structuredError}
                  title={
                    typeof structuredError === "string"
                      ? "请求已保存，但未能完成执行"
                      : undefined
                  }
                  suggestion={`接收编号：${submission.request_id}。可核对配置后重试或继续任务。`}
                  busy={quickBusy}
                  live
                  onOpenConnections={
                    isConnectionOrAuthError(structuredError)
                      ? openConnections
                      : undefined
                  }
                />
              ) : (
                <div className="experiment-stream-notice" role="status">
                  <span>
                    {submission.status === "cancelled"
                      ? "请求已保存，但已取消。"
                      : submission.status === "interrupted"
                        ? "请求已保存，但执行已中断。"
                        : submission.status === "failed"
                          ? "请求已保存，但执行失败。"
                          : "请求已持久化，等待创建对话轮次。"}
                  </span>
                  <small>接收编号：{submission.request_id}</small>
                </div>
              )}
            </section>
          );
        })}

        <SubmissionEcho feedback={feedback} submissions={snapshot.submissions ?? []} />
        <div className="conversation-bottom-anchor" aria-hidden="true" />
      </div>
    </div>

    <button
      type="button"
      className={`latest-button${showLatest ? " is-visible" : ""}`}
      aria-hidden={!showLatest}
      tabIndex={showLatest ? 0 : -1}
      onClick={() => scrollToLatest()}
    >
      <ArrowDown size={14} aria-hidden="true" />
      回到最新
    </button>
    </div>
  );
}
