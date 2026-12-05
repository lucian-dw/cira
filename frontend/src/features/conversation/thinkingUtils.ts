/**
 * Pure framework-free helpers for extracting visible thinking/reasoning content
 * strictly from existing backend Turn & Message fields (zero backend changes).
 *
 * Directly importable by Vite/TypeScript and Node 24 `node:test`.
 */

import { turnText } from "../../lib/turnPresentation.ts";
import { webSourceKey } from "../../lib/webCitations.ts";

export type ThinkingToolCallLike = {
  id?: string;
  name?: string;
  arguments?: unknown;
};

export type ThinkingMessageLike = {
  role?: string;
  text?: string;
  tool_calls?: ThinkingToolCallLike[] | null;
};

export type ThinkingMessageRowLike = {
  id?: string | number;
  turn_id?: string;
  group_id?: string;
  message?: ThinkingMessageLike | null;
};

export type ThinkingTurnLike = {
  turn_id: string;
  finish_reason?: string | null;
  partial_text?: string | null;
  origin?: string | null;
  started?: number;
  ended?: number | null;
  active_seconds?: number | null;
  wait_seconds?: number | null;
};

export type ThinkingSegmentKind = "intermediate" | "think_tag" | "analysis";

export type ThinkingSegment = {
  id: string;
  kind: ThinkingSegmentKind;
  label: string;
  text: string;
  /** Tool names called right after an intermediate assistant thought. */
  tools?: string[];
  /** True while an unclosed <think> block is actively streaming. */
  streaming?: boolean;
  /** Optional intent_id when an intermediate <think> precedes a specific tool step. */
  beforeStepId?: string;
};

export type TraceIntentLike = {
  intent_id: string;
  turn_id?: string;
  group_id?: string;
  call_id?: string;
  call_index?: number;
  tool: string;
  arguments?: Record<string, any> | null;
  result?: Record<string, any> | null;
  status: string;
  created: number;
};

export type TraceSnapshotLike = {
  approvals?: Array<{ intent_id: string; status: string }> | null;
  inspector?: {
    commands?: Array<{ intent_id: string; status: string }> | null;
  } | null;
};

export type TraceHostInfoLike =
  | {
      isRemote?: boolean;
      host?: string;
      label?: string;
    }
  | null
  | undefined;

export type CorrelatedTurnThoughts = {
  /** Mapping from the first matching step's `intent_id` to its cleaned intermediate reasoning note. */
  stepThoughts: Record<string, string>;
  /** Standalone `<think>` blocks, `analysis` hypotheses, or unmatched intermediate thoughts. */
  standaloneThoughts: ThinkingSegment[];
  /** Cleaned visible answer prose (with `<think>` stripped & analysis JSON formatted). */
  visibleAnswer: string;
  /** True when an unclosed `<think>` block is actively streaming. */
  hasOpenThink: boolean;
};

export const READ_ONLY_TOOLS = new Set([
  "read_file",
  "list_files",
  "search_files",
  "read_evidence",
  "read_workflow",
  "read_artifact",
  "discover_tools",
  "load_tools",
  "discover_algorithms",
  "list_scientific_capabilities",
  "list_capabilities",
  "list_datasets",
  "describe_catalog_algorithm",
  "read_context_artifact",
  "read_context_history",
  "read_attachment",
  "read_session_history",
  "search_experience",
  "read_memory",
  "read_source",
  "read_playbook",
  "preview_playbook",
  "inspect_case",
  "describe_algorithm",
  "get_experiment",
  "get_study",
  "compare_experiments",
  "inspect_diagnostics",
  "read_candidate_source",
  "search_candidate_source",
  "web_search",
  "web_fetch",
]);

export const WEB_TOOLS = new Set(["web_search", "web_fetch"]);

export function isWebTraceStep(step: TraceIntentLike): boolean {
  if (WEB_TOOLS.has(step.tool)) return true;
  return step.tool === "read_context_artifact" && Boolean(step.result?.value?.untrusted_external_web);
}

export function formatWebSourceLabel(rawUrl: string, fallback = "外部来源"): string {
  const cleaned = rawUrl.trim();
  if (!cleaned) return fallback;
  const arxivMatch = cleaned.match(/arxiv\.org\/(?:abs|html|pdf)\/([0-9]{4}\.[0-9]{4,5}(?:v\d+)?)/i);
  if (arxivMatch) return `arXiv:${arxivMatch[1]}`;
  try {
    const parsed = new URL(cleaned);
    const host = parsed.hostname.replace(/^www\./i, "");
    const parts = parsed.pathname.split("/").filter(Boolean);
    if (host === "github.com" && parts.length >= 2) {
      const tail = parts.length > 3 ? ` · ${parts[parts.length - 1]}` : "";
      return `${parts[0]}/${parts[1]}${tail}`;
    }
    if (host === "raw.githubusercontent.com" && parts.length >= 4) {
      return `${parts[0]}/${parts[1]} · ${parts[parts.length - 1]}`;
    }
    return host || fallback;
  } catch {
    return cleaned || fallback;
  }
}

function formatCompactCharRange(offset: unknown, limit: unknown, nextOffset?: unknown): string {
  const start = typeof offset === "number" && Number.isFinite(offset) ? offset : null;
  const end =
    typeof nextOffset === "number" && Number.isFinite(nextOffset)
      ? nextOffset
      : start != null && typeof limit === "number" && Number.isFinite(limit)
        ? start + limit
        : null;
  if (start == null || end == null || end <= start) return "";
  const fmt = (n: number) => (n >= 1000 ? `${(n / 1000).toFixed(1).replace(/\.0$/, "")}k` : String(n));
  return ` · ${fmt(start)}–${fmt(end)}`;
}

export const LIVE_STATUSES = new Set([
  "running",
  "submitting",
  "prepared",
  "dispatched",
  "inflight_after_cancel",
  "resource_wait",
]);

