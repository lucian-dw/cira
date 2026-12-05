import test from 'node:test';
import assert from 'node:assert/strict';
import {
  DEFAULT_PIN_THRESHOLD_PX,
  createAutoScrollTracker,
  createInitialAutoScrollState,
  distanceFromBottom,
  isNearBottom,
  isUpwardScrollKey,
  reduceUnpin,
} from '../src/lib/smartAutoScrollState.ts';

const metrics = (scrollTop, scrollHeight = 1200, clientHeight = 600) => ({
  scrollTop,
  scrollHeight,
  clientHeight,
});

test('starts pinned to the bottom with latest pill hidden', () => {
  const initial = createInitialAutoScrollState();
  assert.equal(initial.pinned, true);
  assert.equal(initial.showLatest, false);
  assert.equal(initial.programmaticMode, 'none');

  assert.equal(distanceFromBottom(metrics(600, 1200, 600)), 0);
  assert.equal(distanceFromBottom(metrics(0, 400, 600)), 0);
  assert.equal(isNearBottom(metrics(572, 1200, 600)), true);
  assert.equal(isNearBottom(metrics(571, 1200, 600)), false);
  assert.equal(DEFAULT_PIN_THRESHOLD_PX, 28);
});

test('explicit upward wheel, touch, pointer, or keyboard scroll past threshold unpins and shows latest', () => {
  for (const kind of ['wheel-up', 'keyboard']) {
    const tracker = createAutoScrollTracker();
    tracker.handleScroll(metrics(600), 1000);
    tracker.markUserIntent(kind, 1010);
    const next = tracker.handleScroll(metrics(520), 1030);
    assert.equal(next.pinned, false, `expected unpin for ${kind}`);
    assert.equal(next.showLatest, true, `expected showLatest for ${kind}`);
  }

  for (const kind of ['pointer', 'touch']) {
    const tracker = createAutoScrollTracker();
    tracker.handleScroll(metrics(600), 1000);
    tracker.beginUserGesture(kind, 1010);
    // Simulate a slow scrollbar hold/drag lasting longer than the discrete intent window.
    const next = tracker.handleScroll(metrics(480), 3500);
    assert.equal(next.pinned, false, `expected unpin for ${kind}`);
    assert.equal(next.showLatest, true, `expected showLatest for ${kind}`);
    tracker.endUserGesture(3600);
    assert.equal(tracker.getState().pinned, false);
  }
});

test('small upward nudge within threshold stays pinned and expired intent does not false-unpin on streaming growth', () => {
  const tracker = createAutoScrollTracker();
  tracker.handleScroll(metrics(600, 1200, 600), 1000);
  tracker.markUserIntent('wheel-up', 1010);
  // 20px from bottom <= 28px threshold.
  const nudged = tracker.handleScroll(metrics(580, 1200, 600), 1030);
  assert.equal(nudged.pinned, true);
  assert.equal(nudged.showLatest, false);

  // Much later (intent expired), streaming adds 240px while scrollTop stays at 580.
  const grew = tracker.handleScroll(metrics(580, 1440, 600), 3000);
  assert.equal(grew.pinned, true);
  assert.equal(grew.showLatest, false);

  const resize = tracker.handleContentResize(metrics(580, 1440, 600));
  assert.equal(resize.shouldScrollToBottom, true);
});

test('programmatic auto-follow and history-prepend scrolls never unpin the view', () => {
  const tracker = createAutoScrollTracker();
  tracker.handleScroll(metrics(600, 1200, 600), 1000);

  // Content jumps while pinned, programmatic scroll runs, even if another chunk lands mid-frame.
  tracker.beginProgrammaticScroll('auto-follow');
  const afterFollow = tracker.handleScroll(metrics(700, 1380, 600), 1020);
  assert.equal(afterFollow.pinned, true);
  assert.equal(afterFollow.showLatest, false);
  assert.equal(afterFollow.programmaticMode, 'none');

  // Prepending older messages shifts scrollTop under preserve guard without unpinning or auto-jumping.
  tracker.beginProgrammaticScroll('preserve');
  const duringPreserve = tracker.handleContentResize(metrics(700, 2200, 600));
  assert.equal(duringPreserve.shouldScrollToBottom, false);
  const afterPreserve = tracker.handleScroll(metrics(1500, 2200, 600), 1050);
  assert.equal(afterPreserve.pinned, true);
});

