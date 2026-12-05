import { useEffect, useRef, useState } from "react";
import {
  Brain,
  ChevronRight,
  Compass,
  CornerDownRight,
  Sparkles,
} from "lucide-react";
import { duration, type Turn } from "../../lib/api";
import Disclosure from "../../components/ui/Disclosure";
import {
  formatThinkingSummary,
  type ThinkingSegment,
} from "./thinkingUtils";

export type ThinkingBlockProps = {
  sessionId: string;
  turn: Turn;
  segments: ThinkingSegment[];
  /** True while the turn is actively streaming/running. Defaults to `!turn.finish_reason`. */
  streaming?: boolean;
  /** Optional explicit elapsed seconds override. */
  elapsedSeconds?: number | null;
};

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
    // Ignore storage quota / privacy mode errors
  }
}

function segmentIcon(kind: ThinkingSegment["kind"]) {
  if (kind === "analysis") return <Compass size={12} aria-hidden="true" />;
  if (kind === "intermediate") {
    return <CornerDownRight size={12} aria-hidden="true" />;
  }
  return <Sparkles size={12} aria-hidden="true" />;
}

export default function ThinkingBlock({
  sessionId,
  turn,
  segments,
  streaming,
  elapsedSeconds,
}: ThinkingBlockProps) {
  const isStreaming = streaming ?? !turn.finish_reason;
  const storageKey = `cira.think.${sessionId}.${turn.turn_id}`;

  const [manual, setManual] = useState<boolean | undefined>(() =>
    readStoredToggle(storageKey),
  );
  const [now, setNow] = useState(() => Date.now());
  const bodyRef = useRef<HTMLDivElement>(null);
  const bodyPinnedRef = useRef(true);

  useEffect(() => {
    setManual(readStoredToggle(storageKey));
  }, [storageKey]);

  useEffect(() => {
    if (!isStreaming || turn.ended) return;
    const timer = setInterval(() => setNow(Date.now()), 400);
    return () => clearInterval(timer);
  }, [isStreaming, turn.ended]);

  const expanded = manual ?? isStreaming;

  // Keep streaming thinking viewport pinned to bottom unless user scrolls up inside it
  const lastSegmentText = segments.at(-1)?.text ?? "";
  useEffect(() => {
    if (!isStreaming || !expanded || !bodyPinnedRef.current) return;
    const el = bodyRef.current;
    if (!el) return;
    const raf = requestAnimationFrame(() => {
      if (bodyPinnedRef.current && el.isConnected) {
        el.scrollTop = el.scrollHeight;
      }
    });
    return () => cancelAnimationFrame(raf);
  }, [isStreaming, expanded, segments.length, lastSegmentText]);

  if (!segments.length) return null;

  const computedElapsed =
    elapsedSeconds !== undefined
      ? elapsedSeconds
      : turn.ended
        ? (turn.active_seconds ?? Math.max(0, turn.ended - turn.started))
        : Math.max(0, now / 1000 - turn.started - (turn.wait_seconds ?? 0));

  const summaryLabel = formatThinkingSummary(
    segments,
    isStreaming ? null : computedElapsed,
    isStreaming,
  );

  const handleOpenChange = (next: boolean) => {
    setManual(next);
    writeStoredToggle(storageKey, next);
  };

  return (
    <Disclosure
      id={`thinking-${turn.turn_id}`}
      open={expanded}
      onOpenChange={handleOpenChange}
      className={`thinking-block${isStreaming ? " is-streaming" : ""}`}
      panelClassName="thinking-panel"
      panelRole="region"
      trigger={({ open, buttonProps }) => (
        <button
          {...buttonProps}
          className="thinking-trigger"
          title={open ? "收起思考过程" : "展开思考过程"}
        >
          <span className="thinking-icon" aria-hidden="true">
            <Brain
              size={14}
              className={isStreaming ? "pulse-icon" : undefined}
            />
          </span>
          <span
            className={
              isStreaming
                ? "thinking-title shimmer-text"
                : "thinking-title"
            }
          >
            {summaryLabel}
          </span>
          {isStreaming && computedElapsed != null && computedElapsed > 0 && (
            <span className="meta thinking-elapsed">
              · {duration(computedElapsed)}
            </span>
          )}
          <ChevronRight
            size={13}
            aria-hidden="true"
            className={`ui-disclosure-chevron thinking-chevron${open ? " is-open" : ""}`}
          />
        </button>
      )}
    >
      <div
        ref={bodyRef}
        className={`thinking-body${isStreaming ? " is-streaming" : ""}`}
        onScroll={() => {
          const el = bodyRef.current;
          if (!el) return;
          bodyPinnedRef.current =
            el.scrollHeight - el.scrollTop - el.clientHeight < 20;
        }}
      >
        {segments.map((segment) => {
          const showMeta =
            segments.length > 1 ||
            segment.kind === "analysis" ||
            Boolean(segment.tools?.length);
          return (
            <div
              key={segment.id}
              className={`thinking-segment is-${segment.kind}`}
            >
              {showMeta && (
                <div className="thinking-segment-meta">
                  {segmentIcon(segment.kind)}
                  <span>{segment.label}</span>
                  {segment.tools && segment.tools.length > 0 && (
                    <span className="thinking-segment-tools">
                      {segment.tools.map((tool, index) => (
                        <code key={`${tool}-${index}`}>{tool}</code>
                      ))}
                    </span>
                  )}
                </div>
              )}
              <div className="thinking-segment-text">{segment.text}</div>
            </div>
          );
        })}
      </div>
    </Disclosure>
  );
}