export const FAILED_STATUSES = new Set([
  "failed",
  "unknown",
  "denied",
  "cancelled",
  "timed_out",
]);

export const PENDING_APPROVAL_STATUSES = new Set([
  "awaiting_user",
  "awaiting_review",
]);

export const FATAL_FINISH_REASONS = new Set([
  "tool_error",
  "runtime_error",
  "model_error",
]);

export type ParsedThinkBlocks = {
  thoughts: string[];
  visibleText: string;
  hasOpenThink: boolean;
};

export type TurnThinkingExtraction = {
  segments: ThinkingSegment[];
  /** Cleaned visible answer prose (with <think> stripped & analysis JSON formatted). */
  visibleAnswer: string;
  /** True when an unclosed <think> block is present during streaming. */
  hasOpenThink: boolean;
};

const ANALYSIS_ACTION_LABELS: Record<string, string> = {
  experiment: "下一实验方案",
  stop: "阶段性研究结论",
  clarify: "待确认研究条件",
};

const INTERRUPTED_REASONS = new Set([
  "cancelled",
  "interrupted",
  "steered",
  "preempted",
  "deadline",
  "context_limit",
]);

type ParseThinkOptions =
  | boolean
  | {
      streaming?: boolean;
      allowUnclosed?: boolean;
    };

type CodeFenceSpan = {
  start: number;
  end: number;
};

/** Locate Markdown fenced code blocks (``` or ~~~) so literal <think> in code stays untouched. */
function findCodeFenceSpans(text: string): CodeFenceSpan[] {
  const spans: CodeFenceSpan[] = [];
  const lineRe = /^ {0,3}(`{3,}|~{3,})/gm;
  let openFence: { markerChar: string; length: number; start: number } | null =
    null;

  let lineStart = 0;
  while (lineStart <= text.length) {
    const nextNewline = text.indexOf("\n", lineStart);
    const lineEnd = nextNewline === -1 ? text.length : nextNewline;
    const line = text.slice(lineStart, lineEnd);

    if (!openFence) {
      lineRe.lastIndex = 0;
      const match = lineRe.exec(line);
      if (match) {
        const fence = match[1];
        const markerChar = fence[0];
        // Backtick info strings cannot contain backticks in CommonMark
        const rest = line.slice(match[0].length);
        if (markerChar === "~" || !rest.includes("`")) {
          openFence = {
            markerChar,
            length: fence.length,
            start: lineStart,
          };
        }
      }
    } else {
      const trimmed = line.replace(/^ {0,3}/, "");
      const closeRe = new RegExp(
        `^${openFence.markerChar}{${openFence.length},}[ \\t]*$`,
      );
      if (closeRe.test(trimmed)) {
        spans.push({ start: openFence.start, end: lineEnd });
        openFence = null;
      }
    }

    if (nextNewline === -1) break;
    lineStart = nextNewline + 1;
  }

  if (openFence) {
    spans.push({ start: openFence.start, end: text.length });
  }
  return spans;
}

function isInsideSpans(index: number, spans: CodeFenceSpan[]): boolean {
  for (const span of spans) {
    if (index < span.start) return false;
    if (index >= span.start && index < span.end) return true;
  }
  return false;
}

/**
 * Parse and strip `<think>...</think>` blocks from assistant text.
 * - Ignores `<think>` inside fenced Markdown code blocks.
 * - Extracts unclosed trailing `<think>...` when `streaming` or `allowUnclosed` is true.
 */
export function parseThinkBlocks(
  text: string,
  options: ParseThinkOptions = false,
): ParsedThinkBlocks {
  if (!text) {
    return { thoughts: [], visibleText: "", hasOpenThink: false };
  }

  const streaming =
    typeof options === "boolean" ? options : Boolean(options.streaming);
  const allowUnclosed =
    typeof options === "boolean"
      ? options
      : (options.allowUnclosed ?? streaming);

  // Fast path: skip scanning if there is no "<think" anywhere
  if (!/<think\s*>/i.test(text)) {
    return { thoughts: [], visibleText: text, hasOpenThink: false };
  }

  const fenceSpans = findCodeFenceSpans(text);
  const tagRe = /<\/?think\s*>/gi;
  const thoughts: string[] = [];
  const visibleParts: string[] = [];

  let cursor = 0;
  let openStart: number | null = null;
  let openContentStart = 0;
  let strippedAny = false;
  let hasOpenThink = false;

  let match: RegExpExecArray | null;
  while ((match = tagRe.exec(text)) !== null) {
    const idx = match.index;
    if (isInsideSpans(idx, fenceSpans)) {
      continue;
    }

    const rawTag = match[0];
    const isClosing = rawTag.startsWith("</");

    if (!isClosing) {
      if (openStart === null) {
        if (idx > cursor) {
          visibleParts.push(text.slice(cursor, idx));
        }
        openStart = idx;
        openContentStart = idx + rawTag.length;
      }
      // Nested <think> while already inside a think block is treated as inner text
    } else if (openStart !== null) {
      const inner = text.slice(openContentStart, idx).trim();
      if (inner) {
        thoughts.push(inner);
      }
      strippedAny = true;
      cursor = idx + rawTag.length;
      openStart = null;
    }
  }

  if (openStart !== null) {
    if (allowUnclosed) {
      const inner = text.slice(openContentStart).trim();
      if (inner) {
        thoughts.push(inner);
      }
      hasOpenThink = true;
      strippedAny = true;
      cursor = text.length;
    } else {
      // Unclosed stray tag when not streaming: restore original text from openStart onward
      visibleParts.push(text.slice(openStart));
      cursor = text.length;
    }
  } else if (cursor < text.length) {
    visibleParts.push(text.slice(cursor));
  }

  if (!strippedAny) {
    return { thoughts: [], visibleText: text, hasOpenThink: false };
  }

  const visibleText = visibleParts
    .join("")
    .replace(/\r\n/g, "\n")
    .replace(/\n{3,}/g, "\n\n")
    .trim();

  return { thoughts, visibleText, hasOpenThink };
}

