import { useCallback, useEffect, useRef, useState, type RefObject } from "react";
import {
  createAutoScrollTracker,
  DEFAULT_PIN_THRESHOLD_PX,
  isUpwardScrollKey,
  type AutoScrollState,
  type ScrollMetrics,
} from "./smartAutoScrollState.ts";
import { useReducedMotion } from "./useReducedMotion.ts";

export * from "./smartAutoScrollState.ts";

export type UseSmartAutoScrollOptions = {
  /** Session identifier; changing it resets pin state and scrolls cleanly to the latest entry. */
  sessionKey?: string | null;
  /** Optional external ref to the scrolling viewport (e.g. `.conversation-scroll`). */
  containerRef?: RefObject<HTMLElement | null>;
  /** Optional external ref to the content container observed by ResizeObserver (e.g. `.document-flow`). */
  contentRef?: RefObject<HTMLElement | null>;
  /** Distance from the bottom (px) still considered pinned. Defaults to 28px. */
  threshold?: number;
  /** Distance from the bottom (px) required before showing "回到最新". Defaults to `threshold`. */
  showLatestThreshold?: number;
  /** Allows temporarily disabling auto-follow without losing current pin state. */
  enabled?: boolean;
};

export type UseSmartAutoScrollResult = {
  /** Whether the viewport is currently pinned to the bottom for streaming updates. */
  isPinned: boolean;
  /** Whether the floating "回到最新" control should be visible. */
  showLatest: boolean;
  /** Re-pins and scrolls to the bottom, respecting `prefers-reduced-motion`. */
  scrollToLatest: (options?: { instant?: boolean }) => void;
  /** Explicitly unpins auto-follow (e.g. before programmatic navigation to an earlier step/card). */
  unpin: () => void;
  /** Scroll event handler (safe to pass to JSX `onScroll` or rely on the attached listener). */
  handleScroll: () => void;
  /** Callback ref for attaching the scroll container directly in JSX. */
  bindContainer: (node: HTMLElement | null) => void;
  /** Callback ref for attaching the ResizeObserver content element directly in JSX. */
  bindContent: (node: HTMLElement | null) => void;
  /** Runs a task (such as prepending older messages) while preserving visual scroll offset. */
  preserveScrollDuring: <T>(task: () => Promise<T> | T) => Promise<T>;
};

function readScrollMetrics(element: HTMLElement): ScrollMetrics {
  return {
    scrollTop: element.scrollTop,
    scrollHeight: element.scrollHeight,
    clientHeight: element.clientHeight,
  };
}

function isEditableTarget(target: EventTarget | null): boolean {
  if (!target || typeof HTMLElement === "undefined" || !(target instanceof HTMLElement)) {
    return false;
  }
  const tag = target.tagName;
  return (
    tag === "INPUT" ||
    tag === "TEXTAREA" ||
    tag === "SELECT" ||
    target.isContentEditable
  );
}

/**
 * Sticky auto-scroll hook for streaming conversations.
 *
 * - Tracks explicit user scroll-away gestures (`wheel` up, `pointerdown`, `touchstart`,
 *   `ArrowUp` / `PageUp` / `Home`) vs programmatic scroll updates.
 * - Uses `ResizeObserver` + a single deduplicated `requestAnimationFrame` direct `scrollTop`
 *   update (no `scrollIntoView` jitter) while pinned.
 * - Never hijacks the scrollbar once the user scrolls away; re-pins only when the user
 *   returns within `threshold` px of the bottom or invokes `scrollToLatest()`.
 */
