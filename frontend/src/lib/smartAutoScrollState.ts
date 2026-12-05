/**
 * Pure, framework-free sticky auto-scroll state machine for streaming feeds.
 *
 * Designed so Node 24 (`node --test`) can verify every state transition
 * deterministically without a React or DOM runtime.
 */

export const DEFAULT_PIN_THRESHOLD_PX = 28;
export const DEFAULT_USER_INTENT_WINDOW_MS = 400;
export const DEFAULT_UNPIN_HOLD_MS = 450;

export type ScrollMetrics = {
  scrollTop: number;
  scrollHeight: number;
  clientHeight: number;
};

export type UserScrollIntentKind = "wheel-up" | "pointer" | "touch" | "keyboard";

export type ProgrammaticScrollMode = "none" | "auto-follow" | "scroll-to-latest" | "preserve";

export type AutoScrollState = {
  /** Whether streaming growth should keep the viewport pinned to the bottom. */
  pinned: boolean;
  /** Whether the floating "回到最新" control should be shown. */
  showLatest: boolean;
  /** Active programmatic scroll guard to avoid mistaking self-scrolling for user input. */
  programmaticMode: ProgrammaticScrollMode;
  /** True while a pointer/touch drag gesture is actively held down. */
  activeGesture: boolean;
  /** Timestamp (ms) until which a discrete user scroll-away gesture remains valid. */
  userIntentUntil: number;
  /** Timestamp (ms) until which an explicit unpin resists bottom re-pinning during disclosure expansion. */
  unpinHoldUntil: number;
  /** Last observed scrollTop, used to distinguish upward scroll from pure content growth. */
  lastScrollTop: number | null;
};

export type AutoScrollConfig = {
  threshold?: number;
  /** Optional larger distance (px) required before showing the floating "回到最新" pill. Defaults to `threshold`. */
  showLatestThreshold?: number;
  intentWindowMs?: number;
  unpinHoldMs?: number;
};

const UPWARD_SCROLL_KEYS = new Set(["ArrowUp", "PageUp", "Home"]);

export function isUpwardScrollKey(key: string): boolean {
  return UPWARD_SCROLL_KEYS.has(key);
}

export function distanceFromBottom(metrics: ScrollMetrics): number {
  return Math.max(0, metrics.scrollHeight - metrics.scrollTop - metrics.clientHeight);
}

export function isNearBottom(
  metrics: ScrollMetrics,
  threshold = DEFAULT_PIN_THRESHOLD_PX,
): boolean {
  return distanceFromBottom(metrics) <= threshold;
}

export function createInitialAutoScrollState(): AutoScrollState {
  return {
    pinned: true,
    showLatest: false,
    programmaticMode: "none",
    activeGesture: false,
    userIntentUntil: 0,
    unpinHoldUntil: 0,
    lastScrollTop: null,
  };
}

/**
 * Records a discrete user scroll-away intent (e.g. upward wheel tick or ArrowUp/PageUp/Home).
 * Immediately cancels any in-flight programmatic scroll so user control always wins.
 */
export function markUserScrollIntent(
  state: AutoScrollState,
  _kind: UserScrollIntentKind,
  now = Date.now(),
  config: AutoScrollConfig = {},
): AutoScrollState {
  const windowMs = config.intentWindowMs ?? DEFAULT_USER_INTENT_WINDOW_MS;
  return {
    ...state,
    programmaticMode: "none",
    userIntentUntil: Math.max(state.userIntentUntil, now + windowMs),
  };
}

/**
 * Records the start of a sustained pointer/touch scroll gesture (e.g. scrollbar drag or touch pan).
 * Immediately yields any in-flight programmatic scroll to the user.
 */
export function beginUserScrollGesture(
  state: AutoScrollState,
  kind: "pointer" | "touch",
  now = Date.now(),
  config: AutoScrollConfig = {},
): AutoScrollState {
  const next = markUserScrollIntent(state, kind, now, config);
  return {
    ...next,
    activeGesture: true,
  };
}

/**
 * Ends an active pointer/touch scroll gesture while keeping a brief trailing intent window
 * so inertial scroll events immediately following pointer/touch release still register cleanly.
 */