/** Convenience wrapper returning only the cleaned visible answer text. */
export function stripThinkBlocks(text: string, streaming = false): string {
  return parseThinkBlocks(text, streaming).visibleText;
}

type ParsedAnalysis = {
  formattedAnswer: string;
  thinkingSummary: string;
};

function parseAnalysisDecision(text: string): ParsedAnalysis | null {
  const trimmed = text.trim();
  if (!trimmed.startsWith("{") || !trimmed.endsWith("}")) return null;

  try {
    const parsed = JSON.parse(trimmed);
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      return null;
    }
    const decision = parsed as Record<string, unknown>;
    const hasKnownField =
      typeof decision.action === "string" ||
      typeof decision.rationale === "string" ||
      typeof decision.hypothesis === "string" ||
      Array.isArray(decision.expected_observations);
    if (!hasKnownField) return null;

    const action = typeof decision.action === "string" ? decision.action : "";
    const label = ANALYSIS_ACTION_LABELS[action] ?? "研究分析";
    const rationale =
      typeof decision.rationale === "string" ? decision.rationale.trim() : "";
    const hypothesis =
      typeof decision.hypothesis === "string" ? decision.hypothesis.trim() : "";
    const observations = Array.isArray(decision.expected_observations)
      ? decision.expected_observations
          .filter((item): item is string => typeof item === "string")
          .map((item) => item.trim())
          .filter(Boolean)
      : [];

    const answerParts: string[] = [`### ${label}`];
    if (rationale) answerParts.push(rationale);
    if (hypothesis) answerParts.push(`**核心假设**：${hypothesis}`);
    if (observations.length) {
      answerParts.push(
        "**预期观测现象**：\n" +
          observations.map((item) => `- ${item}`).join("\n"),
      );
    }

    const summaryParts: string[] = [];
    if (hypothesis) summaryParts.push(`核心假设：${hypothesis}`);
    if (rationale) summaryParts.push(`分析依据：${rationale}`);
    if (observations.length) {
      summaryParts.push(
        "预期观测：\n" + observations.map((item) => `· ${item}`).join("\n"),
      );
    }

    return {
      formattedAnswer: answerParts.join("\n\n"),
      thinkingSummary: summaryParts.join("\n\n"),
    };
  } catch {
    return null;
  }
}

/**
 * Format an analysis-origin turn JSON answer into readable Markdown while preserving
 * non-JSON text untouched (drop-in replacement for Conversation.tsx `answerText`).
 */
export function formatAnalysisAnswer(
  turn: Pick<ThinkingTurnLike, "origin">,
  text: string | undefined,
): string {
  if (!text) return "";
  if (turn.origin !== "analysis") return text;
  const parsed = parseAnalysisDecision(text);
  return parsed ? parsed.formattedAnswer : text;
}

/**
 * Extract all visible thinking/reasoning segments and the cleaned visible answer
 * for a single Turn strictly from existing backend snapshot rows & turn fields.
 */
export function extractTurnThinking(
  turn: ThinkingTurnLike,
  rows: ThinkingMessageRowLike[],
): TurnThinkingExtraction {
  const segments: ThinkingSegment[] = [];
  const isStreaming = !turn.finish_reason;
  const allowUnclosed =
    isStreaming || INTERRUPTED_REASONS.has(turn.finish_reason ?? "");

  // 1. Intermediate assistant messages that accompany tool_calls
  let intermediateIndex = 0;
  for (const row of rows) {
    const msg = row?.message;
    if (!msg || msg.role !== "assistant") continue;
    const toolCalls = Array.isArray(msg.tool_calls) ? msg.tool_calls : [];
    if (toolCalls.length === 0) continue;

    const rawText = typeof msg.text === "string" ? msg.text : "";
    if (!rawText.trim()) continue;

    const tools = toolCalls
      .map((tc) => (typeof tc?.name === "string" ? tc.name.trim() : ""))
      .filter(Boolean);

    const parsed = parseThinkBlocks(rawText, {
      streaming: false,
      allowUnclosed: true,
    });

    for (const thought of parsed.thoughts) {
      segments.push({
        id: `${turn.turn_id}-inter-think-${intermediateIndex++}`,
        kind: "think_tag",
        label: "内部思考",
        text: thought,
        tools: tools.length ? tools : undefined,
      });
    }

    if (parsed.visibleText.trim()) {
      segments.push({
        id: `${turn.turn_id}-inter-${intermediateIndex++}`,
        kind: "intermediate",
        label: "步骤推理",
        text: parsed.visibleText.trim(),
        tools: tools.length ? tools : undefined,
      });
    }
  }

  // 2. Final (or actively streaming) assistant text
  const finalRow = [...rows]
    .reverse()
    .find((row) => {
      const msg = row?.message;
      if (!msg || msg.role !== "assistant") return false;
      const toolCalls = Array.isArray(msg.tool_calls) ? msg.tool_calls : [];
      return toolCalls.length === 0;
    });

  const committedAnswer =
    typeof finalRow?.message?.text === "string"
      ? finalRow.message.text
      : undefined;

  const rawAnswer = turnText(turn, committedAnswer);

  const answerThink = parseThinkBlocks(rawAnswer, {
    streaming: isStreaming,
    allowUnclosed,
  });

  answerThink.thoughts.forEach((thought, index) => {
    const isOpenTail =
      isStreaming &&
      answerThink.hasOpenThink &&
      index === answerThink.thoughts.length - 1;
    segments.push({
      id: `${turn.turn_id}-think-${index}`,
      kind: "think_tag",
      label: isOpenTail ? "正在思考" : "思考记录",
      text: thought,
      streaming: isOpenTail || undefined,
    });
  });

  // 3. Analysis-origin structured JSON hypothesis / rationale
  let visibleAnswer = answerThink.visibleText;
  if (turn.origin === "analysis" && visibleAnswer) {
    const analysis = parseAnalysisDecision(visibleAnswer);
    if (analysis) {
      if (analysis.thinkingSummary) {
        segments.push({
          id: `${turn.turn_id}-analysis`,
          kind: "analysis",
          label: "研究假设与分析依据",
          text: analysis.thinkingSummary,
        });
      }
      visibleAnswer = analysis.formattedAnswer;
    }
  }

  return {
    segments,
    visibleAnswer,
    hasOpenThink: isStreaming && answerThink.hasOpenThink,
  };
}

