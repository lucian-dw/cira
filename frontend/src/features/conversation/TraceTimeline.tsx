import { Fragment, useEffect, useMemo, useState, type ReactNode } from "react";
import {
  AlertCircle,
  ArrowUpRight,
  BookOpen,
  CheckCircle2,
  ChevronRight,
  Code2,
  Compass,
  CornerDownRight,
  FilePenLine,
  FileText,
  FlaskConical,
  FolderSearch,
  Globe,
  Laptop,
  LoaderCircle,
  Search,
  Server,
  ShieldCheck,
  ShieldOff,
  Sparkles,
  SquareArrowOutUpRight,
  Terminal,
} from "lucide-react";
import {
  duration,
  statusLabel,
  type Approval,
  type Intent,
  type Snapshot,
  type Turn,
} from "../../lib/api";
import Markdown, { CopyButton } from "../../lib/Markdown";
import Disclosure, { DisclosurePanel } from "../../components/ui/Disclosure";
import type { Detail } from "../Conversation";
import {
  FAILED_STATUSES,
  LIVE_STATUSES,
  PENDING_APPROVAL_STATUSES,
  READ_ONLY_TOOLS,
  correlateTurnThoughts,
  formatStepTitle,
  formatUnifiedTraceSummary,
  isWebTraceStep,
  shouldAutoExpandTrace,
  type CorrelatedTurnThoughts,
  type ThinkingMessageRowLike,
  type ThinkingSegment,
} from "./thinkingUtils";
import { classifyWebSource, humanReadableSourceUrl } from "../../lib/webCitations";

export { READ_ONLY_TOOLS, formatStepTitle };

const RESOLVED_APPROVAL_STATUSES = new Set([
  "approved",
  "allowed",
  "denied",
  "cancelled",
  "expired",
]);

const COMMAND_TOOLS = new Set([
  "run_command",
  "command_status",
  "cancel_command",
  "ssh_run",
  "ssh_status",
  "ssh_cancel",
  "submit_experiment",
]);

const TOOL_ICONS: Record<string, typeof Terminal> = {
  read_file: FileText,
  list_files: FolderSearch,
  search_files: Search,
  read_evidence: FileText,
  read_workflow: FlaskConical,
  read_artifact: FileText,
  read_context_artifact: FileText,
  read_context_history: FileText,
  read_session_history: FileText,
  read_attachment: FileText,
  read_memory: FileText,
  read_source: FileText,
  read_playbook: FileText,
  preview_playbook: FileText,
  execute_playbook: FlaskConical,
  search_experience: Search,
  discover_tools: Search,
  load_tools: Sparkles,
  discover_algorithms: FlaskConical,
  list_scientific_capabilities: FlaskConical,
  list_capabilities: FlaskConical,
  list_datasets: FolderSearch,
  register_attachment_dataset: FolderSearch,
  register_project_dataset: FolderSearch,
  describe_catalog_algorithm: FlaskConical,
  describe_algorithm: FlaskConical,
  get_experiment: FlaskConical,
  get_study: FlaskConical,
  draft_study: FlaskConical,
  advance_study: FlaskConical,
  compare_experiments: FlaskConical,
  validate_experiment: ShieldCheck,
  cancel_experiment: AlertCircle,
  inspect_diagnostics: FlaskConical,
  render_diagnostics: FlaskConical,
  request_clarification: Sparkles,
  propose_followup: Sparkles,
  create_candidate: FilePenLine,
  read_candidate_source: FileText,
  search_candidate_source: Search,
  edit_candidate_source: FilePenLine,
  patch_candidate_source: FilePenLine,
  validate_candidate: ShieldCheck,
  freeze_candidate: ShieldCheck,
  edit_file: FilePenLine,
  run_command: Terminal,
  command_status: Terminal,
  cancel_command: Terminal,
  ssh_run: Terminal,
  ssh_status: Terminal,
  ssh_cancel: Terminal,
  submit_experiment: FlaskConical,
  inspect_case: FlaskConical,
  propose_scientific_workflow: FlaskConical,
  web_search: Globe,
  web_fetch: BookOpen,
};

const SCOPE_LABELS: Record<string, string> = {
  once: "本次",
  session: "本会话",
  project: "本项目",
};

export type ExecutorHostInfo = {
  isRemote: boolean;
  host: string;
  label: string;
};

export function resolveExecutorHost(
  executorHost?: string | null,
  projectExecutorId?: string | null,
): ExecutorHostInfo {
  const raw = (executorHost ?? projectExecutorId ?? "local").trim();
  const stripped = raw.replace(/^(?:ssh|remote):/i, "").trim();
  if (!raw || raw.toLowerCase() === "local" || stripped.toLowerCase() === "local") {
    return { isRemote: false, host: "local", label: "本地" };
  }
  const host = stripped || raw;
  return { isRemote: true, host, label: `远程 · ${host}` };
}