test('content height growth while unpinned never re-pins or hijacks the scrollbar', () => {
  const tracker = createAutoScrollTracker();
  tracker.handleScroll(metrics(600, 1200, 600), 1000);
  tracker.markUserIntent('wheel-up', 1010);
  tracker.handleScroll(metrics(420, 1200, 600), 1020);
  assert.equal(tracker.getState().pinned, false);
  assert.equal(tracker.getState().showLatest, true);

  // Streaming appends 900px of tokens/KaTeX while user reads at scrollTop=420.
  for (const height of [1500, 1800, 2100]) {
    const resized = tracker.handleContentResize(metrics(420, height, 600));
    assert.equal(resized.shouldScrollToBottom, false);
    assert.equal(resized.state.pinned, false);
    assert.equal(resized.state.showLatest, true);
  }
});

test('user scrolling back within threshold re-pins and hides latest pill', () => {
  const tracker = createAutoScrollTracker();
  tracker.handleScroll(metrics(600, 1200, 600), 1000);
  tracker.markUserIntent('wheel-up', 1010);
  tracker.handleScroll(metrics(300, 1200, 600), 1020);
  assert.equal(tracker.getState().pinned, false);

  // User scrolls partway down (still 100px from bottom) -> stays unpinned.
  const partway = tracker.handleScroll(metrics(500, 1200, 600), 1200);
  assert.equal(partway.pinned, false);
  assert.equal(partway.showLatest, true);

  // User scrolls to within 24px (<= 28px threshold) -> re-pins cleanly.
  const backAtBottom = tracker.handleScroll(metrics(576, 1200, 600), 1300);
  assert.equal(backAtBottom.pinned, true);
  assert.equal(backAtBottom.showLatest, false);

  // Subsequent streaming growth resumes auto-following.
  const follow = tracker.handleContentResize(metrics(576, 1400, 600));
  assert.equal(follow.shouldScrollToBottom, true);
});

test('scrollToLatest re-pins, survives intermediate smooth-scroll frames, and yields if user interrupts', () => {
  const tracker = createAutoScrollTracker();
  tracker.handleScroll(metrics(600, 1200, 600), 1000);
  tracker.markUserIntent('wheel-up', 1010);
  tracker.handleScroll(metrics(200, 1200, 600), 1020);

  const jumping = tracker.scrollToLatest();
  assert.equal(jumping.pinned, true);
  assert.equal(jumping.showLatest, false);
  assert.equal(jumping.programmaticMode, 'scroll-to-latest');

  // Intermediate smooth-scroll frame still > 28px from bottom must NOT unpin.
  const midFlight = tracker.handleScroll(metrics(400, 1200, 600), 1100);
  assert.equal(midFlight.pinned, true);
  assert.equal(midFlight.programmaticMode, 'scroll-to-latest');

  // Arriving within threshold clears the programmatic guard.
  const arrived = tracker.handleScroll(metrics(590, 1200, 600), 1250);
  assert.equal(arrived.pinned, true);
  assert.equal(arrived.programmaticMode, 'none');

  // Start another smooth scrollToLatest, then interrupt mid-flight with upward wheel.
  tracker.markUserIntent('wheel-up', 1300);
  tracker.handleScroll(metrics(200, 1200, 600), 1310);
  tracker.scrollToLatest();
  tracker.markUserIntent('wheel-up', 1350);
  const interrupted = tracker.handleScroll(metrics(310, 1200, 600), 1360);
  assert.equal(interrupted.pinned, false);
  assert.equal(interrupted.showLatest, true);
  assert.equal(interrupted.programmaticMode, 'none');
});