function formatCompactDuration(seconds: number): string {
  const safe = Math.max(0, seconds);
  if (safe < 60) return `${safe.toFixed(1)}s`;
  return `${Math.floor(safe / 60)}m ${Math.floor(safe % 60)}s`;
}

/** Format a concise single-line Chinese summary for the collapsed ThinkingBlock header. */
export function formatThinkingSummary(
  segments: ThinkingSegment[],
  elapsedSeconds?: number | null,
  streaming = false,
): string {
  if (streaming) {
    return segments.some((s) => s.kind === "intermediate")
      ? "正在推理与规划"
      : "正在思考";
  }

  const count = segments.length;
  const hasElapsed =
    typeof elapsedSeconds === "number" &&
    Number.isFinite(elapsedSeconds) &&
    elapsedSeconds > 0;

  if (hasElapsed) {
    const timeLabel = formatCompactDuration(elapsedSeconds);
    return count > 1
      ? `推理过程 · ${count} 段思路 · 耗时 ${timeLabel}`
      : `思考过程 · 耗时 ${timeLabel}`;
  }

  return count > 1 ? `推理过程 · ${count} 段思路` : "思考过程";
}

export function formatStepTitle(
  step: TraceIntentLike,
  isLive: boolean,
): {
  verb: string;
  subject: string;
  badge?: string;
} {
  const a = step.arguments ?? {};
  const rawPath = String(a.path ?? "");
  const cleanPath =
    rawPath === "." || rawPath === "./" ? "项目根目录" : rawPath;

  switch (step.tool) {
    case "read_file":
      return {
        verb: isLive ? "正在读取" : "读取",
        subject: cleanPath || "文件",
      };
    case "list_files":
      return {
        verb: isLive ? "正在浏览" : "浏览目录",
        subject: cleanPath || "工作区",
      };
    case "search_files":
      return {
        verb: isLive ? "正在搜索" : "搜索",
        subject: String(a.query ?? "代码库"),
      };
    case "edit_file":
      return {
        verb: isLive ? "正在修改" : "修改",
        subject: cleanPath || "文件",
      };
    case "run_command":
    case "ssh_run": {
      const cmd = String(a.command ?? "").trim();
      const shortCmd = cmd.replace(/\s+/g, " ");
      return {
        verb: isLive ? "正在执行" : "执行命令",
        subject: shortCmd,
      };
    }
    case "command_status":
    case "ssh_status":
      return {
        verb: isLive ? "同步命令输出" : "命令回执",
        subject: String(a.job_id ?? "后台命令"),
      };
    case "cancel_command":
    case "ssh_cancel":
      return {
        verb: isLive ? "正在取消命令" : "取消命令",
        subject: String(a.job_id ?? "后台命令"),
      };
    case "discover_tools":
      return {
        verb: isLive ? "正在检索工具" : "检索可用工具",
        subject: String(a.query ?? "能力目录"),
      };
    case "load_tools":
      return {
        verb: isLive ? "正在加载工具" : "加载扩展工具",
        subject:
          Array.isArray(a.names) && a.names.length
            ? a.names.join("、")
            : "工具集",
      };
    case "discover_algorithms":
      return {
        verb: isLive ? "正在检索算法" : "检索算法目录",
        subject: String(a.query ?? a.library_id ?? "反问题算法库"),
      };
    case "list_scientific_capabilities":
      return {
        verb: isLive ? "正在读取科学能力" : "读取科学能力",
        subject: "当前工作环境",
      };
    case "list_datasets":
      return {
        verb: isLive ? "正在列出数据集" : "读取数据集列表",
        subject: "项目数据资产",
      };
    case "describe_catalog_algorithm":
    case "describe_algorithm":
      return {
        verb: isLive ? "正在查阅算法说明" : "查阅算法说明",
        subject: String(a.algorithm_id ?? a.algorithm ?? "算法规格"),
      };
    case "read_context_artifact": {
      const val = step.result?.value;
      const sourceUrl =
        (typeof val?.canonical_url === "string" && val.canonical_url) ||
        (typeof val?.url === "string" && val.url) ||
        "";
      const range = formatCompactCharRange(a.offset, a.limit, val?.next_offset);
      if (sourceUrl) {
        return {
          verb: isLive ? "正在继续读取" : "继续读取",
          subject: `${formatWebSourceLabel(sourceUrl)}${range}`,
        };
      }
      if (typeof val?.title === "string" && val.title.trim()) {
        return {
          verb: isLive ? "正在继续读取" : "继续读取",
          subject: `${val.title.trim()}${range}`,
        };
      }
      const rawId = String(a.artifact_id ?? "").trim();
      const shortId = rawId.startsWith("artifact-") && rawId.length > 17
        ? `#${rawId.slice(9, 17)}`
        : rawId || "制品内容";
      return {
        verb: isLive ? "正在读取切片" : "读取切片",
        subject: `${shortId}${range}`,
      };
    }
    case "read_context_history":
      return {
        verb: isLive ? "正在读取历史记录" : "读取历史记录",
        subject: a.seq != null ? `#${a.seq}` : "上下文历史",
      };
    case "read_attachment":
      return {
        verb: isLive ? "正在读取附件" : "读取附件",
        subject: String(a.attachment_id ?? "附件内容"),
      };
    case "search_experience":
      return {
        verb: isLive ? "正在检索经验记忆" : "检索经验记忆",
        subject: String(a.query ?? "研究经验"),
      };
    case "read_memory":
      return {
        verb: isLive ? "正在读取经验卡" : "读取经验卡",
        subject: String(a.card_id ?? "经验记录"),
      };
    case "read_source":
      return {
        verb: isLive ? "正在查阅科学资料" : "查阅科学资料",
        subject: String(a.source_id ?? "资料原文"),
      };
    case "read_playbook":
      return {
        verb: isLive ? "正在读取研究流程" : "读取研究流程",
        subject: String(a.playbook_id ?? "研究剧本"),
      };
    case "inspect_case":
      return {
        verb: isLive ? "正在检查案例数据" : "检查案例数据",
        subject: String(a.case_id ?? "当前案例"),
      };
    case "get_experiment":
      return {
        verb: isLive ? "正在读取实验记录" : "读取实验记录",
        subject: String(a.run_id ?? "实验运行"),
      };
    case "submit_experiment":
      return {
        verb: isLive ? "正在提交实验" : "提交实验",
        subject: "提交实验",
      };
    case "propose_scientific_workflow":
      return {
        verb: isLive ? "正在生成实验工作流" : "已唤起科学实验工作流",
        subject: `${String(a.spec?.library_id ?? "CT/USCT").toUpperCase()} 实验方案`,
      };
    case "read_workflow":
      return {
        verb: isLive ? "正在读取" : "读取",
        subject: a.view === "configuration" ? "实验配置" : "实验结果",
      };
    case "read_artifact":
      return {
        verb: isLive ? "正在读取实验制品" : "读取实验制品",
        subject: String(a.name ?? a.run_id ?? "运行产物"),
      };
    case "read_session_history":
      return {
        verb: isLive ? "正在读取会话历史" : "读取会话历史",
        subject: "对话记录",
      };
    case "list_capabilities":
      return {
        verb: isLive ? "正在读取能力清单" : "读取能力清单",
        subject: "科学环境",
      };
    case "register_attachment_dataset":
    case "register_project_dataset":
      return {
        verb: isLive ? "正在登记数据集" : "登记数据集",
        subject: String(a.name ?? a.path ?? "数据资产"),
      };
    case "draft_study":
      return {
        verb: isLive ? "正在起草研究方案" : "起草研究方案",
        subject: String(a.study_id ?? "科学实验草案"),
      };
    case "get_study":
      return {
        verb: isLive ? "正在读取研究状态" : "读取研究状态",
        subject: String(a.study_id ?? "当前研究"),
      };
    case "advance_study":
      return {
        verb: isLive ? "正在推进研究" : "推进研究阶段",
        subject: String(a.study_id ?? "当前研究"),
      };
    case "compare_experiments":
      return {
        verb: isLive ? "正在对比实验" : "对比实验指标",
        subject: Array.isArray(a.run_ids)
          ? `${a.run_ids.length} 组运行`
          : "多组运行",
      };
    case "validate_experiment":
      return {
        verb: isLive ? "正在核验实验" : "核验实验结果",
        subject: String(a.run_id ?? "运行记录"),
      };
    case "cancel_experiment":
      return {
        verb: isLive ? "正在取消实验" : "取消实验",
        subject: String(a.run_id ?? "运行任务"),
      };
    case "inspect_diagnostics":
    case "render_diagnostics":
      return {
        verb: isLive ? "正在生成诊断图" : "诊断分析",
        subject: String(a.run_id ?? "重建诊断"),
      };
    case "preview_playbook":
      return {
        verb: isLive ? "正在预览研究剧本" : "预览研究剧本",
        subject: String(a.playbook_id ?? "研究流程"),
      };
    case "execute_playbook":
      return {
        verb: isLive ? "正在执行研究剧本" : "执行研究剧本",
        subject: String(a.playbook_id ?? "研究流程"),
      };
    case "request_clarification":
      return {
        verb: isLive ? "正在请求确认" : "请求确认研究条件",
        subject: "待补充信息",
      };
    case "create_candidate":
    case "read_candidate_source":
    case "search_candidate_source":
    case "edit_candidate_source":
    case "patch_candidate_source":
    case "validate_candidate":
    case "freeze_candidate":
      return {
        verb:
          step.tool === "create_candidate"
            ? isLive
              ? "正在创建候选方案"
              : "创建候选方案"
            : step.tool === "read_candidate_source"
              ? isLive
                ? "正在读取候选源码"
                : "读取候选源码"
              : step.tool === "search_candidate_source"
                ? isLive
                  ? "正在搜索候选源码"
                  : "搜索候选源码"
                : step.tool === "validate_candidate"
                  ? isLive
                    ? "正在校验候选方案"
                    : "校验候选方案"
                  : step.tool === "freeze_candidate"
                    ? isLive
                      ? "正在冻结候选版本"
                      : "冻结候选版本"
                    : isLive
                      ? "正在修改候选源码"
                      : "修改候选源码",
        subject: String(a.path ?? a.query ?? a.candidate_id ?? "候选算法"),
      };
    case "read_evidence":
      return { verb: isLive ? "正在查阅" : "查阅", subject: "来源记录" };
    case "web_search":
      return {
        verb: isLive ? "正在检索文献" : "检索文献",
        subject: String(a.query ?? "公开资料"),
      };
    case "web_fetch": {
      const label = formatWebSourceLabel(String(a.url ?? ""), "外部来源");
      const focus = typeof a.focus === "string" && a.focus.trim() ? ` · ${a.focus.trim()}` : "";
      return {
        verb: isLive ? "正在读取来源" : "读取来源",
        subject: `${label}${focus}`,
      };
    }
    case "propose_followup":
      return {
        verb: isLive ? "正在整理" : "已整理",
        subject: "下一步实验建议",
      };
    default:
      return {
        verb: isLive ? "正在调用" : "调用",
        subject: step.tool.replaceAll("_", " "),
      };
  }
}