export function numericReceipt(text: string) {
  const labels: Record<string, string> = {
    analytic: "解析值",
    finite_diff: "中心差分",
    abs_err: "绝对误差",
  };
  const matches = [
    ...text.matchAll(
      /\b(analytic|finite_diff|abs_err)\s*=\s*([+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?)/gi,
    ),
  ];
  return [
    ...new Map(
      matches.map((match) => [
        match[1].toLowerCase(),
        {
          label: labels[match[1].toLowerCase()],
          value: match[2],
        },
      ]),
    ).values(),
  ];
}

let revealSequence = 0;
let highlightTimer: ReturnType<typeof setTimeout> | undefined;

const nextFrame = () =>
  new Promise<void>((resolve) => requestAnimationFrame(() => resolve()));

function collectRunningCollapseAnimations(element: HTMLElement): Animation[] {
  const seen = new Set<Animation>();
  const addFrom = (node: Element) => {
    if (typeof node.getAnimations !== "function") return;
    for (const animation of node.getAnimations()) {
      if (animation.playState === "running" || animation.pending) {
        seen.add(animation);
      }
    }
  };
  for (const child of element.querySelectorAll(".collapse-wrapper")) {
    addFrom(child);
  }
  for (
    let parent = element.parentElement;
    parent;
    parent = parent.parentElement
  ) {
    if (parent.classList.contains("collapse-wrapper")) {
      addFrom(parent);
    }
  }
  return [...seen];
}

export function revealStep(intentId: string) {
  const sequence = ++revealSequence;
  window.dispatchEvent(
    new CustomEvent("cira:reveal-step", { detail: intentId }),
  );

  void (async () => {
    // Allow React to commit state updates across TraceGroup, ReadOnlyStepGroup, and TraceStep.
    await nextFrame();
    await nextFrame();
    if (sequence !== revealSequence) return;

    let element = document.getElementById("step-" + intentId);
    if (!element) {
      await nextFrame();
      if (sequence !== revealSequence) return;
      element = document.getElementById("step-" + intentId);
      if (!element) return;
    }

    // Settle all enclosing and nested .collapse-wrapper transitions before scrolling.
    for (let pass = 0; pass < 4; pass++) {
      if (sequence !== revealSequence || !element.isConnected) return;
      let animations = collectRunningCollapseAnimations(element);
      if (animations.length === 0 && pass === 0) {
        await nextFrame();
        if (sequence !== revealSequence || !element.isConnected) return;
        animations = collectRunningCollapseAnimations(element);
      }
      if (animations.length === 0) break;
      await Promise.race([
        Promise.all(animations.map((animation) => animation.finished.catch(() => {}))),
        new Promise<void>((resolve) => setTimeout(resolve, 450)),
      ]);
      await nextFrame();
    }

    if (sequence !== revealSequence || !element.isConnected) return;
    document
      .querySelector(".trace-step.is-revealed")
      ?.classList.remove("is-revealed");
    element.classList.add("is-revealed");
    element
      .querySelector<HTMLButtonElement>(".trace-line")
      ?.focus({ preventScroll: true });
    element.scrollIntoView({
      behavior: matchMedia("(prefers-reduced-motion: reduce)").matches
        ? "instant"
        : "smooth",
      block: "center",
    });
    if (highlightTimer) clearTimeout(highlightTimer);
    highlightTimer = setTimeout(
      () => element.classList.remove("is-revealed"),
      1800,
    );
  })();
}

function extractConciseSummary(
  step: Intent,
  val = step.result?.value,
): string | null {
  if (!val) return null;
  if (step.tool === "web_search" && Array.isArray(val.results)) {
    const base = `命中 ${val.results.length} 条公开来源`;
    const degraded = val.status === "degraded" || (Array.isArray(val.warnings) && val.warnings.length > 0);
    return degraded ? `${base}（已降级）` : base;
  }
  if (step.tool === "web_fetch") {
    const loc = typeof val.locator === "string" && val.locator ? `${val.locator} · ` : "";
    const sliceLen = typeof val.text === "string" ? val.text.length : 0;
    const total = typeof val.total_chars === "number" ? val.total_chars : sliceLen;
    return `${loc}读取 ${sliceLen}/${total} 字符`;
  }
  const raw: string | null =
    typeof val.output === "string"
      ? val.output
      : typeof val.text === "string"
        ? val.text
        : null;
  if (!raw) return null;
  const lines = raw
    .split("\n")
    .map((l) => l.trim())
    .filter(Boolean);
  if (!lines.length) return null;

  if (step.tool === "read_file") {
    return `共读取 ${lines.length} 行代码`;
  }
  if (step.tool === "list_files") {
    return `包含 ${lines.length} 个文件/目录项`;
  }
  const lastLine = lines[lines.length - 1];
  return lastLine.length > 88 ? lastLine.slice(0, 88) + "…" : lastLine;
}

export type TraceTimelineEntry =
  | { kind: "step"; step: Intent }
  | { kind: "readonly-group"; id: string; steps: Intent[] };

function isCollapsibleReadOnlyStep(step: Intent, snapshot: Snapshot): boolean {
  if (!READ_ONLY_TOOLS.has(step.tool)) return false;
  const receipt = snapshot.inspector?.commands.find(
    (command) => command.intent_id === step.intent_id,
  );
  const status = receipt?.status ?? step.status;
  if (LIVE_STATUSES.has(status) || FAILED_STATUSES.has(status)) return false;
  const hasApproval = snapshot.approvals.some(
    (a) =>
      a.intent_id === step.intent_id &&
      PENDING_APPROVAL_STATUSES.has(a.status),
  );
  return !hasApproval;
}

/**
 * Group consecutive low-noise read-only exploration steps (length >= 3) while keeping
 * high-signal, live, failed, or approval-gated steps individually visible.
 */
export function groupTraceSteps(
  steps: Intent[],
  snapshot: Snapshot,
): TraceTimelineEntry[] {
  const entries: TraceTimelineEntry[] = [];
  let buffer: Intent[] = [];

  const flush = () => {
    if (buffer.length >= 3) {
      entries.push({
        kind: "readonly-group",
        id: `${buffer[0].intent_id}..${buffer[buffer.length - 1].intent_id}`,
        steps: buffer,
      });
    } else {
      for (const step of buffer) {
        entries.push({ kind: "step", step });
      }
    }
    buffer = [];
  };

  for (const step of steps) {
    if (isCollapsibleReadOnlyStep(step, snapshot)) {
      buffer.push(step);
    } else {
      flush();
      entries.push({ kind: "step", step });
    }
  }
  flush();
  // Avoid redundant two-level nesting when the entire turn is one read-only sequence.
  if (entries.length === 1 && entries[0].kind === "readonly-group") {
    return entries[0].steps.map((step) => ({ kind: "step", step }));
  }
  return entries;
}

function summarizeReadOnlyTargets(steps: Intent[]): string {
  const names: string[] = [];
  for (const step of steps) {
    if (step.tool === "web_fetch") {
      const label = formatStepTitle(step, false).subject;
      if (label && !names.includes(label)) {
        names.push(label);
      }
      if (names.length >= 2) break;
      continue;
    }
    const raw =
      typeof step.arguments?.path === "string"
        ? step.arguments.path
        : typeof step.arguments?.algorithm_id === "string"
          ? step.arguments.algorithm_id
          : typeof step.arguments?.query === "string"
            ? `「${step.arguments.query}」`
            : formatStepTitle(step, false).subject;
    if (!raw) continue;
    const cleaned =
      raw === "." || raw === "./" ? "项目根目录" : raw;
    const base = cleaned.includes("/")
      ? cleaned.split("/").filter(Boolean).pop() ?? cleaned
      : cleaned;
    if (base && !names.includes(base)) {
      names.push(base);
    }
    if (names.length >= 2) break;
  }
  if (!names.length) return "";
  return steps.length > names.length ? `${names.join("、")} 等` : names.join("、");
}

function readStoredToggle(storageKey: string): boolean | undefined {
  try {
    const raw = sessionStorage.getItem(storageKey);
    return raw === null ? undefined : raw === "true";
  } catch {
    return undefined;
  }
}

function writeStoredToggle(storageKey: string, value: boolean) {
  try {
    sessionStorage.setItem(storageKey, String(value));
  } catch {
    // Ignore storage errors
  }
}

export type TraceStepProps = {
  step: Intent;
  snapshot: Snapshot;
  openDetail: (d: Detail) => void;
  refresh?: () => Promise<void>;
  onError?: (s: string) => void;
  taskId?: string;
  /** Optional execution host override (e.g. `"im2"` when workspace is remote). */
  executorHost?: string;
  /** Slot to render active approval cards (`awaiting_user` / `awaiting_review`). */
  renderApproval?: (approval: Approval) => ReactNode;
  /** Optional slot to render resolved approval receipts (`approved` / `denied` / etc.). */
  renderResolvedApproval?: (approval: Approval) => ReactNode;
};

export function TraceStep({
  step,
  snapshot,
  openDetail,
  taskId,
  executorHost,
  renderApproval,
  renderResolvedApproval,
}: TraceStepProps) {
  const key = "cira.step." + snapshot.metadata.id + "." + step.intent_id;
  const [manual, setManual] = useState<boolean | undefined>(() =>
    readStoredToggle(key),
  );

  useEffect(() => {
    const reveal = (event: Event) => {
      if ((event as CustomEvent<string>).detail === step.intent_id) {
        setManual(true);
      }
    };
    window.addEventListener("cira:reveal-step", reveal);
    return () => window.removeEventListener("cira:reveal-step", reveal);
  }, [step.intent_id]);

  const receipt = snapshot.inspector?.commands.find(
    (command) => command.intent_id === step.intent_id,
  );
  const status = receipt?.status ?? step.status;
  const live = LIVE_STATUSES.has(status);
  const failed = FAILED_STATUSES.has(status);

  const pendingApproval = snapshot.approvals.find(
    (a) =>
      a.intent_id === step.intent_id && PENDING_APPROVAL_STATUSES.has(a.status),
  );
  const resolvedApproval = !pendingApproval
    ? snapshot.approvals.find(
        (a) =>
          a.intent_id === step.intent_id &&
          RESOLVED_APPROVAL_STATUSES.has(a.status),
      )
    : undefined;

  const hostInfo = resolveExecutorHost(
    executorHost ?? pendingApproval?.body?.executor_id ?? resolvedApproval?.body?.executor_id,
    snapshot.project?.executor_id,
  );

  const expanded = manual ?? live;
  const Icon = TOOL_ICONS[step.tool] ?? FileText;
  const isCommandStep = COMMAND_TOOLS.has(step.tool) || Boolean(receipt);

  const value = receipt
    ? { ...step.result?.value, output: receipt.output }
    : step.result?.value;
  const error = receipt?.error ?? step.result?.error;
  const commandText =
    typeof receipt?.command === "string" && receipt.command.trim()
      ? receipt.command.trim()
      : typeof step.arguments?.command === "string" &&
          step.arguments.command.trim()
        ? step.arguments.command.trim()
        : "";

  const exitCode: number | null =
    typeof receipt?.exit_code === "number"
      ? receipt.exit_code
      : typeof step.result?.value?.exit_code === "number"
        ? step.result.value.exit_code
        : null;

  const isWebSearch = step.tool === "web_search";
  const isWebFetchLike =
    step.tool === "web_fetch" ||
    (step.tool === "read_context_artifact" && Boolean(value?.untrusted_external_web));
  const searchResults: Array<{
    title: string;
    url: string;
    source?: string;
    date?: string;
    snippet?: string;
    arxiv_id?: string;
  }> =
    isWebSearch && Array.isArray(value?.results)
      ? value.results.filter(
          (item: any) => item && typeof item === "object" && typeof item.url === "string",
        )
      : [];

  const preview = error
    ? String(
        typeof error === "string" ? error : (error.detail ?? error.message),
      )
    : typeof value?.text === "string"
      ? value.text
      : typeof value?.output === "string"
        ? value.output
        : commandText
          ? `$ ${commandText}`
          : "";

  const hasExpandableContent = Boolean(
    (preview && preview.trim().length > 0) ||
      searchResults.length > 0 ||
      isCommandStep ||
      step.tool === "edit_file",
  );
  const webSourceUrl = isWebFetchLike
    ? (typeof value?.url === "string" && value.url) ||
      (typeof value?.canonical_url === "string" && value.canonical_url) ||
      (typeof step.arguments?.url === "string" ? step.arguments.url : "")
    : "";
  const webSourceOpenUrl = isWebFetchLike
    ? humanReadableSourceUrl(
        typeof value?.canonical_url === "string" && value.canonical_url
          ? value.canonical_url
          : webSourceUrl,
      )
    : "";
  const webSourceKind = isWebFetchLike ? String(value?.source_kind ?? "") : "";
  const webSourceInfo = isWebFetchLike
    ? classifyWebSource(webSourceOpenUrl || webSourceUrl, webSourceKind)
    : null;
  const webSourceBadgeLabel = (() => {
    if (!isWebFetchLike) return "";
    if (webSourceKind === "arxiv_html") return "arXiv HTML";
    if (webSourceKind === "pdf") {
      const pages = Array.isArray(value?.extracted_pages) ? value.extracted_pages : null;
      return pages && pages.length === 2 ? `PDF p.${pages[0]}–${pages[1]}` : "PDF";
    }
    if (webSourceKind === "code" || webSourceInfo?.kind === "code") return "GitHub";
    return webSourceInfo?.host || "公网来源";
  })();
  const webLocator = isWebFetchLike && typeof value?.locator === "string"
    ? value.locator.trim().replace(/^match:/i, "").trim()
    : "";
  const webSliceStat =
    isWebFetchLike && typeof value?.total_chars === "number" && value.total_chars > 0
      ? typeof value?.text === "string" && value.text.length < value.total_chars
        ? `${value.text.length.toLocaleString()} / ${value.total_chars.toLocaleString()} 字`
        : `${value.total_chars.toLocaleString()} 字`
      : "";
  const artifact = step.result?.value?.artifact_id;
  const { verb, subject } = formatStepTitle(step, live);
  const conciseSummary = error ? preview : extractConciseSummary(step, value);
  const receiptMetrics = useMemo(
    () => (preview ? numericReceipt(preview) : []),
    [preview],
  );

  const showLineHostBadge =
    isCommandStep ||
    (hostInfo.isRemote &&
      (step.tool === "edit_file" ||
        step.tool === "propose_scientific_workflow"));

  const toggle = () => {
    if (!hasExpandableContent) return;
    const next = !expanded;
    setManual(next);
    writeStoredToggle(key, next);
  };

  const showCommandEcho =
    Boolean(commandText) &&
    preview.trim() !== `$ ${commandText}`.trim();

  const resolvedApproved =
    resolvedApproval &&
    (resolvedApproval.status === "approved" ||
      resolvedApproval.status === "allowed");

  const isReadOnlyMiss = failed && READ_ONLY_TOOLS.has(step.tool);

  return (
    <div
      id={"step-" + step.intent_id}
      data-enter={live ? "fresh" : undefined}
      className={
        "trace-step" +
        (live ? " is-active" : "") +
        (failed ? " is-error" : "") +
        (isReadOnlyMiss ? " is-readonly-miss" : "") +
        (expanded ? " is-expanded" : "")
      }
    >
      <button
        type="button"
        className="trace-line"
        onClick={toggle}
        aria-expanded={hasExpandableContent ? expanded : undefined}
        title={`${verb} ${subject}`}
      >
        <span className="step-icon-slot" aria-hidden="true">
          {live ? (
            <LoaderCircle size={14} className="spinner accent-icon" />
          ) : failed ? (
            <AlertCircle size={14} />
          ) : (
            <Icon size={14} />
          )}
        </span>

        <span className={"step-title" + (live ? " shimmer-text" : "")}>
          <span className="step-verb">{verb}</span>{" "}
          <code className="step-subject">{subject}</code>
        </span>

        {showLineHostBadge && (
          <span
            className={`step-host-pill ${hostInfo.isRemote ? "is-remote" : "is-local"}`}
            title={
              hostInfo.isRemote
                ? `远程工作台：${hostInfo.host}`
                : "本地工作台执行"
            }
          >
            {hostInfo.isRemote ? (
              <Server size={11} aria-hidden="true" />
            ) : (
              <Laptop size={11} aria-hidden="true" />
            )}
            <span>{hostInfo.label}</span>
          </span>
        )}

        {pendingApproval ? (
          <span className="step-pill warning">待确认</span>
        ) : live ? (
          <span className="step-pill active">运行中</span>
        ) : status === "cancelled_before_dispatch" ? (
          <span className="step-pill muted-error">未执行</span>
        ) : failed ? (
          <span
            className={`step-pill ${isReadOnlyMiss ? "muted-error" : "danger"}`}
          >
            {statusLabel[status] ?? status}
          </span>
        ) : exitCode !== null && exitCode !== 0 ? (
          <span className="step-pill danger">exit {exitCode}</span>
        ) : status === "completed" && step.tool === "edit_file" ? (
          <span className="step-diff-badge">已更新</span>
        ) : status === "completed" && isWebSearch ? (
          <span className="step-count-pill">
            {value?.status === "degraded"
              ? `${searchResults.length} 条 · 已降级`
              : `${searchResults.length} 条来源`}
          </span>
        ) : null}

        {hasExpandableContent && (
          <ChevronRight
            size={13}
            aria-hidden="true"
            className={"step-chevron" + (expanded ? " rotated" : "")}
          />
        )}
      </button>

      {!expanded &&
        conciseSummary &&
        (isCommandStep || failed) && (
          <div className="step-tree-receipt">
            <CornerDownRight
              size={12}
              className="tree-branch"
              aria-hidden="true"
            />
            <code>{conciseSummary}</code>
          </div>
        )}

      <DisclosurePanel open={expanded}>
        {hasExpandableContent && (
          <div className={"step-detail" + (live ? " streaming-box" : "")}>
            {isWebSearch && searchResults.length > 0 ? (
              <ul className="web-search-results" aria-label="检索命中的公开来源">
                {searchResults.map((item, idx) => {
                  const info = classifyWebSource(item.url, item.source);
                  const metaParts = [
                    item.arxiv_id ? `arXiv:${item.arxiv_id}` : info.shortMeta,
                    item.date ? item.date.slice(0, 7) : "",
                  ].filter(Boolean);
                  return (
                    <li className="web-search-result-item" key={`${item.url}-${idx}`}>
                      <a
                        href={item.url}
                        target="_blank"
                        rel="noreferrer noopener"
                        className="web-search-result-link"
                      >
                        <span className="web-search-result-title">{item.title || item.url}</span>
                        <ArrowUpRight size={12} className="web-search-result-arrow" aria-hidden="true" />
                      </a>
                      <div className="web-search-result-meta">
                        {metaParts.length > 0 && (
                          <span className="web-search-result-tag">{metaParts.join(" · ")}</span>
                        )}
                        {item.snippet && (
                          <span className="web-search-result-snippet">{item.snippet}</span>
                        )}
                      </div>
                    </li>
                  );
                })}
              </ul>
            ) : (
              <>
                {(isCommandStep || exitCode !== null || preview) && (
                  <div className="step-detail-header">
                    <div className="step-detail-meta">
                      {isWebFetchLike ? (
                        <>
                          <span className="step-source-pill">
                            {webSourceInfo?.kind === "code" ? (
                              <Code2 size={11} aria-hidden="true" />
                            ) : webSourceInfo?.kind === "paper" ? (
                              <BookOpen size={11} aria-hidden="true" />
                            ) : (
                              <Globe size={11} aria-hidden="true" />
                            )}
                            <span>{webSourceBadgeLabel}</span>
                          </span>
                          {webLocator && (
                            <span className="step-locator-pill">{webLocator}</span>
                          )}
                          {webSliceStat && (
                            <span className="step-slice-stat">{webSliceStat}</span>
                          )}
                        </>
                      ) : (
                        <span
                          className={`step-host-pill ${hostInfo.isRemote ? "is-remote" : "is-local"}`}
                        >
                          {hostInfo.isRemote ? (
                            <Server size={11} aria-hidden="true" />
                          ) : (
                            <Laptop size={11} aria-hidden="true" />
                          )}
                          <span>{hostInfo.label}</span>
                        </span>
                      )}
                      {exitCode !== null && (
                        <span
                          className={`step-exit-pill ${exitCode === 0 ? "is-ok" : "is-error"}`}
                        >
                          {exitCode === 0 ? (
                            <CheckCircle2 size={11} aria-hidden="true" />
                          ) : (
                            <AlertCircle size={11} aria-hidden="true" />
                          )}
                          <span>exit {exitCode}</span>
                        </span>
                      )}
                    </div>
                    <div className="step-detail-actions">
                      {webSourceOpenUrl && /^https?:\/\//i.test(webSourceOpenUrl) && (
                        <a
                          href={webSourceOpenUrl}
                          target="_blank"
                          rel="noreferrer noopener"
                          className="step-source-link"
                          title={`打开原文：${webSourceOpenUrl}`}
                        >
                          <span>打开原文</span>
                          <ArrowUpRight size={11} aria-hidden="true" />
                        </a>
                      )}
                      {commandText && (
                        <CopyButton
                          text={commandText}
                          label="复制命令"
                          buttonText="命令"
                        />
                      )}
                      {preview && (
                        <CopyButton
                          text={preview}
                          label="复制输出"
                          buttonText="输出"
                        />
                      )}
                    </div>
                  </div>
                )}

                {showCommandEcho && (
                  <div className="step-command-echo">
                    <code>$ {commandText}</code>
                  </div>
                )}

                {receiptMetrics.length > 0 && (
                  <div
                    className="step-receipt-pills"
                    aria-label="数值验证回执"
                  >
                    {receiptMetrics.map((metric) => (
                      <span className="step-receipt-pill" key={metric.label}>
                        <span className="step-receipt-label">{metric.label}</span>
                        <code className="step-receipt-value">{metric.value}</code>
                      </span>
                    ))}
                  </div>
                )}

                {preview &&
                  (isWebFetchLike && webSourceKind !== "code" ? (
                    <div className="web-fetch-excerpt">
                      {preview.length > 1400 ? preview.slice(0, 1400) + "\n…" : preview}
                    </div>
                  ) : (
                    <pre>
                      {preview.length > 2000
                        ? preview.slice(0, 2000) + "\n…"
                        : preview}
                    </pre>
                  ))}

                {((step.tool === "edit_file" && taskId) || artifact) && (
                  <div className="step-detail-footer">
                    {step.tool === "edit_file" && taskId && (
                      <button
                        type="button"
                        className="text-link"
                        onClick={() =>
                          openDetail({
                            title: "代码改动 Diff",
                            kind: "changes",
                            data: { task_id: taskId },
                          })
                        }
                      >
                        <FilePenLine size={12} aria-hidden="true" />
                        查看完整 Diff
                      </button>
                    )}
                    {artifact && (
                      <button
                        type="button"
                        className="text-link muted-link"
                        onClick={() =>
                          openDetail({
                            title: `${verb} ${subject}`,
                            kind: "text",
                            data: {
                              text: preview,
                              artifact_id: artifact,
                              session_id: snapshot.metadata.id,
                            },
                          })
                        }
                      >
                        完整输出 <SquareArrowOutUpRight size={11} aria-hidden="true" />
                      </button>
                    )}
                  </div>
                )}
              </>
            )}
          </div>
        )}
      </DisclosurePanel>

      {pendingApproval && renderApproval ? renderApproval(pendingApproval) : null}

      {resolvedApproval &&
        (renderResolvedApproval ? (
          renderResolvedApproval(resolvedApproval)
        ) : (
          <div
            className={`step-approval-receipt ${resolvedApproved ? "is-approved" : "is-denied"}`}
          >
            {resolvedApproved ? (
              <ShieldCheck size={12} aria-hidden="true" />
            ) : (
              <ShieldOff size={12} aria-hidden="true" />
            )}
            <span>
              {resolvedApproved
                ? `已批准${resolvedApproval.scope && SCOPE_LABELS[resolvedApproval.scope] ? ` · ${SCOPE_LABELS[resolvedApproval.scope]}` : ""}`
                : statusLabel[resolvedApproval.status] ?? "已拒绝"}
            </span>
          </div>
        ))}
    </div>
  );
}