export function endUserScrollGesture(
  state: AutoScrollState,
  now = Date.now(),
  config: AutoScrollConfig = {},
): AutoScrollState {
  if (!state.activeGesture) return state;
  const windowMs = config.intentWindowMs ?? DEFAULT_USER_INTENT_WINDOW_MS;
  return {
    ...state,
    activeGesture: false,
    userIntentUntil: Math.max(state.userIntentUntil, now + windowMs),
  };
}

/**
 * Marks the start of a programmatic scroll operation (auto-follow, scrollToLatest, or history prepend).
 */
export function beginProgrammaticScroll(
  state: AutoScrollState,
  mode: Exclude<ProgrammaticScrollMode, "none"> = "auto-follow",
): AutoScrollState {
  return {
    ...state,
    programmaticMode: mode,
  };
}

/**
 * Clears the programmatic scroll guard once the browser finishes settling.
 */
export function endProgrammaticScroll(state: AutoScrollState): AutoScrollState {
  if (state.programmaticMode === "none") return state;
  return {
    ...state,
    programmaticMode: "none",
  };
}

/**
 * Handles a container `scroll` event.
 * - Programmatic scrolls never unpin the view.
 * - Scrolling back within `threshold` re-pins and hides "回到最新".
 * - Explicit user scroll-away (or genuine upward scrollTop movement) past `threshold`
 *   unpins immediately and reveals "回到最新".
 * - Pure content height growth (scrollTop unchanged, no user intent) does NOT unpin.
 */
export function reduceScrollEvent(
  state: AutoScrollState,
  metrics: ScrollMetrics,
  now = Date.now(),
  config: AutoScrollConfig = {},
): AutoScrollState {
  const threshold = config.threshold ?? DEFAULT_PIN_THRESHOLD_PX;
  const latestThreshold = Math.max(threshold, config.showLatestThreshold ?? threshold);
  const distance = distanceFromBottom(metrics);
  const atBottom = distance <= threshold;
  const farEnoughForLatest = distance > latestThreshold;

  if (state.programmaticMode !== "none") {
    const settled =
      state.programmaticMode === "auto-follow" ||
      state.programmaticMode === "preserve" ||
      atBottom;
    return {
      ...state,
      programmaticMode: settled ? "none" : state.programmaticMode,
      lastScrollTop: metrics.scrollTop,
      showLatest: state.pinned ? false : farEnoughForLatest,
    };
  }

  const scrolledUpward =
    state.lastScrollTop !== null && metrics.scrollTop < state.lastScrollTop - 1;

  if (atBottom) {
    if (!state.pinned && (scrolledUpward || now <= state.unpinHoldUntil)) {
      return {
        ...state,
        showLatest: false,
        lastScrollTop: metrics.scrollTop,
      };
    }
    return {
      ...state,
      pinned: true,
      showLatest: false,
      userIntentUntil: state.activeGesture ? state.userIntentUntil : 0,
      unpinHoldUntil: 0,
      lastScrollTop: metrics.scrollTop,
    };
  }

  const hasFreshUserIntent = state.activeGesture || now <= state.userIntentUntil;

  if (!state.pinned) {
    return {
      ...state,
      showLatest: farEnoughForLatest,
      unpinHoldUntil: 0,
      lastScrollTop: metrics.scrollTop,
    };
  }

  if (hasFreshUserIntent || scrolledUpward) {
    return {
      ...state,
      pinned: false,
      showLatest: farEnoughForLatest,
      lastScrollTop: metrics.scrollTop,
    };
  }

  // Still pinned; distance increased only because content grew beneath the viewport
  // before the auto-follow ResizeObserver frame ran.
  return {
    ...state,
    lastScrollTop: metrics.scrollTop,
  };
}

/**
 * Evaluates a content height change (e.g. from ResizeObserver while streaming or KaTeX rendering).
 * Never re-pins or hijacks the scroll position when already unpinned.
 */
export function reduceContentResize(
  state: AutoScrollState,
  metrics: ScrollMetrics,
  config: AutoScrollConfig = {},
): { state: AutoScrollState; shouldScrollToBottom: boolean } {
  const threshold = config.threshold ?? DEFAULT_PIN_THRESHOLD_PX;
  const latestThreshold = Math.max(threshold, config.showLatestThreshold ?? threshold);

  if (state.programmaticMode === "preserve") {
    return { state, shouldScrollToBottom: false };
  }

  if (state.pinned) {
    const needsFollow = distanceFromBottom(metrics) > 0.5;
    return {
      state: state.showLatest ? { ...state, showLatest: false } : state,
      shouldScrollToBottom: needsFollow,
    };
  }

  const showLatest = distanceFromBottom(metrics) > latestThreshold;
  const nextState =
    showLatest === state.showLatest ? state : { ...state, showLatest };
  return {
    state: nextState,
    shouldScrollToBottom: false,
  };
}