export function useSmartAutoScroll(
  options: UseSmartAutoScrollOptions = {},
): UseSmartAutoScrollResult {
  const {
    sessionKey = null,
    containerRef,
    contentRef,
    threshold = DEFAULT_PIN_THRESHOLD_PX,
    showLatestThreshold,
    enabled = true,
  } = options;

  const reducedMotion = useReducedMotion();
  const reducedMotionRef = useRef(reducedMotion);
  reducedMotionRef.current = reducedMotion;

  const enabledRef = useRef(enabled);
  enabledRef.current = enabled;

  const [containerNode, setContainerNode] = useState<HTMLElement | null>(null);
  const [contentNode, setContentNode] = useState<HTMLElement | null>(null);
  const internalContainerRef = useRef<HTMLElement | null>(null);
  const internalContentRef = useRef<HTMLElement | null>(null);

  const trackerRef = useRef(createAutoScrollTracker({ threshold, showLatestThreshold }));
  const [isPinned, setIsPinned] = useState(true);
  const [showLatest, setShowLatest] = useState(false);

  const followRafRef = useRef<number | null>(null);
  const settleRafRef = useRef<number | null>(null);
  const smoothTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const lastSessionKeyRef = useRef<string | null | undefined>(sessionKey);

  const syncUiState = useCallback((state: AutoScrollState) => {
    setIsPinned((prev) => (prev === state.pinned ? prev : state.pinned));
    setShowLatest((prev) => (prev === state.showLatest ? prev : state.showLatest));
  }, []);

  const getContainer = useCallback((): HTMLElement | null => {
    return internalContainerRef.current ?? containerRef?.current ?? null;
  }, [containerRef]);

  const clearPendingFrames = useCallback(() => {
    if (followRafRef.current !== null && typeof cancelAnimationFrame === "function") {
      cancelAnimationFrame(followRafRef.current);
    }
    followRafRef.current = null;
    if (settleRafRef.current !== null && typeof cancelAnimationFrame === "function") {
      cancelAnimationFrame(settleRafRef.current);
    }
    settleRafRef.current = null;
    if (smoothTimerRef.current !== null) {
      clearTimeout(smoothTimerRef.current);
      smoothTimerRef.current = null;
    }
  }, []);

  const scheduleProgrammaticSettle = useCallback(() => {
    if (settleRafRef.current !== null && typeof cancelAnimationFrame === "function") {
      cancelAnimationFrame(settleRafRef.current);
    }
    if (typeof requestAnimationFrame !== "function") {
      trackerRef.current.endProgrammaticScroll();
      return;
    }
    settleRafRef.current = requestAnimationFrame(() => {
      settleRafRef.current = null;
      trackerRef.current.endProgrammaticScroll();
    });
  }, []);

  const scheduleAutoFollow = useCallback(() => {
    if (!enabledRef.current) return;
    if (followRafRef.current !== null) return;

    const runFollow = () => {
      followRafRef.current = null;
      if (!enabledRef.current) return;
      const container = getContainer();
      if (!container || !container.isConnected) return;

      const metrics = readScrollMetrics(container);
      const { state, shouldScrollToBottom } =
        trackerRef.current.handleContentResize(metrics);
      syncUiState(state);

      if (!shouldScrollToBottom) return;

      const targetTop = Math.max(0, container.scrollHeight - container.clientHeight);
      if (Math.abs(targetTop - container.scrollTop) <= 0.5) return;

      trackerRef.current.beginProgrammaticScroll("auto-follow");
      container.scrollTop = targetTop;
      scheduleProgrammaticSettle();
    };

    if (typeof requestAnimationFrame === "function") {
      followRafRef.current = requestAnimationFrame(runFollow);
    } else {
      runFollow();
    }
  }, [getContainer, scheduleProgrammaticSettle, syncUiState]);

  const handleScroll = useCallback(() => {
    const container = getContainer();
    if (!container) return;
    const next = trackerRef.current.handleScroll(readScrollMetrics(container));
    syncUiState(next);
  }, [getContainer, syncUiState]);

  const scrollToLatest = useCallback(
    (scrollOptions?: { instant?: boolean }) => {
      clearPendingFrames();
      const next = trackerRef.current.scrollToLatest();
      syncUiState(next);

      const container = getContainer();
      if (!container) {
        trackerRef.current.endProgrammaticScroll();
        return;
      }

      const targetTop = Math.max(0, container.scrollHeight - container.clientHeight);
      const useInstant =
        Boolean(scrollOptions?.instant) ||
        reducedMotionRef.current ||
        typeof container.scrollTo !== "function";

      if (useInstant || Math.abs(targetTop - container.scrollTop) <= 0.5) {
        container.scrollTop = targetTop;
        scheduleProgrammaticSettle();
        return;
      }

      container.scrollTo({ top: targetTop, behavior: "smooth" });
      smoothTimerRef.current = setTimeout(() => {
        smoothTimerRef.current = null;
        trackerRef.current.endProgrammaticScroll();
      }, 650);
    },
    [clearPendingFrames, getContainer, scheduleProgrammaticSettle, syncUiState],
  );

  const unpin = useCallback(() => {
    clearPendingFrames();
    const container = getContainer();
    const next = trackerRef.current.unpin(
      container ? readScrollMetrics(container) : undefined,
    );
    syncUiState(next);
  }, [clearPendingFrames, getContainer, syncUiState]);

  const preserveScrollDuring = useCallback(
    async <T,>(task: () => Promise<T> | T): Promise<T> => {
      const container = getContainer();
      if (!container) {
        return await task();
      }
      const previousHeight = container.scrollHeight;
      trackerRef.current.beginProgrammaticScroll("preserve");
      try {
        return await task();
      } finally {
        const restore = () => {
          if (container.isConnected) {
            const delta = container.scrollHeight - previousHeight;
            if (delta !== 0) {
              container.scrollTop += delta;
            }
          }
          scheduleProgrammaticSettle();
        };
        if (typeof requestAnimationFrame === "function") {
          requestAnimationFrame(restore);
        } else {
          restore();
        }
      }
    },
    [getContainer, scheduleProgrammaticSettle],
  );

  const bindContainer = useCallback((node: HTMLElement | null) => {
    internalContainerRef.current = node;
    setContainerNode((prev) => (prev === node ? prev : node));
  }, []);

  const bindContent = useCallback((node: HTMLElement | null) => {
    internalContentRef.current = node;
    setContentNode((prev) => (prev === node ? prev : node));
  }, []);

  // Recreate tracker if threshold changes dynamically.
  useEffect(() => {
    const previous = trackerRef.current.getState();
    trackerRef.current = createAutoScrollTracker({ threshold });
    if (!previous.pinned) {
      const container = getContainer();
      if (container) {
        trackerRef.current.markUserIntent("wheel-up");
        const synced = trackerRef.current.handleScroll(readScrollMetrics(container));
        syncUiState(synced);
      }
    }
  }, [getContainer, syncUiState, threshold]);

  // Reset cleanly whenever `sessionKey` changes.
  useEffect(() => {
    if (lastSessionKeyRef.current === sessionKey) return;
    lastSessionKeyRef.current = sessionKey;
    clearPendingFrames();
    const resetState = trackerRef.current.reset();
    syncUiState(resetState);
    scheduleAutoFollow();
  }, [clearPendingFrames, scheduleAutoFollow, sessionKey, syncUiState]);

  // Attach user-intent, scroll, and ResizeObserver listeners.
  useEffect(() => {
    const container = containerNode ?? containerRef?.current ?? null;
    if (!container) return;

    const observedContent =
      contentNode ??
      contentRef?.current ??
      (container.firstElementChild instanceof HTMLElement
        ? container.firstElementChild
        : null);

    const onScroll = () => {
      const next = trackerRef.current.handleScroll(readScrollMetrics(container));
      syncUiState(next);
    };

    const onWheel = (event: WheelEvent) => {
      if (event.deltaY < 0) {
        trackerRef.current.markUserIntent("wheel-up");
      }
    };

    const onPointerDown = () => {
      trackerRef.current.beginUserGesture("pointer");
    };

    const onTouchStart = () => {
      trackerRef.current.beginUserGesture("touch");
    };

    const onGestureEnd = () => {
      trackerRef.current.endUserGesture();
    };

    const onKeyDown = (event: KeyboardEvent) => {
      if (!isUpwardScrollKey(event.key)) return;
      if (isEditableTarget(event.target)) return;
      if (
        event.target instanceof Node &&
        container.contains(event.target)
      ) {
        trackerRef.current.markUserIntent("keyboard");
        return;
      }
      if (document.activeElement === document.body || document.activeElement === container) {
        trackerRef.current.markUserIntent("keyboard");
      }
    };

    const onScrollEnd = () => {
      if (smoothTimerRef.current !== null) {
        clearTimeout(smoothTimerRef.current);
        smoothTimerRef.current = null;
      }
      trackerRef.current.endProgrammaticScroll();
    };

    container.addEventListener("scroll", onScroll, { passive: true });
    container.addEventListener("wheel", onWheel, { passive: true });
    container.addEventListener("pointerdown", onPointerDown, { passive: true });
    container.addEventListener("touchstart", onTouchStart, { passive: true });
    container.addEventListener("scrollend", onScrollEnd, { passive: true });
    window.addEventListener("pointerup", onGestureEnd, { passive: true });
    window.addEventListener("pointercancel", onGestureEnd, { passive: true });
    window.addEventListener("touchend", onGestureEnd, { passive: true });
    window.addEventListener("touchcancel", onGestureEnd, { passive: true });
    window.addEventListener("keydown", onKeyDown);

    let resizeObserver: ResizeObserver | null = null;
    if (typeof ResizeObserver !== "undefined") {
      resizeObserver = new ResizeObserver(() => {
        scheduleAutoFollow();
      });
      if (observedContent && observedContent !== container) {
        resizeObserver.observe(observedContent);
      }
      resizeObserver.observe(container);
    }

    return () => {
      container.removeEventListener("scroll", onScroll);
      container.removeEventListener("wheel", onWheel);
      container.removeEventListener("pointerdown", onPointerDown);
      container.removeEventListener("touchstart", onTouchStart);
      container.removeEventListener("scrollend", onScrollEnd);
      window.removeEventListener("pointerup", onGestureEnd);
      window.removeEventListener("pointercancel", onGestureEnd);
      window.removeEventListener("touchend", onGestureEnd);
      window.removeEventListener("touchcancel", onGestureEnd);
      window.removeEventListener("keydown", onKeyDown);
      resizeObserver?.disconnect();
    };
  }, [
    containerNode,
    containerRef,
    contentNode,
    contentRef,
    scheduleAutoFollow,
    sessionKey,
    syncUiState,
  ]);

  // Cancel any scheduled frames/timers on unmount.
  useEffect(() => clearPendingFrames, [clearPendingFrames]);

  return {
    isPinned,
    showLatest,
    scrollToLatest,
    unpin,
    handleScroll,
    bindContainer,
    bindContent,
    preserveScrollDuring,
  };
}