function renderStandaloneThought(segment: ThinkingSegment) {
  return (
    <div
      key={segment.id}
      className={`trace-standalone-thought is-${segment.kind}`}
    >
      <div className="trace-standalone-meta">
        {segment.kind === "analysis" ? (
          <Compass size={12} aria-hidden="true" />
        ) : (
          <Sparkles size={12} aria-hidden="true" />
        )}
        <span>{segment.label}</span>
      </div>
      <div className="trace-standalone-body">
        <Markdown text={segment.text} streaming={Boolean(segment.streaming)} />
      </div>
    </div>
  );
}

function ReadOnlyStepGroup({
  groupId,
  steps,
  stepThoughts,
  skipFirstStepThought,
  snapshot,
  openDetail,
  refresh,
  onError,
  taskId,
  executorHost,
  renderApproval,
  renderResolvedApproval,
}: {
  groupId: string;
  steps: Intent[];
  stepThoughts?: Record<string, string>;
  skipFirstStepThought?: boolean;
  snapshot: Snapshot;
  openDetail: (d: Detail) => void;
  refresh?: () => Promise<void>;
  onError?: (s: string) => void;
  taskId?: string;
  executorHost?: string;
  renderApproval?: (approval: Approval) => ReactNode;
  renderResolvedApproval?: (approval: Approval) => ReactNode;
}) {
  const [open, setOpen] = useState(false);

  useEffect(() => {
    const reveal = (event: Event) => {
      const targetId = (event as CustomEvent<string>).detail;
      if (steps.some((step) => step.intent_id === targetId)) {
        setOpen(true);
      }
    };
    window.addEventListener("cira:reveal-step", reveal);
    return () => window.removeEventListener("cira:reveal-step", reveal);
  }, [steps]);

  const previewText = useMemo(() => summarizeReadOnlyTargets(steps), [steps]);
  const allWeb = useMemo(() => steps.every(isWebTraceStep), [steps]);
  const groupVerb = allWeb
    ? `检索并读取了 ${steps.length} 项公开来源`
    : `查阅了 ${steps.length} 项文件与证据`;

  return (
    <Disclosure
      id={`readonly-group-${groupId}`}
      open={open}
      onOpenChange={setOpen}
      className="trace-readonly-group"
      trigger={({ open: isOpen, buttonProps }) => (
        <button
          {...buttonProps}
          className="trace-line trace-readonly-trigger"
          title={previewText ? `${groupVerb}（${previewText}）` : groupVerb}
        >
          <span className="step-icon-slot" aria-hidden="true">
            {allWeb ? <Globe size={14} /> : <FolderSearch size={14} />}
          </span>
          <span className="step-title">
            <span className="step-verb">{groupVerb}</span>
            {previewText && (
              <span className="trace-readonly-preview"> · {previewText}</span>
            )}
          </span>
          <ChevronRight
            size={13}
            aria-hidden="true"
            className={"step-chevron" + (isOpen ? " rotated" : "")}
          />
        </button>
      )}
    >
      <div className="trace-readonly-list">
        {steps.map((step, index) => {
          const note =
            index === 0 && skipFirstStepThought
              ? undefined
              : stepThoughts?.[step.intent_id];
          return (
            <Fragment key={step.intent_id}>
              {note && (
                <div className="trace-thought-note">
                  <Markdown text={note} streaming={false} />
                </div>
              )}
              <TraceStep
                step={step}
                snapshot={snapshot}
                openDetail={openDetail}
                refresh={refresh}
                onError={onError}
                taskId={taskId}
                executorHost={executorHost}
                renderApproval={renderApproval}
                renderResolvedApproval={renderResolvedApproval}
              />
            </Fragment>
          );
        })}
      </div>
    </Disclosure>
  );
}