test('sessionKey reset restores clean pinned state and clears gestures', () => {
  const tracker = createAutoScrollTracker();
  tracker.handleScroll(metrics(600, 1200, 600), 1000);
  tracker.beginUserGesture('pointer', 1010);
  tracker.handleScroll(metrics(240, 1200, 600), 1050);
  assert.equal(tracker.getState().pinned, false);
  assert.equal(tracker.getState().showLatest, true);
  assert.equal(tracker.getState().activeGesture, true);

  const reset = tracker.reset();
  assert.equal(reset.pinned, true);
  assert.equal(reset.showLatest, false);
  assert.equal(reset.activeGesture, false);
  assert.equal(reset.programmaticMode, 'none');
  assert.equal(reset.lastScrollTop, null);

  // First layout frame of the newly opened session at scrollTop=0 must NOT false-unpin.
  const firstFrame = tracker.handleScroll(metrics(0, 1800, 600), 1100);
  assert.equal(firstFrame.pinned, true);
  assert.equal(firstFrame.showLatest, false);
  assert.equal(tracker.handleContentResize(metrics(0, 1800, 600)).shouldScrollToBottom, true);
});

test('classifies upward scroll keys accurately', () => {
  for (const key of ['ArrowUp', 'PageUp', 'Home']) {
    assert.equal(isUpwardScrollKey(key), true, key);
  }
  for (const key of ['ArrowDown', 'PageDown', 'End', 'Enter', ' ']) {
    assert.equal(isUpwardScrollKey(key), false, key);
  }
});

test('explicit unpin prevents disclosure expansion resize from snapping back to bottom', () => {
  // Pure reducer clears pin and programmaticMode cleanly.
  const initial = {
    ...createInitialAutoScrollState(),
    programmaticMode: 'auto-follow',
  };
  const pureUnpinned = reduceUnpin(initial, metrics(600, 1200, 600), 1000);
  assert.equal(pureUnpinned.pinned, false);
  assert.equal(pureUnpinned.programmaticMode, 'none');
  assert.equal(pureUnpinned.showLatest, false);

  // Tracker flow: pinned at bottom -> right-rail jump calls unpin -> ReadOnlyStepGroup expands.
  const tracker = createAutoScrollTracker();
  tracker.handleScroll(metrics(600, 1200, 600), 1000);
  tracker.beginProgrammaticScroll('auto-follow');

  const unpinned = tracker.unpin(metrics(600, 1200, 600), 1010);
  assert.equal(unpinned.pinned, false);
  assert.equal(unpinned.programmaticMode, 'none');

  // Disclosure expansion grows scrollHeight: ResizeObserver must NOT snap back to bottom.
  const onExpand = tracker.handleContentResize(metrics(600, 1560, 600));
  assert.equal(onExpand.shouldScrollToBottom, false);
  assert.equal(onExpand.state.pinned, false);
  assert.equal(onExpand.state.showLatest, true);

  // Even if browser scroll-anchoring briefly emits a scroll near bottom before scrollIntoView runs,
  // hold window resists accidental re-pinning.
  const anchored = tracker.handleScroll(metrics(960, 1560, 600), 1120);
  assert.equal(anchored.pinned, false);

  // scrollIntoView moves viewport up to the target step.
  const jumped = tracker.handleScroll(metrics(220, 1560, 600), 1240);
  assert.equal(jumped.pinned, false);
  assert.equal(jumped.showLatest, true);

  // Further content growth never hijacks the viewport.
  const moreGrowth = tracker.handleContentResize(metrics(220, 1900, 600));
  assert.equal(moreGrowth.shouldScrollToBottom, false);
  assert.equal(moreGrowth.state.pinned, false);

  // Explicit scrollToLatest re-pins immediately.
  const back = tracker.scrollToLatest();
  assert.equal(back.pinned, true);
  assert.equal(back.showLatest, false);
});

test('decoupled showLatestThreshold unpins past 28px while keeping latest pill hidden until far from bottom', () => {
  const tracker = createAutoScrollTracker({ threshold: 28, showLatestThreshold: 140 });
  tracker.handleScroll(metrics(600, 1200, 600), 1000);
  tracker.markUserIntent('wheel-up', 1010);

  // 80px from bottom: unpinned (>28px), but pill stays hidden (<=140px).
  const slight = tracker.handleScroll(metrics(520, 1200, 600), 1030);
  assert.equal(slight.pinned, false);
  assert.equal(slight.showLatest, false);

  // 180px from bottom: pill appears (>140px).
  const far = tracker.handleScroll(metrics(420, 1200, 600), 1060);
  assert.equal(far.pinned, false);
  assert.equal(far.showLatest, true);
});