/**
 * Explicit user request to jump back to the latest content and resume sticky following.
 */
export function reduceScrollToLatest(state: AutoScrollState): AutoScrollState {
  return {
    ...state,
    pinned: true,
    showLatest: false,
    programmaticMode: "scroll-to-latest",
    activeGesture: false,
    userIntentUntil: 0,
    unpinHoldUntil: 0,
  };
}

/**
 * Explicitly releases bottom-pinning (e.g. before jumping to a specific step or
 * workflow card from the right rail) so layout growth from opening disclosures
 * never snaps the viewport back to the bottom.
 */
export function reduceUnpin(
  state: AutoScrollState,
  metrics?: ScrollMetrics,
  now = Date.now(),
  config: AutoScrollConfig = {},
): AutoScrollState {
  const threshold = config.threshold ?? DEFAULT_PIN_THRESHOLD_PX;
  const latestThreshold = Math.max(threshold, config.showLatestThreshold ?? threshold);
  const holdMs = config.unpinHoldMs ?? DEFAULT_UNPIN_HOLD_MS;
  const showLatest = metrics
    ? distanceFromBottom(metrics) > latestThreshold
    : state.showLatest;
  return {
    ...state,
    pinned: false,
    showLatest,
    programmaticMode: "none",
    activeGesture: false,
    userIntentUntil: 0,
    unpinHoldUntil: Math.max(state.unpinHoldUntil, now + holdMs),
    lastScrollTop: metrics ? metrics.scrollTop : state.lastScrollTop,
  };
}

/**
 * Resets the state machine cleanly on session switch.
 */
export function resetAutoScrollState(): AutoScrollState {
  return createInitialAutoScrollState();
}

export type AutoScrollTracker = {
  getState: () => AutoScrollState;
  markUserIntent: (kind: UserScrollIntentKind, now?: number) => AutoScrollState;
  beginUserGesture: (kind: "pointer" | "touch", now?: number) => AutoScrollState;
  endUserGesture: (now?: number) => AutoScrollState;
  beginProgrammaticScroll: (mode?: Exclude<ProgrammaticScrollMode, "none">) => AutoScrollState;
  endProgrammaticScroll: () => AutoScrollState;
  handleScroll: (metrics: ScrollMetrics, now?: number) => AutoScrollState;
  handleContentResize: (metrics: ScrollMetrics) => {
    state: AutoScrollState;
    shouldScrollToBottom: boolean;
  };
  scrollToLatest: () => AutoScrollState;
  unpin: (metrics?: ScrollMetrics, now?: number) => AutoScrollState;
  reset: () => AutoScrollState;
};

/**
 * Mutable tracker wrapper around the pure reducers for ergonomic imperative use
 * inside React hooks and unit tests.
 */
export function createAutoScrollTracker(config: AutoScrollConfig = {}): AutoScrollTracker {
  let state = createInitialAutoScrollState();

  return {
    getState: () => state,
    markUserIntent: (kind, now) => {
      state = markUserScrollIntent(state, kind, now, config);
      return state;
    },
    beginUserGesture: (kind, now) => {
      state = beginUserScrollGesture(state, kind, now, config);
      return state;
    },
    endUserGesture: (now) => {
      state = endUserScrollGesture(state, now, config);
      return state;
    },
    beginProgrammaticScroll: (mode = "auto-follow") => {
      state = beginProgrammaticScroll(state, mode);
      return state;
    },
    endProgrammaticScroll: () => {
      state = endProgrammaticScroll(state);
      return state;
    },
    handleScroll: (metrics, now) => {
      state = reduceScrollEvent(state, metrics, now, config);
      return state;
    },
    handleContentResize: (metrics) => {
      const result = reduceContentResize(state, metrics, config);
      state = result.state;
      return result;
    },
    scrollToLatest: () => {
      state = reduceScrollToLatest(state);
      return state;
    },
    unpin: (metrics, now) => {
      state = reduceUnpin(state, metrics, now, config);
      return state;
    },
    reset: () => {
      state = resetAutoScrollState();
      return state;
    },
  };
}