export type TraceGroupProps = {
  turn: Turn;
  steps: Intent[];
  /** Optional turn message rows used to correlate intermediate reasoning & `<think>` blocks. */
  rows?: ThinkingMessageRowLike[];
  /** Optional pre-computed correlation result when the parent already extracted `visibleAnswer`. */
  correlatedThoughts?: CorrelatedTurnThoughts;
  snapshot: Snapshot;
  openDetail: (d: Detail) => void;
  refresh?: () => Promise<void>;
  onError?: (s: string) => void;
  /** Optional remote host label (e.g. `"im2"`). Defaults to `snapshot.project.executor_id`. */
  executorHost?: string;
  /** Slot prop for injecting ApprovalCard for pending approvals (`awaiting_user` / `awaiting_review`). */
  renderApproval?: (approval: Approval) => ReactNode;
  /** Optional slot prop for rendering resolved approval receipts (`approved` / `denied`). */
  renderResolvedApproval?: (approval: Approval) => ReactNode;
};

export function TraceGroup({
  turn,
  steps,
  rows,
  correlatedThoughts,
  snapshot,
  openDetail,
  refresh,
  onError,
  executorHost,
  renderApproval,
  renderResolvedApproval,
}: TraceGroupProps) {
  const key = "cira.turn." + snapshot.metadata.id + "." + turn.turn_id;
  const [manual, setManual] = useState<boolean | undefined>(() =>
    readStoredToggle(key),
  );
  const [now, setNow] = useState(() => Date.now());

  useEffect(() => {
    setManual(readStoredToggle(key));
  }, [key]);

  useEffect(() => {
    const reveal = (event: Event) => {
      if (
        steps.some(
          (step) => step.intent_id === (event as CustomEvent<string>).detail,
        )
      ) {
        setManual(true);
      }
    };
    window.addEventListener("cira:reveal-step", reveal);
    return () => window.removeEventListener("cira:reveal-step", reveal);
  }, [steps]);

  useEffect(() => {
    if (turn.ended) return;
    const timer = setInterval(() => setNow(Date.now()), 400);
    return () => clearInterval(timer);
  }, [turn.ended]);

  const correlated = useMemo(
    () =>
      correlatedThoughts ?? correlateTurnThoughts(turn, rows ?? [], steps),
    [correlatedThoughts, turn, rows, steps],
  );

  const active = !turn.finish_reason;
  const waitingApproval = useMemo(
    () =>
      turn.finish_reason === "waiting_approval" ||
      steps.some((step) =>
        snapshot.approvals.some(
          (a) =>
            a.intent_id === step.intent_id &&
            PENDING_APPROVAL_STATUSES.has(a.status),
        ),
      ),
    [turn.finish_reason, steps, snapshot.approvals],
  );
  const autoExpand = useMemo(
    () => shouldAutoExpandTrace(turn, steps, snapshot),
    [turn, steps, snapshot],
  );
  const hasActionError = autoExpand && !waitingApproval;
  const expanded = manual ?? autoExpand;

  const elapsed = turn.ended
    ? (turn.active_seconds ?? turn.ended - turn.started)
    : now / 1000 - turn.started - (turn.wait_seconds ?? 0);

  const groupedEntries = useMemo(
    () => groupTraceSteps(steps, snapshot),
    [steps, snapshot],
  );

  const hostInfo = resolveExecutorHost(
    executorHost,
    snapshot.project?.executor_id,
  );

  const activeStep = useMemo(() => {
    if (!active) return null;
    for (let i = steps.length - 1; i >= 0; i--) {
      const step = steps[i];
      const receipt = snapshot.inspector?.commands.find(
        (cmd) => cmd.intent_id === step.intent_id,
      );
      const status = receipt?.status ?? step.status;
      if (LIVE_STATUSES.has(status)) return step;
    }
    return null;
  }, [active, steps, snapshot.inspector]);

  const summaryText = useMemo(
    () =>
      formatUnifiedTraceSummary(
        turn,
        steps,
        correlated.standaloneThoughts,
        activeStep,
        hostInfo,
      ),
    [turn, steps, correlated.standaloneThoughts, activeStep, hostInfo],
  );

  const hasStepThoughts = Object.keys(correlated.stepThoughts).length > 0;
  const hasAnyContent =
    steps.length > 0 ||
    hasStepThoughts ||
    correlated.standaloneThoughts.length > 0;

  if (!hasAnyContent && !active) return null;

  const renderedThoughtIds = new Set<string>();
  const hasWebSteps = steps.some(isWebTraceStep);
  const activeIsWeb = Boolean(activeStep && isWebTraceStep(activeStep));
  const summaryIcon = active ? (
    activeIsWeb ? (
      <Globe size={13} className="pulse-icon" />
    ) : activeStep ? (
      <LoaderCircle size={13} className="spinner accent-icon" />
    ) : (
      <Sparkles size={13} className="pulse-icon" />
    )
  ) : waitingApproval ? (
    <AlertCircle size={13} className="trace-icon-warning" />
  ) : hasActionError ? (
    <AlertCircle size={13} className="trace-icon-danger" />
  ) : hasWebSteps ? (
    <Globe size={13} className="trace-icon-done" />
  ) : steps.length > 0 ? (
    <CheckCircle2 size={13} className="trace-icon-done" />
  ) : (
    <Sparkles size={13} className="trace-icon-done" />
  );

  return (
    <Disclosure
      id={`trace-group-${turn.turn_id}`}
      open={expanded}
      onOpenChange={(next) => {
        setManual(next);
        writeStoredToggle(key, next);
      }}
      className={
        "trace-group" +
        (active ? " running" : "") +
        (waitingApproval ? " is-warning" : "") +
        (hasActionError ? " is-error" : "")
      }
      trigger={({ open, buttonProps }) => (
        <button
          {...buttonProps}
          className="trace-summary"
          title={open ? "收起执行过程" : "展开执行过程"}
        >
          <span className="summary-icon" aria-hidden="true">
            {summaryIcon}
          </span>
          <span
            className={active ? "summary-title shimmer-text" : "summary-title"}
          >
            {summaryText}
          </span>
          <span className="meta trace-elapsed">
            · {duration(Math.max(0, elapsed))}
          </span>
          {hostInfo.isRemote && steps.length > 0 && (
            <span className="step-host-pill is-remote">
              <Server size={10} aria-hidden="true" />
              <span>{hostInfo.host}</span>
            </span>
          )}
          <ChevronRight
            size={13}
            aria-hidden="true"
            className={`ui-disclosure-chevron trace-chevron${open ? " is-open" : ""}`}
          />
        </button>
      )}
    >
      <div className="trace-tree">
        {groupedEntries.map((entry) => {
          const anchorStepId =
            entry.kind === "readonly-group"
              ? entry.steps[0].intent_id
              : entry.step.intent_id;
          const anchoredThoughts = correlated.standaloneThoughts.filter(
            (segment) =>
              segment.beforeStepId === anchorStepId &&
              !renderedThoughtIds.has(segment.id),
          );
          for (const segment of anchoredThoughts) {
            renderedThoughtIds.add(segment.id);
          }
          const attachedNote = correlated.stepThoughts[anchorStepId];

          return (
            <Fragment
              key={
                entry.kind === "readonly-group"
                  ? entry.id
                  : entry.step.intent_id
              }
            >
              {anchoredThoughts.map(renderStandaloneThought)}
              {attachedNote && (
                <div className="trace-thought-note">
                  <Markdown text={attachedNote} streaming={false} />
                </div>
              )}
              {entry.kind === "readonly-group" ? (
                <ReadOnlyStepGroup
                  groupId={entry.id}
                  steps={entry.steps}
                  stepThoughts={correlated.stepThoughts}
                  skipFirstStepThought={Boolean(attachedNote)}
                  snapshot={snapshot}
                  openDetail={openDetail}
                  refresh={refresh}
                  onError={onError}
                  taskId={turn.task_id}
                  executorHost={executorHost}
                  renderApproval={renderApproval}
                  renderResolvedApproval={renderResolvedApproval}
                />
              ) : (
                <TraceStep
                  step={entry.step}
                  snapshot={snapshot}
                  openDetail={openDetail}
                  refresh={refresh}
                  onError={onError}
                  taskId={turn.task_id}
                  executorHost={executorHost}
                  renderApproval={renderApproval}
                  renderResolvedApproval={renderResolvedApproval}
                />
              )}
            </Fragment>
          );
        })}

        {correlated.standaloneThoughts
          .filter((segment) => !renderedThoughtIds.has(segment.id))
          .map(renderStandaloneThought)}

        {groupedEntries.length === 0 &&
          correlated.standaloneThoughts.length === 0 &&
          active && (
            <div className="trace-empty-note">
              正在连接模型并分析研究目标…
            </div>
          )}
      </div>
    </Disclosure>
  );
}

export default TraceGroup;