/**
 * Correlate intermediate assistant reasoning directly to the first matching tool step
 * (`call_id` -> `group_id` -> sequential tool-name fallback), while collecting
 * unpaired `<think>` blocks and `analysis` rationales into `standaloneThoughts`.
 */
export function correlateTurnThoughts(
  turn: ThinkingTurnLike,
  rows: ThinkingMessageRowLike[],
  steps: TraceIntentLike[],
): CorrelatedTurnThoughts {
  const stepThoughts: Record<string, string> = {};
  const standaloneThoughts: ThinkingSegment[] = [];
  const isStreaming = !turn.finish_reason;
  const allowUnclosed =
    isStreaming || INTERRUPTED_REASONS.has(turn.finish_reason ?? "");

  const claimedStepIds = new Set<string>();
  let fallbackCursor = 0;
  let intermediateIndex = 0;

  const matchFirstStep = (
    row: ThinkingMessageRowLike,
    toolCalls: ThinkingToolCallLike[],
  ): string | null => {
    if (steps.length === 0) return null;

    // 1. Match by call_id in tool_calls[].id
    const callIds = toolCalls
      .map((tc) => (typeof tc?.id === "string" ? tc.id.trim() : ""))
      .filter(Boolean);
    if (callIds.length > 0) {
      const callIdSet = new Set(callIds);
      let firstIdx = -1;
      for (let i = 0; i < steps.length; i++) {
        const cid = steps[i].call_id;
        if (cid && callIdSet.has(cid)) {
          if (firstIdx === -1) firstIdx = i;
          claimedStepIds.add(steps[i].intent_id);
        }
      }
      if (firstIdx !== -1) {
        fallbackCursor = Math.max(fallbackCursor, firstIdx + 1);
        return steps[firstIdx].intent_id;
      }
    }

    // 2. Match by group_id
    const rowGroupId =
      typeof row.group_id === "string" ? row.group_id.trim() : "";
    if (rowGroupId) {
      let firstIdx = -1;
      for (let i = 0; i < steps.length; i++) {
        if (steps[i].group_id !== rowGroupId) continue;
        if (firstIdx === -1 && !claimedStepIds.has(steps[i].intent_id)) {
          firstIdx = i;
        }
        claimedStepIds.add(steps[i].intent_id);
      }
      if (firstIdx === -1) {
        firstIdx = steps.findIndex((s) => s.group_id === rowGroupId);
      }
      if (firstIdx !== -1) {
        fallbackCursor = Math.max(fallbackCursor, firstIdx + 1);
        return steps[firstIdx].intent_id;
      }
    }

    // 3. Sequential tool-name fallback (for mock data omitting call_id/group_id)
    const toolNames = toolCalls
      .map((tc) => (typeof tc?.name === "string" ? tc.name.trim() : ""))
      .filter(Boolean);
    if (toolNames.length === 0) return null;

    const toolNameSet = new Set(toolNames);
    let matchedIdx = -1;
    for (let i = fallbackCursor; i < steps.length; i++) {
      if (!claimedStepIds.has(steps[i].intent_id) && steps[i].tool === toolNames[0]) {
        matchedIdx = i;
        break;
      }
    }
    if (matchedIdx === -1) {
      for (let i = fallbackCursor; i < steps.length; i++) {
        if (!claimedStepIds.has(steps[i].intent_id) && toolNameSet.has(steps[i].tool)) {
          matchedIdx = i;
          break;
        }
      }
    }
    if (matchedIdx === -1) {
      for (let i = 0; i < steps.length; i++) {
        if (!claimedStepIds.has(steps[i].intent_id) && toolNameSet.has(steps[i].tool)) {
          matchedIdx = i;
          break;
        }
      }
    }

    if (matchedIdx === -1) return null;

    claimedStepIds.add(steps[matchedIdx].intent_id);
    let advance = matchedIdx + 1;
    for (let k = 1; k < toolNames.length && advance < steps.length; k++) {
      if (
        !claimedStepIds.has(steps[advance].intent_id) &&
        steps[advance].tool === toolNames[k]
      ) {
        claimedStepIds.add(steps[advance].intent_id);
        advance += 1;
      } else {
        break;
      }
    }
    fallbackCursor = Math.max(fallbackCursor, advance);
    return steps[matchedIdx].intent_id;
  };

  // 1. Intermediate assistant messages accompanying tool_calls
  for (const row of rows) {
    const msg = row?.message;
    if (!msg || msg.role !== "assistant") continue;
    const toolCalls = Array.isArray(msg.tool_calls) ? msg.tool_calls : [];
    if (toolCalls.length === 0) continue;

    // Advance matching cursor even for empty-text tool batches so later fallback rows align.
    const matchedStepId = matchFirstStep(row, toolCalls);

    const rawText = typeof msg.text === "string" ? msg.text : "";
    if (!rawText.trim()) continue;

    const parsed = parseThinkBlocks(rawText, {
      streaming: false,
      allowUnclosed: true,
    });

    for (const thought of parsed.thoughts) {
      standaloneThoughts.push({
        id: `${turn.turn_id}-inter-think-${intermediateIndex++}`,
        kind: "think_tag",
        label: "内部思考",
        text: thought,
        beforeStepId: matchedStepId ?? undefined,
      });
    }

    const cleaned = parsed.visibleText.trim();
    if (cleaned) {
      if (matchedStepId) {
        stepThoughts[matchedStepId] = stepThoughts[matchedStepId]
          ? `${stepThoughts[matchedStepId]}\n\n${cleaned}`
          : cleaned;
      } else {
        standaloneThoughts.push({
          id: `${turn.turn_id}-inter-${intermediateIndex++}`,
          kind: "intermediate",
          label: "步骤推理",
          text: cleaned,
        });
      }
    }
  }

  // 2. Final (or actively streaming) assistant prose & <think> blocks
  const lastAssistantRow = [...rows]
    .reverse()
    .find((row) => row?.message?.role === "assistant");
  const finalRow = [...rows]
    .reverse()
    .find((row) => {
      const msg = row?.message;
      if (!msg || msg.role !== "assistant") return false;
      const toolCalls = Array.isArray(msg.tool_calls) ? msg.tool_calls : [];
      return toolCalls.length === 0;
    });

  const committedAnswer =
    typeof finalRow?.message?.text === "string"
      ? finalRow.message.text
      : undefined;

  const lastAssistantHasTools =
    Array.isArray(lastAssistantRow?.message?.tool_calls) &&
    lastAssistantRow.message.tool_calls.length > 0;
  const staleIntermediatePartial =
    isStreaming &&
    lastAssistantHasTools &&
    Boolean(turn.partial_text) &&
    turn.partial_text === (lastAssistantRow?.message?.text ?? "");

  const rawAnswer = staleIntermediatePartial ? "" : turnText(turn, committedAnswer);

  const answerThink = parseThinkBlocks(rawAnswer, {
    streaming: isStreaming,
    allowUnclosed,
  });

  answerThink.thoughts.forEach((thought, index) => {
    const isOpenTail =
      isStreaming &&
      answerThink.hasOpenThink &&
      index === answerThink.thoughts.length - 1;
    standaloneThoughts.push({
      id: `${turn.turn_id}-think-${index}`,
      kind: "think_tag",
      label: isOpenTail ? "正在思考" : "思考记录",
      text: thought,
      streaming: isOpenTail || undefined,
    });
  });

  // 3. Analysis-origin structured JSON hypothesis / rationale
  let visibleAnswer = answerThink.visibleText;
  if (turn.origin === "analysis" && visibleAnswer) {
    const analysis = parseAnalysisDecision(visibleAnswer);
    if (analysis) {
      if (analysis.thinkingSummary) {
        standaloneThoughts.push({
          id: `${turn.turn_id}-analysis`,
          kind: "analysis",
          label: "研究假设与分析依据",
          text: analysis.thinkingSummary,
        });
      }
      visibleAnswer = analysis.formattedAnswer;
    }
  }

  return {
    stepThoughts,
    standaloneThoughts,
    visibleAnswer,
    hasOpenThink: isStreaming && answerThink.hasOpenThink,
  };
}

/**
 * Determine whether the unified trace bar should auto-expand without user interaction.
 * Expands ONLY when user approval is pending OR a fatal / non-read-only failure occurred.
 * Speculative read-only exploration misses (e.g. `list_files` -> FileNotFoundError) stay calm & collapsed.
 */
export function shouldAutoExpandTrace(
  turn: ThinkingTurnLike,
  steps: TraceIntentLike[],
  snapshot?: TraceSnapshotLike | null,
): boolean {
  if (turn.finish_reason === "waiting_approval") {
    return true;
  }

  const approvals = snapshot?.approvals ?? [];
  if (approvals.length > 0 && steps.length > 0) {
    const stepIds = new Set(steps.map((s) => s.intent_id));
    if (
      approvals.some(
        (approval) =>
          stepIds.has(approval.intent_id) &&
          PENDING_APPROVAL_STATUSES.has(approval.status),
      )
    ) {
      return true;
    }
  }

  if (turn.finish_reason && FATAL_FINISH_REASONS.has(turn.finish_reason)) {
    return true;
  }

  const commands = snapshot?.inspector?.commands ?? [];
  for (const step of steps) {
    if (READ_ONLY_TOOLS.has(step.tool)) continue;
    const receipt = commands.find((cmd) => cmd.intent_id === step.intent_id);
    const effectiveStatus = receipt?.status ?? step.status;
    if (FAILED_STATUSES.has(effectiveStatus)) {
      return true;
    }
  }

  return false;
}

const TRACE_FINISH_LABELS: Record<string, string> = {
  waiting_approval: "等待权限确认",
  waiting_for_configuration: "等待配置实验",
  waiting_for_experiment: "等待实验",
  waiting_for_command: "等待命令",
  waiting_for_ssh: "等待远程命令",
  needs_input: "等待确认",
  tool_error: "工具执行失败",
  runtime_error: "运行环境异常",
  model_error: "请求失败",
  budget_exhausted: "达到运行上限",
  context_limit: "上下文需压缩",
  step_limit: "达到本轮步数上限",
  cancelled: "已停止",
  interrupted: "已中断",
  deadline: "执行超时",
};

function compactInlineSubject(raw: string, maxLen = 44): string {
  const cleaned = raw.trim().replace(/^\.\//, "");
  if (!cleaned) return "";
  if (cleaned.length <= maxLen) return cleaned;
  const parts = cleaned.split("/");
  if (parts.length > 1) {
    const tail = parts.slice(-2).join("/");
    if (tail.length <= maxLen - 2) return `…/${tail}`;
  }
  return cleaned.slice(0, maxLen - 1) + "…";
}

function formatLiveStepSummary(
  step: TraceIntentLike,
  hostInfo?: TraceHostInfoLike,
): string {
  const a = step.arguments ?? {};
  const rawPath = String(a.path ?? "").trim();
  const pathSubject =
    rawPath === "." || rawPath === "./"
      ? "项目根目录"
      : compactInlineSubject(rawPath);

  switch (step.tool) {
    case "discover_algorithms":
      return "正在检索算法目录";
    case "discover_tools":
      return "正在检索可用工具";
    case "load_tools":
      return "正在加载扩展工具";
    case "list_scientific_capabilities":
    case "list_capabilities":
      return "正在读取科学能力";
    case "list_datasets":
      return "正在读取数据集列表";
    case "read_file":
      return pathSubject ? `正在读取 ${pathSubject}` : "正在读取文件";
    case "edit_file":
      return pathSubject ? `正在修改 ${pathSubject}` : "正在修改文件";
    case "list_files":
      return pathSubject ? `正在浏览 ${pathSubject}` : "正在浏览工作区";
    case "search_files": {
      const query = compactInlineSubject(String(a.query ?? ""), 28);
      return query ? `正在搜索 ${query}` : "正在搜索代码库";
    }
    case "run_command":
      return hostInfo?.isRemote ? "正在远程执行命令" : "正在执行命令";
    case "ssh_run":
      return "正在远程执行命令";
    case "command_status":
    case "ssh_status":
      return "正在同步命令输出";
    case "cancel_command":
    case "ssh_cancel":
      return "正在取消命令";
    case "describe_catalog_algorithm":
    case "describe_algorithm": {
      const algo = compactInlineSubject(
        String(a.algorithm_id ?? a.algorithm ?? ""),
        32,
      );
      return algo ? `正在查阅 ${algo}` : "正在查阅算法说明";
    }
    case "propose_scientific_workflow":
      return "正在生成实验方案";
    case "submit_experiment":
      return "正在提交实验";
    case "read_workflow":
      return a.view === "configuration"
        ? "正在读取实验配置"
        : "正在读取实验结果";
    case "read_artifact":
      return "正在读取实验制品";
    case "read_evidence":
      return "正在查阅来源记录";
    case "inspect_case":
      return "正在检查案例数据";
    case "get_experiment":
    case "get_study":
      return "正在读取实验状态";
    case "draft_study":
      return "正在起草研究方案";
    case "advance_study":
      return "正在推进研究阶段";
    case "compare_experiments":
      return "正在对比实验指标";
    case "validate_experiment":
      return "正在核验实验结果";
    case "cancel_experiment":
      return "正在取消实验";
    case "inspect_diagnostics":
    case "render_diagnostics":
      return "正在生成诊断图";
    case "request_clarification":
      return "正在整理确认项";
    case "propose_followup":
      return "正在整理后续建议";
    case "search_experience":
      return "正在检索经验记忆";
    case "read_memory":
      return "正在读取经验卡";
    case "read_source":
      return "正在查阅科学资料";
    case "read_playbook":
    case "preview_playbook":
    case "execute_playbook":
      return "正在处理研究流程";
    case "read_attachment":
      return "正在读取附件";
    case "read_context_artifact": {
      const val = step.result?.value;
      const sourceUrl =
        (typeof val?.canonical_url === "string" && val.canonical_url) ||
        (typeof val?.url === "string" && val.url) ||
        "";
      return sourceUrl ? `正在继续读取 ${formatWebSourceLabel(sourceUrl)}` : "正在读取上下文记录";
    }
    case "read_context_history":
    case "read_session_history":
      return "正在读取上下文记录";
    case "web_search": {
      const q = compactInlineSubject(String(a.query ?? ""), 28);
      return q ? `正在检索文献 ${q}` : "正在检索公开文献";
    }
    case "web_fetch": {
      const target = compactInlineSubject(formatWebSourceLabel(String(a.url ?? ""), ""), 32);
      return target ? `正在读取 ${target}` : "正在读取外部来源";
    }
    case "register_attachment_dataset":
    case "register_project_dataset":
      return "正在登记数据集";
    default: {
      const { verb, subject } = formatStepTitle(step, true);
      const compact = compactInlineSubject(subject, 30);
      if (!compact || compact === verb) return verb;
      return `${verb} ${compact}`;
    }
  }
}

/**
 * Format the single-line summary label for the unified collapsed/expanded trace disclosure bar.
 */
export function formatUnifiedTraceSummary(
  turn: ThinkingTurnLike,
  steps: TraceIntentLike[],
  standaloneThoughts: ThinkingSegment[] = [],
  activeStep?: TraceIntentLike | null,
  hostInfo?: TraceHostInfoLike,
): string {
  if (!turn.finish_reason) {
    const liveStep =
      activeStep ??
      [...steps].reverse().find((step) => LIVE_STATUSES.has(step.status)) ??
      null;
    const base = liveStep
      ? formatLiveStepSummary(liveStep, hostInfo)
      : "正在思考";
    return steps.length > 1 ? `${base} · ${steps.length} 步` : base;
  }

  if (turn.finish_reason === "completed") {
    if (steps.length > 0) {
      const webSteps = steps.filter(isWebTraceStep);
      if (webSteps.length > 0) {
        const fetchedKeys = new Set<string>();
        for (const step of webSteps) {
          if (step.tool !== "web_fetch") continue;
          const url =
            (typeof step.result?.value?.canonical_url === "string" && step.result.value.canonical_url) ||
            (typeof step.result?.value?.url === "string" && step.result.value.url) ||
            (typeof step.arguments?.url === "string" ? step.arguments.url : "");
          const key = webSourceKey(url);
          if (key) fetchedKeys.add(key);
        }
        const onlyWeb = webSteps.length === steps.length;
        if (fetchedKeys.size > 0) {
          return onlyWeb
            ? `已检索并核对 ${fetchedKeys.size} 处来源`
            : `已核对 ${fetchedKeys.size} 处来源 · 共 ${steps.length} 步`;
        }
        return onlyWeb ? `已检索公开文献 · ${steps.length} 步` : `已完成 ${steps.length} 个步骤`;
      }
      return `已完成 ${steps.length} 个步骤`;
    }
    if (standaloneThoughts.length > 0) return "已记录思路";
    return "已完成";
  }

  return TRACE_FINISH_LABELS[turn.finish_reason] ?? turn.finish_reason;
}
