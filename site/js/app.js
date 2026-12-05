/* CIRA — Computational Imaging Research Agent
 * Unhurried, interruptible choreography engine:
 *  - ~2.2s optical-scan + ROI calibration intro (with 280ms entry buffer) & rigid-body Hero-to-Workbench dock
 *  - Authentic 2-case Workbench (LoDoPaB-CT 60-View Sparse CT + Zero-Key DPS Literature & Code Search)
 *    with FLIP composer launch, collapsible semantic traces, live iteration curves & thoracic CT canvas,
 *    pale-green KaTeX blocks, and bidirectional hover-bridged paper citations
 *  - Geometry-computed orthogonal SVG wiring for the hierarchical Agent Loop
 *  - Instant EN / mixed-CN bilingual switching, OS detection, and clipboard UI
 */
(function (global) {
  'use strict';

  var DATA = global.CIRA_DATA;
  var MATH = global.CIRA_LIBRARY_MATH || { families: {}, workbench: {} };
  var VISUALS = global.CIRA_VISUALS;
  if (!DATA || !VISUALS) return;

  var SVG_NS = 'http://www.w3.org/2000/svg';
  var REDUCED_MQ = global.matchMedia ? global.matchMedia('(prefers-reduced-motion: reduce)') : null;

  function prefersReducedMotion() {
    return !!(REDUCED_MQ && REDUCED_MQ.matches);
  }

  function $(id) {
    return document.getElementById(id);
  }

  function pickText(obj, lang) {
    if (obj === null || obj === undefined) return '';
    if (typeof obj === 'string') return obj;
    return obj[lang] || obj.en || '';
  }

  /* Highlight every CIRA token in bold forest green using safe DOM nodes */
  function setBrandText(el, text) {
    if (!el) return;
    var str = String(text === null || text === undefined ? '' : text);
    if (str.indexOf('CIRA') === -1) {
      el.textContent = str;
      return;
    }
    el.textContent = '';
    var parts = str.split(/(CIRA)/g);
    for (var i = 0; i < parts.length; i++) {
      if (!parts[i]) continue;
      if (parts[i] === 'CIRA') {
        var strong = document.createElement('strong');
        strong.className = 'brand-cira';
        strong.textContent = 'CIRA';
        el.appendChild(strong);
      } else {
        el.appendChild(document.createTextNode(parts[i]));
      }
    }
  }

  /* =========================================================================
   * Interruptible Timer & rAF Pool
   * ========================================================================= */
  function createPool() {
    var timers = [];
    var rafs = [];
    return {
      after: function (fn, ms) {
        var id = global.setTimeout(function () {
          timers = timers.filter(function (t) { return t !== id; });
          fn();
        }, ms);
        timers.push(id);
        return id;
      },
      raf: function (fn) {
        var id = global.requestAnimationFrame(function (ts) {
          rafs = rafs.filter(function (r) { return r !== id; });
          fn(ts);
        });
        rafs.push(id);
        return id;
      },
      clear: function () {
        for (var i = 0; i < timers.length; i++) global.clearTimeout(timers[i]);
        for (var j = 0; j < rafs.length; j++) global.cancelAnimationFrame(rafs[j]);
        timers = [];
        rafs = [];
      }
    };
  }

  var introPool = createPool();
  var wbPool = createPool();
  var wfPool = createPool();
  var wireGrowRaf = null;
  var scrollLastTs = 0;

  function detectPlatform() {
    var raw = '';
    if (navigator.userAgentData && navigator.userAgentData.platform) {
      raw = navigator.userAgentData.platform;
    } else if (navigator.platform) {
      raw = navigator.platform;
    } else if (navigator.userAgent) {
      raw = navigator.userAgent;
    }
    var s = String(raw).toLowerCase();
    if (s.indexOf('win') !== -1) return 'windows';
    if (s.indexOf('mac') !== -1 || s.indexOf('darwin') !== -1) return 'macos';
    if (s.indexOf('linux') !== -1 || s.indexOf('x11') !== -1) return 'linux';
    return 'macos';
  }

  var initialOs = detectPlatform();

  /* =========================================================================
   * Application State
   * ========================================================================= */
  var state = {
    lang: 'en',
    detectedOs: initialOs,
    sourceOs: initialOs,
    modelIdx: 0,
    policyIdx: 0,
    contextPct: 14,
    wbAutoStarted: false,
    scrollTargetP: 0,
    scrollCurrentP: 0,
    scrollRaf: null,
    heroBgRaf: null,
    heroBgElapsed: 0,
    heroBgLastTs: 0,
    dockMetrics: { fromCx: 720, fromCy: 300, toCx: 200, toCy: 132, lw: 430, lh: 230, scale: 0.14 },
    dockPulsed: false,
    caseId: 'ct',
    domainKey: 'line_integral',
    railTab: 'experiments',
    ctMethod: null,            // null (live solve) | 'fbp' | 'tvfista'
    traceOpen: false,
    traceHasFetches: false,
    traceDone: false,
    activeCiteIdx: null,
    archiveSaved: false,
    scale: 'log',
    act: 0,                    // 0 (typing/sending/thinking), 1, 2, 3
    stageIndex: -1,            // 0..4
    solveProgress: 0.04,
    wbPlaying: false,
    wbCompleted: false,
    wbRunToken: 0,
    mobileTab: 'stream',
    activeLib: 'imaging-lab',
    activeSublib: 'ct',
    activeFamilyKey: null,
    activeMethodName: null,
    revealsInitialized: false,
    loopIndex: 0,
    loopInView: false,
    loopMode: 'idle',          // 'idle' | 'playing' | 'paused' | 'complete' | 'pinned'
    loopHasAutoPlayed: false,
    loopPinnedNode: null,
    loopTimer: null,
    loopRevealTimer: null,
    setupOpen: false,
    setupLocked: false,
    setupStep: 0,
    setupPersona: 'researcher',
    setupEnvTab: 'local',
    setupProbed: true,
    setupProbeFlash: false,
    setupProbing: false,
    setupSshVerified: false,
    setupApiProvider: 'Anthropic',
    setupLibReady: {
      'imaging-lab': true,
      'usct-benchlab': true,
      'fttt-benchlab': true,
      'eit-banchlab': false
    },
    setupHoverTimer: null,
    setupProbeTimer: null
  };

  /* =========================================================================
   * 1. Apple-Style Sticky Scroll-Driven Showcase -> Workbench Dock
   * ========================================================================= */
  function clamp01(v) {
    return v < 0 ? 0 : (v > 1 ? 1 : v);
  }

  function easeInCubic(t) {
    return t * t * t;
  }

  function easeInOutCubic(t) {
    return t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2;
  }

  function easeInOutSine(t) {
    return -(Math.cos(Math.PI * t) - 1) / 2;
  }

  function isStickyHeroEnabled() {
    return !prefersReducedMotion() && global.innerWidth > 960;
  }

  function offsetRelativeTo(el, ancestor) {
    var x = 0;
    var y = 0;
    var cur = el;
    while (cur && cur !== ancestor) {
      x += cur.offsetLeft;
      y += cur.offsetTop;
      var next = cur.offsetParent;
      if (next && next !== ancestor) {
        x += next.clientLeft || 0;
        y += next.clientTop || 0;
      }
      cur = next;
    }
    return { x: x, y: y };
  }

  function measureHeroDockMetrics() {
    var sticky = $('hero-sticky');
    var introLayer = $('hero-intro-layer');
    var anchor = $('hero-brand-anchor');
    var lockup = $('hero-brand-lockup');
    var wbLayer = $('hero-workbench-layer');
    var wbTarget = $('wb-brand-target');
    if (!sticky || !introLayer || !anchor || !lockup || !wbLayer || !wbTarget) return;

    if (!isStickyHeroEnabled()) {
      anchor.style.width = '';
      anchor.style.height = '';
      return;
    }

    /* Match layout spacer in intro layer to exact natural dimensions of top-layer flyer */
    var lw = lockup.offsetWidth;
    var lh = lockup.offsetHeight;
    if (lw > 0 && lh > 0) {
      anchor.style.width = lw + 'px';
      anchor.style.height = lh + 'px';
    }

    /* Measure both endpoints in untransformed #hero-sticky coordinate space */
    var fromRel = offsetRelativeTo(anchor, introLayer);
    var toRel = offsetRelativeTo(wbTarget, wbLayer);

    var fromCx = fromRel.x + anchor.offsetWidth * 0.5;
    var fromCy = fromRel.y + anchor.offsetHeight * 0.5;
    var toCx = toRel.x + wbTarget.offsetWidth * 0.5;
    var toCy = toRel.y + wbTarget.offsetHeight * 0.5;

    var scaleW = lw > 0 ? (wbTarget.offsetWidth / lw) : 0.14;
    var dockScale = Math.max(0.11, Math.min(0.32, scaleW));

    state.dockMetrics = {
      fromCx: fromCx,
      fromCy: fromCy,
      toCx: toCx,
      toCy: toCy,
      lw: lw > 0 ? lw : 430,
      lh: lh > 0 ? lh : 230,
      scale: dockScale
    };
  }

  function computeHeroTargetProgress() {
    var scene = $('demo');
    var sticky = $('hero-sticky');
    if (!scene || !sticky || !isStickyHeroEnabled()) return 1;
    var maxScroll = Math.max(1, scene.offsetHeight - sticky.offsetHeight);
    var headerEl = $('site-header');
    var headerH = headerEl ? headerEl.offsetHeight : 62;
    var scrolled = headerH - scene.getBoundingClientRect().top;
    return clamp01(scrolled / maxScroll);
  }

  function syncHeaderScrollState(p) {
    var header = $('site-header');
    var navDl = $('nav-download-btn');
    if (!header) return;
    if (isStickyHeroEnabled()) {
      var pastHero = p >= 0.99;
      header.classList.toggle('is-hero-top', !pastHero);
      header.classList.toggle('is-scrolled', pastHero);
      if (navDl) {
        navDl.classList.toggle('btn-primary', pastHero);
        navDl.classList.toggle('btn-secondary', !pastHero);
      }
    } else {
      var scrolled = global.scrollY > 12;
      header.classList.remove('is-hero-top');
      header.classList.toggle('is-scrolled', scrolled);
      if (navDl) {
        navDl.classList.toggle('btn-primary', scrolled);
        navDl.classList.toggle('btn-secondary', !scrolled);
      }
    }
  }

  function shouldAnimateHeroBg() {
    if (prefersReducedMotion() || document.hidden) return false;
    var bgCanvas = $('hero-bg-canvas');
    if (!bgCanvas) return false;
    if (isStickyHeroEnabled()) {
      return state.scrollCurrentP < 0.32;
    }
    return global.scrollY < 460;
  }

  function renderHeroBgStatic() {
    var bgCanvas = $('hero-bg-canvas');
    if (!bgCanvas || !VISUALS.renderHeroFlowCanvas) return;
    VISUALS.renderHeroFlowCanvas(bgCanvas, 0, { reducedMotion: true, introAlpha: 1 });
  }

  function stepHeroBgLoop(ts) {
    state.heroBgRaf = null;
    if (!shouldAnimateHeroBg()) {
      state.heroBgLastTs = 0;
      if (prefersReducedMotion()) {
        renderHeroBgStatic();
      }
      return;
    }
    var dt = state.heroBgLastTs ? Math.min(0.05, Math.max(0, (ts - state.heroBgLastTs) / 1000)) : 0;
    state.heroBgLastTs = ts;
    state.heroBgElapsed += dt;

    var bgCanvas = $('hero-bg-canvas');
    if (bgCanvas && VISUALS.renderHeroFlowCanvas) {
      var rawRamp = clamp01(state.heroBgElapsed / 0.9);
      var introAlpha = rawRamp * rawRamp * (3 - 2 * rawRamp);
      VISUALS.renderHeroFlowCanvas(bgCanvas, state.heroBgElapsed, {
        reducedMotion: false,
        introAlpha: introAlpha
      });
    }
    state.heroBgRaf = global.requestAnimationFrame(stepHeroBgLoop);
  }

  function syncHeroBgLoop(forceRedraw) {
    var bgCanvas = $('hero-bg-canvas');
    if (!bgCanvas || !VISUALS.renderHeroFlowCanvas) return;

    if (prefersReducedMotion()) {
      if (state.heroBgRaf) {
        global.cancelAnimationFrame(state.heroBgRaf);
        state.heroBgRaf = null;
      }
      state.heroBgLastTs = 0;
      renderHeroBgStatic();
      return;
    }

    if (shouldAnimateHeroBg()) {
      if (forceRedraw) {
        var rawRamp = clamp01(state.heroBgElapsed / 0.9);
        var introAlpha = rawRamp * rawRamp * (3 - 2 * rawRamp);
        VISUALS.renderHeroFlowCanvas(bgCanvas, state.heroBgElapsed, {
          reducedMotion: false,
          introAlpha: Math.max(0.05, introAlpha)
        });
      }
      if (!state.heroBgRaf) {
        state.heroBgLastTs = 0;
        state.heroBgRaf = global.requestAnimationFrame(stepHeroBgLoop);
      }
    } else if (state.heroBgRaf) {
      global.cancelAnimationFrame(state.heroBgRaf);
      state.heroBgRaf = null;
      state.heroBgLastTs = 0;
    }
  }

  function applyHeroScrollFrame(p) {
    var bgCanvas = $('hero-bg-canvas');
    var introLayer = $('hero-intro-layer');
    var anchor = $('hero-brand-anchor');
    var lockup = $('hero-brand-lockup');
    var copy = $('hero-editorial-copy');
    var cue = $('hero-scroll-cue');
    var wbLayer = $('hero-workbench-layer');
    var wbTarget = $('wb-brand-target');

    syncHeaderScrollState(p);

    if (!isStickyHeroEnabled()) {
      if (bgCanvas) {
        bgCanvas.style.opacity = '';
        bgCanvas.style.transform = '';
      }
      syncHeroBgLoop(false);
      if (anchor) { anchor.style.width = ''; anchor.style.height = ''; }
      if (lockup) {
        lockup.style.transform = '';
        lockup.style.opacity = '';
      }
      if (copy) { copy.style.transform = ''; copy.style.opacity = ''; }
      if (cue) { cue.style.opacity = ''; cue.style.visibility = ''; }
      if (wbLayer) {
        wbLayer.style.transform = '';
        wbLayer.style.opacity = '';
        wbLayer.classList.add('is-interactive');
      }
      if (wbTarget) wbTarget.style.opacity = '1';
      if (!state.wbAutoStarted) {
        state.wbAutoStarted = true;
        if (prefersReducedMotion()) {
          jumpToAct(3, { autoplay: false, immediate: true });
        } else {
          startCaseReplay(state.caseId);
        }
      }
      return;
    }

    /* 1. Flowing sinogram canvas expands gently & dissolves (0 -> 0.30, linear, x1.06) */
    var rT = clamp01(p / 0.30);
    if (bgCanvas) {
      bgCanvas.style.opacity = String((1 - rT).toFixed(3));
      bgCanvas.style.transform = 'scale(' + (1 + 0.06 * rT).toFixed(4) + ')';
    }
    syncHeroBgLoop(false);

    /* 2. Editorial copy lifts & dissolves (0 -> 0.22, easeInCubic, -20px) */
    var cT = easeInCubic(clamp01(p / 0.22));
    if (copy) {
      copy.style.opacity = String((1 - cT).toFixed(3));
      copy.style.transform = 'translate3d(0, ' + (-20 * cT).toFixed(1) + 'px, 0)';
    }

    /* 3. Bottom scroll cue exits immediately on first scroll (0 -> 0.06) */
    var qT = clamp01(p / 0.06);
    if (cue) {
      cue.style.opacity = String((1 - qT).toFixed(3));
      cue.style.visibility = qT >= 0.99 ? 'hidden' : 'visible';
    }

    /* 4. Workbench rises (0.08 -> 0.58) with crisp early opacity (0.08 -> 0.26) */
    var wRaw = clamp01((p - 0.08) / 0.50);
    var wT = easeInOutCubic(wRaw);
    if (wbLayer) {
      var ty = (1 - wT) * 64;
      var sc = 0.94 + 0.06 * wT;
      wbLayer.style.opacity = clamp01((p - 0.08) / 0.18).toFixed(3);
      wbLayer.style.transform = 'translate3d(0, ' + ty.toFixed(1) + 'px, 0) scale(' + sc.toFixed(4) + ')';
      wbLayer.classList.toggle('is-interactive', p >= 0.58);
    }

    if (introLayer) {
      introLayer.classList.toggle('is-passthrough', p >= 0.24);
    }

    /* 5. Top-layer (z-index: 20) single-rigid-body arc flight (0.16 -> 0.66) + log scaling */
    var dRaw = clamp01((p - 0.16) / 0.50);
    var xT = easeInOutCubic(dRaw);
    var yT = easeInOutSine(Math.min(1, dRaw * 1.12));
    var m = state.dockMetrics;
    var curCx = m.fromCx + (m.toCx - m.fromCx) * xT;
    var curCy = m.fromCy + (m.toCy - m.fromCy) * yT;
    var curS = Math.exp(Math.log(m.scale) * xT);
    var handT = clamp01((p - 0.60) / 0.10);

    if (lockup) {
      var tx = curCx - m.lw * 0.5;
      var tyL = curCy - m.lh * 0.5;
      lockup.style.transform = 'translate3d(' + tx.toFixed(1) + 'px, ' + tyL.toFixed(1) + 'px, 0) scale(' + curS.toFixed(4) + ')';
      lockup.style.opacity = String((1 - handT).toFixed(3));
    }

    if (wbTarget) {
      wbTarget.style.opacity = String(handT.toFixed(3));
      if (handT >= 0.95 && !state.dockPulsed) {
        state.dockPulsed = true;
        wbTarget.classList.add('is-dock-pulse');
        introPool.after(function () {
          wbTarget.classList.remove('is-dock-pulse');
        }, 360);
      } else if (handT < 0.4) {
        state.dockPulsed = false;
        wbTarget.classList.remove('is-dock-pulse');
      }
    }

    /* 6. Auto-trigger replay at p >= 0.70 (+120ms) leaving 30% sticky dwell to watch */
    if (p >= 0.70 && !state.wbAutoStarted) {
      state.wbAutoStarted = true;
      wbPool.after(function () {
        startCaseReplay(state.caseId);
      }, 120);
    }
  }

  function tickHeroScroll(ts) {
    state.scrollRaf = null;
    var dt = scrollLastTs ? Math.min(48, ts - scrollLastTs) : 16.7;
    scrollLastTs = ts;
    var diff = state.scrollTargetP - state.scrollCurrentP;
    if (Math.abs(diff) < 0.0008) {
      state.scrollCurrentP = state.scrollTargetP;
      scrollLastTs = 0;
      applyHeroScrollFrame(state.scrollCurrentP);
      return;
    }
    state.scrollCurrentP += diff * (1 - Math.exp(-dt / 85));
    applyHeroScrollFrame(state.scrollCurrentP);
    state.scrollRaf = global.requestAnimationFrame(tickHeroScroll);
  }

  function syncHeroScroll(immediate) {
    state.scrollTargetP = computeHeroTargetProgress();
    if (immediate || !isStickyHeroEnabled()) {
      if (state.scrollRaf !== null) {
        global.cancelAnimationFrame(state.scrollRaf);
        state.scrollRaf = null;
      }
      scrollLastTs = 0;
      state.scrollCurrentP = state.scrollTargetP;
      applyHeroScrollFrame(state.scrollCurrentP);
      return;
    }
    if (state.scrollRaf === null) {
      scrollLastTs = 0;
      state.scrollRaf = global.requestAnimationFrame(tickHeroScroll);
    }
  }

  function scrollToWorkbench() {
    var scene = $('demo');
    var sticky = $('hero-sticky');
    if (!scene || !sticky) return;
    if (!isStickyHeroEnabled()) {
      var frame = $('workbench-frame');
      if (frame) frame.scrollIntoView({ behavior: prefersReducedMotion() ? 'auto' : 'smooth', block: 'center' });
      return;
    }
    var headerEl = $('site-header');
    var headerH = headerEl ? headerEl.offsetHeight : 62;
    var sceneTopDoc = scene.getBoundingClientRect().top + global.scrollY;
    var maxScroll = Math.max(0, scene.offsetHeight - sticky.offsetHeight);
    /* Land at p ≈ 0.82 inside the sticky dwell window so replay plays while pinned */
    global.scrollTo({
      top: Math.max(0, Math.round(sceneTopDoc - headerH + maxScroll * 0.82)),
      behavior: 'smooth'
    });
  }

  function replayHeroIntro() {
    global.scrollTo({ top: 0, behavior: prefersReducedMotion() ? 'auto' : 'smooth' });
    if (prefersReducedMotion()) return;
    introPool.clear();
    var wbTarget = $('wb-brand-target');
    if (wbTarget) wbTarget.classList.remove('is-dock-pulse');
    state.dockPulsed = false;
    var lockup = $('hero-brand-lockup');
    var copy = $('hero-editorial-copy');
    var cue = $('hero-scroll-cue');
    if (lockup) lockup.classList.add('is-resetting');
    if (copy) copy.classList.add('is-resetting');
    if (cue) cue.classList.add('is-resetting');

    var startedAt = Date.now();
    var frames = 0;
    function waitUntilReady() {
      frames++;
      var elapsed = Date.now() - startedAt;
      var atTop = (global.scrollY || 0) <= 8;
      var heroReady = !isStickyHeroEnabled() || state.scrollCurrentP <= 0.04;
      if ((frames >= 2 && atTop && heroReady) || elapsed >= 900) {
        if (lockup) { void lockup.offsetWidth; lockup.classList.remove('is-resetting'); }
        if (copy) { void copy.offsetWidth; copy.classList.remove('is-resetting'); }
        if (cue) { void cue.offsetWidth; cue.classList.remove('is-resetting'); }
        return;
      }
      introPool.raf(waitUntilReady);
    }
    introPool.raf(waitUntilReady);
  }

  /* =========================================================================
   * 2. Authentic 2-Case Conversational Workbench Engine
   *    - Case 1 (ct): Real LoDoPaB-CT 60-view benchmark with live Iter 1 -> 40
   *    - Case 2 (search): Zero-Key arXiv + GitHub DPS retrieval & hover-bridged citations
   * ========================================================================= */
  function getCase() {
    return DATA.cases[state.caseId] || DATA.cases.ct;
  }

  function makeWbIcon(kind, size) {
    var sz = size || 12;
    var svg = svgEl('svg', {
      viewBox: '0 0 24 24',
      width: sz,
      height: sz,
      fill: 'none',
      stroke: 'currentColor',
      'stroke-width': 1.85,
      'stroke-linecap': 'round',
      'stroke-linejoin': 'round',
      'aria-hidden': 'true'
    });
    if (kind === 'check') {
      svg.appendChild(svgEl('polyline', { points: '20 6 9 17 4 12' }));
    } else if (kind === 'globe') {
      svg.appendChild(svgEl('circle', { cx: 12, cy: 12, r: 9.5 }));
      svg.appendChild(svgEl('path', { d: 'M2.5 12h19' }));
      svg.appendChild(svgEl('path', { d: 'M12 2.5a14.5 14.5 0 0 1 0 19 14.5 14.5 0 0 1 0-19' }));
    } else if (kind === 'flask') {
      svg.appendChild(svgEl('path', { d: 'M10 2v7.527a2 2 0 0 1-.211.896L4.72 20.55a1 1 0 0 0 .9 1.45h12.76a1 1 0 0 0 .9-1.45l-5.069-10.127A2 2 0 0 1 14 9.527V2' }));
      svg.appendChild(svgEl('path', { d: 'M8.5 2h7' }));
      svg.appendChild(svgEl('path', { d: 'M7 16h10' }));
    } else if (kind === 'search') {
      svg.appendChild(svgEl('circle', { cx: 11, cy: 11, r: 8 }));
      svg.appendChild(svgEl('path', { d: 'm21 21-4.3-4.3' }));
    } else if (kind === 'book') {
      svg.appendChild(svgEl('path', { d: 'M2 4h7a4 4 0 0 1 4 4v12a3 3 0 0 0-3-3H2z' }));
      svg.appendChild(svgEl('path', { d: 'M22 4h-7a4 4 0 0 0-4 4v12a3 3 0 0 1 3-3h8z' }));
    } else if (kind === 'code') {
      svg.appendChild(svgEl('polyline', { points: '16 18 22 12 16 6' }));
      svg.appendChild(svgEl('polyline', { points: '8 6 2 12 8 18' }));
    } else if (kind === 'ext') {
      svg.appendChild(svgEl('path', { d: 'M7 17 17 7' }));
      svg.appendChild(svgEl('path', { d: 'M8 7h9v9' }));
    }
    return svg;
  }

  function setWorkbenchFocus(mode) {
    var frame = $('workbench-frame');
    if (frame) frame.setAttribute('data-focus', mode);
  }

  function scrollStreamToBottom() {
    var streamBody = $('wb-stream-body');
    if (streamBody) {
      streamBody.scrollTop = streamBody.scrollHeight;
    }
  }

  function setRailTab(tabId) {
    state.railTab = tabId === 'code' ? 'code' : 'experiments';
    var expTab = $('wb-rail-tab-exp');
    var codeTab = $('wb-rail-tab-code');
    var expPanel = $('wb-rail-panel-exp');
    var codePanel = $('wb-rail-panel-code');
    var isExp = state.railTab === 'experiments';

    if (expTab) {
      expTab.classList.toggle('is-active', isExp);
      expTab.setAttribute('aria-selected', isExp ? 'true' : 'false');
    }
    if (codeTab) {
      codeTab.classList.toggle('is-active', !isExp);
      codeTab.setAttribute('aria-selected', !isExp ? 'true' : 'false');
    }
    if (expPanel) expPanel.hidden = !isExp;
    if (codePanel) codePanel.hidden = isExp;

    if (isExp) {
      wbPool.raf(renderVisuals);
    }
  }

  function setTraceOpen(open) {
    state.traceOpen = !!open;
    var group = $('wb-trace-group');
    var toggle = $('wb-trace-toggle');
    if (group) group.classList.toggle('is-open', state.traceOpen);
    if (toggle) toggle.setAttribute('aria-expanded', state.traceOpen ? 'true' : 'false');
  }

  function alignCitePopover(anchorEl) {
    if (!anchorEl) return;
    var stream = $('wb-stream-body');
    if (!stream) return;
    var sRect = stream.getBoundingClientRect();
    var aRect = anchorEl.getBoundingClientRect();
    var leftSpace = aRect.left - sRect.left;
    var rightSpace = sRect.right - aRect.right;
    anchorEl.classList.remove('is-align-left', 'is-align-right');
    if (leftSpace < 142) {
      anchorEl.classList.add('is-align-left');
    } else if (rightSpace < 142) {
      anchorEl.classList.add('is-align-right');
    }
  }

  function setActiveCitation(idx) {
    state.activeCiteIdx = idx === null || idx === undefined ? null : Number(idx);
    var targets = document.querySelectorAll('.web-cite-sup, .web-cite-pill, .wb-source-card[data-cite-index]');
    for (var i = 0; i < targets.length; i++) {
      var el = targets[i];
      var match = state.activeCiteIdx !== null && Number(el.getAttribute('data-cite-index')) === state.activeCiteIdx;
      el.classList.toggle('is-highlighted', match);
    }
  }

  function buildCitePopover(cite) {
    var pop = document.createElement('a');
    pop.className = 'web-cite-popover';
    pop.href = cite.url;
    pop.target = '_blank';
    pop.rel = 'noopener noreferrer';
    pop.setAttribute('data-cite-index', String(cite.index));

    var head = document.createElement('span');
    head.className = 'web-cite-popover-head';

    var num = document.createElement('span');
    num.className = 'web-cite-popover-num';
    num.textContent = '[' + cite.index + ']';

    var meta = document.createElement('span');
    meta.className = 'web-cite-popover-meta';
    meta.textContent = cite.meta;

    var ext = makeWbIcon('ext', 11);
    ext.setAttribute('class', 'web-cite-popover-arrow');

    head.appendChild(num);
    head.appendChild(meta);
    head.appendChild(ext);

    var title = document.createElement('span');
    title.className = 'web-cite-popover-title';
    title.textContent = cite.title;

    var author = document.createElement('span');
    author.className = 'web-cite-popover-author';
    author.textContent = cite.shortAuthor;

    pop.appendChild(head);
    pop.appendChild(title);
    pop.appendChild(author);
    return pop;
  }

  function bindCitationHighlight(anchorEl, citeIndex) {
    anchorEl.addEventListener('mouseenter', function () {
      alignCitePopover(anchorEl);
      setActiveCitation(citeIndex);
    });
    anchorEl.addEventListener('mouseleave', function () {
      setActiveCitation(null);
    });
    anchorEl.addEventListener('focusin', function () {
      alignCitePopover(anchorEl);
      setActiveCitation(citeIndex);
    });
    anchorEl.addEventListener('focusout', function (e) {
      if (!e.relatedTarget || !anchorEl.contains(e.relatedTarget)) {
        setActiveCitation(null);
      }
    });
  }

  function renderSegmentedProse(el, segments, citationsMap) {
    if (!el) return;
    el.textContent = '';
    for (var i = 0; i < segments.length; i++) {
      var seg = segments[i];
      if (seg.cite) {
        var cite = citationsMap[seg.cite];
        if (!cite) continue;
        var anchor = document.createElement('span');
        anchor.className = 'web-cite-anchor';
        anchor.setAttribute('data-cite-index', String(cite.index));

        var sup = document.createElement('a');
        sup.className = 'web-cite-sup';
        sup.href = cite.url;
        sup.target = '_blank';
        sup.rel = 'noopener noreferrer';
        sup.setAttribute('data-cite-index', String(cite.index));
        sup.setAttribute('aria-label', '[' + cite.index + '] ' + cite.title);
        sup.textContent = String(cite.index);

        anchor.appendChild(sup);
        anchor.appendChild(buildCitePopover(cite));
        bindCitationHighlight(anchor, cite.index);
        el.appendChild(anchor);
      } else if (seg.code) {
        var code = document.createElement('code');
        code.textContent = seg.text;
        el.appendChild(code);
      } else if (seg.strong) {
        var st = document.createElement('strong');
        st.textContent = seg.text;
        el.appendChild(st);
      } else if (seg.text) {
        el.appendChild(document.createTextNode(seg.text));
      }
    }
  }

  function renderTracePanel(c, opts) {
    var o = opts || {};
    var lang = state.lang;
    var iconWrap = $('wb-trace-icon');
    var titleEl = $('wb-trace-title');
    var elapsedEl = $('wb-trace-elapsed');
    var bodyEl = $('wb-trace-body');
    if (!bodyEl) return;

    var isDone = o.done !== undefined ? !!o.done : state.traceDone;
    var showFetches = o.showFetches !== undefined ? !!o.showFetches : state.traceHasFetches;

    if (iconWrap) {
      iconWrap.textContent = '';
      iconWrap.appendChild(makeWbIcon(c.kind === 'research' ? 'globe' : (isDone ? 'check' : 'flask'), 11));
    }
    if (titleEl) {
      titleEl.textContent = pickText(isDone ? c.trace.doneSummary : c.trace.runningLabel, lang);
    }
    if (elapsedEl) {
      elapsedEl.textContent = isDone ? c.trace.elapsed : '…';
    }

    bodyEl.textContent = '';

    if (c.kind === 'experiment') {
      var cat = document.createElement('div');
      cat.className = 'wb-trace-catalog';

      var metaRow = document.createElement('div');
      metaRow.className = 'wb-trace-meta-row';

      var repoChip = document.createElement('span');
      repoChip.className = 'wb-repo-chip';
      repoChip.textContent = c.trace.library;
      metaRow.appendChild(repoChip);

      var contracts = document.createElement('div');
      contracts.className = 'wb-solver-chips';
      for (var ci = 0; ci < c.trace.contractChips.length; ci++) {
        var cc = document.createElement('span');
        cc.className = 'wb-contract-chip';
        cc.textContent = c.trace.contractChips[ci];
        contracts.appendChild(cc);
      }
      metaRow.appendChild(contracts);
      cat.appendChild(metaRow);

      var solverWrap = document.createElement('div');
      solverWrap.className = 'wb-solver-chips';
      for (var si = 0; si < c.trace.solvers.length; si++) {
        var sc = document.createElement('span');
        sc.className = 'wb-solver-chip' + (o.animateChips && !prefersReducedMotion() ? ' is-entering' : '');
        sc.textContent = c.trace.solvers[si];
        solverWrap.appendChild(sc);
      }
      cat.appendChild(solverWrap);

      var note = document.createElement('p');
      note.className = 'wb-trace-note';
      note.textContent = pickText(c.trace.note, lang);
      cat.appendChild(note);

      bodyEl.appendChild(cat);
      return;
    }

    /* Case 2: Structured web_search card + web_fetch public source cards */
    var scData = c.trace.searchCard;
    var sCard = document.createElement('div');
    sCard.className = 'wb-search-card' + (o.animateSearch && !prefersReducedMotion() ? ' is-entering' : '');

    var sHead = document.createElement('div');
    sHead.className = 'wb-tool-head';

    var sTag = document.createElement('span');
    sTag.className = 'wb-tool-tag';
    sTag.appendChild(makeWbIcon('search', 10));
    sTag.appendChild(document.createTextNode(scData.tool));

    var sBadge = document.createElement('span');
    sBadge.className = 'wb-tool-badge';
    sBadge.textContent = pickText(scData.badge, lang);

    sHead.appendChild(sTag);
    sHead.appendChild(sBadge);
    sCard.appendChild(sHead);

    var sQuery = document.createElement('p');
    sQuery.className = 'wb-search-query';
    sQuery.textContent = '"' + scData.query + '"';
    sCard.appendChild(sQuery);

    var hitsList = document.createElement('div');
    hitsList.className = 'wb-search-hits';
    for (var hi = 0; hi < scData.hits.length; hi++) {
      var hItem = scData.hits[hi];
      var row = document.createElement('div');
      row.className = 'wb-search-hit';
      var hTag = document.createElement('span');
      hTag.className = 'wb-hit-tag';
      hTag.textContent = hItem.tag;
      var hTitle = document.createElement('span');
      hTitle.className = 'wb-hit-title';
      hTitle.textContent = hItem.title;
      var hId = document.createElement('span');
      hId.className = 'wb-hit-id';
      hId.textContent = hItem.id;
      row.appendChild(hTag);
      row.appendChild(hTitle);
      row.appendChild(hId);
      hitsList.appendChild(row);
    }
    sCard.appendChild(hitsList);
    bodyEl.appendChild(sCard);

    if (showFetches) {
      var openLbl = DATA.t(lang, 'wb.openOriginal') || 'Open source';
      for (var fi = 0; fi < c.trace.fetchCards.length; fi++) {
        var fc = c.trace.fetchCards[fi];
        var fCard = document.createElement('div');
        fCard.className = 'wb-fetch-card' + (o.animateFetches && !prefersReducedMotion() ? ' is-entering' : '');

        var fHead = document.createElement('div');
        fHead.className = 'wb-fetch-head';

        var fSrc = document.createElement('span');
        fSrc.className = 'wb-fetch-source-type';
        fSrc.appendChild(makeWbIcon(fc.kind === 'code' ? 'code' : 'book', 10));
        fSrc.appendChild(document.createTextNode(fc.sourceType));

        var fLoc = document.createElement('span');
        fLoc.className = 'wb-fetch-locator';
        fLoc.textContent = fc.locator;

        var fLink = document.createElement('a');
        fLink.className = 'wb-fetch-link';
        fLink.href = fc.url;
        fLink.target = '_blank';
        fLink.rel = 'noopener noreferrer';
        fLink.textContent = openLbl;
        fLink.appendChild(makeWbIcon('ext', 10));

        fHead.appendChild(fSrc);
        fHead.appendChild(fLoc);
        fHead.appendChild(fLink);
        fCard.appendChild(fHead);

        var fEx = document.createElement('p');
        fEx.className = 'wb-fetch-excerpt';
        fEx.textContent = pickText(fc.excerpt, lang);
        fCard.appendChild(fEx);

        bodyEl.appendChild(fCard);
      }
    }
  }

  function renderCtMetricsTables(progress, justDoneId) {
    var ctCase = DATA.cases.ct;
    var rows = ctCase.experimentCard.rows;
    var lang = state.lang;
    var p = typeof progress === 'number' ? progress : state.solveProgress;

    var expTbody = $('wb-exp-tbody');
    var railTbody = $('wb-rail-metrics-body');
    var iterBadge = $('wb-iter-readout');

    if (iterBadge) {
      var curIter = p >= 0.995 ? 40 : Math.max(1, Math.round(1 + 39 * p));
      iterBadge.textContent = 'Iter ' + curIter + ' / 40';
    }

    if (expTbody) {
      expTbody.textContent = '';
      for (var i = 0; i < rows.length; i++) {
        var r = rows[i];
        var ready = p >= r.revealAt;
        var tr = document.createElement('tr');
        if (!ready) tr.className = 'is-pending';

        var tdM = document.createElement('td');
        tdM.textContent = r.method;
        tr.appendChild(tdM);

        var tdPsnr = document.createElement('td');
        tdPsnr.className = 'is-num' + (ready && r.bestPsnr ? ' wb-metric-best' : '');
        tdPsnr.textContent = ready ? (r.psnr + ' dB') : '—';
        tr.appendChild(tdPsnr);

        var tdSsim = document.createElement('td');
        tdSsim.className = 'is-num' + (ready && r.bestSsim ? ' wb-metric-best' : '');
        tdSsim.textContent = ready ? r.ssim : '—';
        tr.appendChild(tdSsim);

        var tdRmse = document.createElement('td');
        tdRmse.className = 'is-num' + (ready && r.bestRmse ? ' wb-metric-best' : '');
        tdRmse.textContent = ready ? r.rmse : '—';
        tr.appendChild(tdRmse);

        var tdSt = document.createElement('td');
        tdSt.className = 'is-right';
        var chip = document.createElement('span');
        chip.className = 'wb-stop-chip' + (ready ? ' is-valid' : '');
        chip.textContent = ready ? pickText(r.stopShort, lang) : (lang === 'zh' ? '求解中…' : 'solving…');
        tdSt.appendChild(chip);
        tr.appendChild(tdSt);

        expTbody.appendChild(tr);
      }
    }

    if (railTbody) {
      railTbody.textContent = '';
      for (var j = 0; j < rows.length; j++) {
        var rr = rows[j];
        var isReady = p >= rr.revealAt;
        var rTr = document.createElement('tr');
        if (!isReady) rTr.className = 'is-pending';
        else if (justDoneId && justDoneId === rr.id) rTr.className = 'is-just-done';

        var rM = document.createElement('td');
        rM.textContent = rr.method;
        rTr.appendChild(rM);

        var rRmse = document.createElement('td');
        rRmse.className = 'is-num' + (isReady && rr.bestRmse ? ' wb-metric-best' : '');
        rRmse.textContent = isReady ? rr.rmse : '—';
        rTr.appendChild(rRmse);

        var rPsnr = document.createElement('td');
        rPsnr.className = 'is-num' + (isReady && rr.bestPsnr ? ' wb-metric-best' : '');
        rPsnr.textContent = isReady ? rr.psnr : '—';
        rTr.appendChild(rPsnr);

        var rSsim = document.createElement('td');
        rSsim.className = 'is-num' + (isReady && rr.bestSsim ? ' wb-metric-best' : '');
        rSsim.textContent = isReady ? rr.ssim : '—';
        rTr.appendChild(rSsim);

        railTbody.appendChild(rTr);
      }
    }
  }

  function renderCtCompareToggle() {
    var btns = document.querySelectorAll('#wb-ct-compare-toggle .seg-btn');
    var activeMethod = state.ctMethod === 'fbp' ? 'fbp' : 'tvfista';
    for (var i = 0; i < btns.length; i++) {
      var m = btns[i].getAttribute('data-ct-method');
      var isAct = m === activeMethod;
      btns[i].classList.toggle('is-active', isAct);
      btns[i].setAttribute('aria-pressed', isAct ? 'true' : 'false');
    }
  }

  function renderRailCodePanel(c, opts) {
    var o = opts || {};
    var lang = state.lang;
    var headingEl = $('wb-rail-code-heading');
    var countEl = $('wb-rail-code-count');
    var listEl = $('wb-rail-code-list');
    var receiptEl = $('wb-rail-receipt-text');
    if (!listEl) return;

    listEl.textContent = '';

    if (c.kind === 'research' && c.sourceSlices) {
      if (headingEl) headingEl.textContent = DATA.t(lang, 'wb.sourcesVerifiedTitle');
      if (countEl) countEl.textContent = lang === 'zh' ? (c.sourceSlices.length + ' 处来源') : (c.sourceSlices.length + ' sources');
      if (receiptEl) receiptEl.textContent = DATA.t(lang, 'wb.sourcesReceiptLabel');

      for (var i = 0; i < c.sourceSlices.length; i++) {
        var sl = c.sourceSlices[i];
        var card = document.createElement('a');
        card.className = 'wb-source-card' + (o.animate && !prefersReducedMotion() ? ' is-entering' : '');
        card.href = sl.url;
        card.target = '_blank';
        card.rel = 'noopener noreferrer';
        card.setAttribute('data-cite-index', String(sl.citeIndex));

        var head = document.createElement('div');
        head.className = 'wb-source-head';

        var bGroup = document.createElement('span');
        bGroup.className = 'wb-source-badge-group';

        var num = document.createElement('span');
        num.className = 'wb-source-num';
        num.textContent = '[' + sl.citeIndex + ']';

        var loc = document.createElement('span');
        loc.className = 'wb-source-locator';
        loc.textContent = sl.badge;

        bGroup.appendChild(num);
        bGroup.appendChild(loc);

        var host = document.createElement('span');
        host.className = 'wb-source-host';
        host.textContent = sl.host + ' ↗';

        head.appendChild(bGroup);
        head.appendChild(host);

        var title = document.createElement('span');
        title.className = 'wb-source-title';
        title.textContent = pickText(sl.title, lang);

        var ex = document.createElement('p');
        ex.className = 'wb-source-excerpt' + (sl.isCode ? ' is-code' : '');
        ex.textContent = pickText(sl.excerpt, lang);

        card.appendChild(head);
        card.appendChild(title);
        card.appendChild(ex);

        (function (idx) {
          card.addEventListener('mouseenter', function () { setActiveCitation(idx); });
          card.addEventListener('mouseleave', function () { setActiveCitation(null); });
          card.addEventListener('focus', function () { setActiveCitation(idx); });
          card.addEventListener('blur', function () { setActiveCitation(null); });
        })(sl.citeIndex);

        listEl.appendChild(card);
      }
      return;
    }

    /* Case 1 read-only command verification log when user clicks Code & Commands tab */
    var cmds = (c.codeCommands || []);
    if (headingEl) headingEl.textContent = lang === 'zh' ? '只读求解命令与核验' : 'Read-only solver logs';
    if (countEl) countEl.textContent = lang === 'zh' ? (cmds.length + ' 条记录') : (cmds.length + ' checks');
    if (receiptEl) receiptEl.textContent = lang === 'zh' ? 'imaging-lab · 真值目录隔离回执' : 'imaging-lab · Isolated evaluation receipt';

    for (var k = 0; k < cmds.length; k++) {
      var cmd = cmds[k];
      var box = document.createElement('div');
      box.className = 'wb-source-card';

      var cHead = document.createElement('div');
      cHead.className = 'wb-source-head';
      var cLoc = document.createElement('span');
      cLoc.className = 'wb-source-locator';
      cLoc.textContent = cmd.badge;
      var cMeta = document.createElement('span');
      cMeta.className = 'wb-source-host';
      cMeta.textContent = cmd.meta;
      cHead.appendChild(cLoc);
      cHead.appendChild(cMeta);

      var cTitle = document.createElement('span');
      cTitle.className = 'wb-source-title';
      cTitle.textContent = cmd.title;

      var cSnip = document.createElement('pre');
      cSnip.className = 'wb-source-excerpt is-code';
      cSnip.textContent = cmd.snippet;

      box.appendChild(cHead);
      box.appendChild(cTitle);
      box.appendChild(cSnip);
      listEl.appendChild(box);
    }
  }

  function renderReplyBlock(c) {
    var lang = state.lang;
    var leadEl = $('wb-reply-lead');
    var mathEl = $('wb-reply-math');
    var concEl = $('wb-reply-conclusion');
    var divEl = $('wb-cite-divider');
    var dockEl = $('wb-cite-dock');
    var copyLbl = $('wb-copy-reply-label');

    if (copyLbl) copyLbl.textContent = DATA.t(lang, 'wb.copyReply');

    /* Pre-rendered static KaTeX display formula (trusted build output from generate_site_math.mjs) */
    if (mathEl) {
      var fObj = MATH.workbench && c.reply && c.reply.formulaKey ? MATH.workbench[c.reply.formulaKey] : null;
      if (fObj && fObj.equationHtml) {
        mathEl.innerHTML = fObj.equationHtml;
        mathEl.hidden = false;
      } else {
        mathEl.textContent = '';
        mathEl.hidden = true;
      }
    }

    if (c.kind === 'research' && c.citations) {
      var citeMap = {};
      for (var i = 0; i < c.citations.length; i++) {
        citeMap[c.citations[i].index] = c.citations[i];
      }
      renderSegmentedProse(leadEl, pickText(c.reply.leadSegments, lang) || [], citeMap);
      renderSegmentedProse(concEl, pickText(c.reply.bodySegments, lang) || [], citeMap);

      if (divEl) divEl.hidden = false;
      if (dockEl) {
        dockEl.textContent = '';
        for (var j = 0; j < c.citations.length; j++) {
          var cite = c.citations[j];
          var wrap = document.createElement('span');
          wrap.className = 'web-cite-pill-anchor';
          wrap.setAttribute('data-cite-index', String(cite.index));

          var pill = document.createElement('a');
          pill.className = 'web-cite-pill';
          pill.href = cite.url;
          pill.target = '_blank';
          pill.rel = 'noopener noreferrer';
          pill.setAttribute('data-cite-index', String(cite.index));
          pill.setAttribute('aria-label', '[' + cite.index + '] ' + cite.title);

          pill.appendChild(makeWbIcon(cite.kind === 'code' ? 'code' : 'book', 11));
          var numSpan = document.createElement('span');
          numSpan.textContent = String(cite.index);
          pill.appendChild(numSpan);
          var extIcon = makeWbIcon('ext', 10);
          extIcon.setAttribute('class', 'web-cite-pill-ext');
          pill.appendChild(extIcon);

          wrap.appendChild(pill);
          wrap.appendChild(buildCitePopover(cite));
          bindCitationHighlight(wrap, cite.index);
          dockEl.appendChild(wrap);
        }
      }
      return;
    }

    if (leadEl) leadEl.textContent = pickText(c.reply.lead, lang);
    if (concEl) concEl.textContent = pickText(c.reply.conclusion, lang);
    if (divEl) divEl.hidden = true;
    if (dockEl) dockEl.textContent = '';
  }

  function updateStageStrip(activeIdx) {
    var segs = document.querySelectorAll('#wb-stage-strip .wb-stage-seg');
    var labels = DATA.t(state.lang, 'wb.stages') || ['Prepare', 'Solve', 'Evaluate', 'Panels'];
    for (var i = 0; i < segs.length; i++) {
      segs[i].classList.remove('is-active', 'is-done');
      if (activeIdx >= 4 || i < activeIdx) {
        segs[i].classList.add('is-done');
      } else if (i === activeIdx) {
        segs[i].classList.add('is-active');
      }
      var lbl = segs[i].querySelector('.wb-stage-lbl');
      if (lbl && labels[i]) lbl.textContent = labels[i];
    }

    var statusEl = $('wb-exp-status');
    var expCard = $('wb-exp-card');
    var ctCase = DATA.cases.ct;
    if (statusEl) {
      statusEl.textContent = activeIdx >= 4
        ? pickText(ctCase.experimentCard.statusDone, state.lang)
        : pickText(ctCase.experimentCard.statusRunning, state.lang);
    }
    if (expCard) {
      expCard.classList.toggle('is-running', activeIdx >= 0 && activeIdx < 4);
    }
  }

  function setArchivePulse(saved, pulse) {
    state.archiveSaved = !!saved;
    var navArc = $('wb-nav-archive');
    var badge = $('wb-archive-pulse');
    if (navArc) navArc.classList.toggle('is-highlighted', state.archiveSaved);
    if (badge) {
      badge.classList.toggle('is-hidden', !state.archiveSaved);
      badge.classList.remove('is-pulsing');
      if (state.archiveSaved && pulse && !prefersReducedMotion()) {
        void badge.offsetWidth;
        badge.classList.add('is-pulsing');
      }
    }
  }

  function renderCaseStaticShell() {
    var c = getCase();
    var lang = state.lang;

    var openKbd = $('wb-open-kbd');
    if (openKbd) openKbd.textContent = state.detectedOs === 'macos' ? '⌘O' : 'Ctrl+O';

    var sessionBtns = document.querySelectorAll('.wb-session-btn');
    for (var i = 0; i < sessionBtns.length; i++) {
      var btn = sessionBtns[i];
      var cid = btn.getAttribute('data-case-trigger');
      var cObj = DATA.cases[cid];
      btn.classList.toggle('is-active', cid === state.caseId);
      if (cObj) {
        var nameSpan = btn.querySelector('.wb-session-name');
        if (nameSpan) nameSpan.textContent = pickText(cObj.shortSessionName, lang);
      }
    }

    var projEl = $('wb-project-name');
    if (projEl) projEl.textContent = c.projectName;

    var titleEl = $('wb-session-title');
    if (titleEl) titleEl.textContent = pickText(c.sessionTitle, lang);

    var thinkingLbl = $('wb-thinking-label');
    if (thinkingLbl) thinkingLbl.textContent = pickText(c.thinkingText, lang);

    var ctCase = DATA.cases.ct;
    var dsEl = $('wb-exp-dataset');
    if (dsEl) dsEl.textContent = pickText(ctCase.experimentCard.datasetLine, lang);

    var metaEl = $('wb-field-meta');
    if (metaEl) metaEl.textContent = pickText(ctCase.fieldCaption, lang);

    /* Sync per-case Act pill labels */
    var actLabels = pickText(c.actLabels, lang) || [];
    var actBtns = document.querySelectorAll('.ctrl-pill[data-act]');
    for (var a = 0; a < actBtns.length; a++) {
      if (actLabels[a]) actBtns[a].textContent = actLabels[a];
    }

    updateStageStrip(state.stageIndex);
    renderTracePanel(c, { done: state.traceDone, showFetches: state.traceHasFetches });
    renderCtMetricsTables(state.solveProgress);
    renderCtCompareToggle();
    renderRailCodePanel(c);
    renderReplyBlock(c);
    setArchivePulse(state.archiveSaved, false);
  }

  function setActProgress(actNum, ratio) {
    var pill = document.querySelector('.ctrl-pill[data-act="' + actNum + '"]');
    if (pill) {
      pill.style.setProperty('--act-progress', clamp01(ratio).toFixed(3));
    }
  }

  function animateActProgress(actNum, durationMs, token) {
    var startTs = null;
    function step(ts) {
      if (token !== state.wbRunToken || !state.wbPlaying || state.act !== actNum) return;
      if (startTs === null) startTs = ts;
      var t = clamp01((ts - startTs) / durationMs);
      setActProgress(actNum, t);
      if (t < 1) wbPool.raf(step);
    }
    wbPool.raf(step);
  }

  function updateActPills() {
    var pills = document.querySelectorAll('.ctrl-pill[data-act]');
    for (var i = 0; i < pills.length; i++) {
      var a = Number(pills[i].getAttribute('data-act'));
      pills[i].classList.toggle('is-active', a === state.act);
      if (state.wbCompleted) {
        pills[i].style.setProperty('--act-progress', '1');
      } else if (a < state.act) {
        pills[i].style.setProperty('--act-progress', '1');
      } else if (a > state.act) {
        pills[i].style.setProperty('--act-progress', '0');
      } else if (!state.wbPlaying) {
        pills[i].style.setProperty('--act-progress', '1');
      }
    }

    var lbl = $('wb-play-pause-label');
    if (lbl) {
      if (state.wbPlaying) {
        lbl.textContent = DATA.t(state.lang, 'ctrl.pause');
      } else if (state.wbCompleted) {
        lbl.textContent = DATA.t(state.lang, 'ctrl.replay');
      } else {
        lbl.textContent = DATA.t(state.lang, 'ctrl.play');
      }
    }

    var sendBtn = $('wb-send-btn');
    if (sendBtn) {
      sendBtn.classList.toggle('is-playing', state.wbPlaying);
      sendBtn.setAttribute(
        'aria-label',
        DATA.t(state.lang, state.wbPlaying ? 'wb.composerStopAria' : 'wb.composerSendAria') || 'Send prompt'
      );
    }
  }

  function renderVisuals() {
    var svgEl = $('wb-trajectory-svg');
    var legendEl = $('wb-trajectory-legend');
    var canvasEl = $('wb-phantom-canvas');
    var ctCase = DATA.cases.ct;
    var domKey = ctCase.trajectories.defaultDomain;
    if (svgEl) {
      VISUALS.renderTrajectoryChart(svgEl, 'ct', {
        lang: state.lang,
        scale: state.scale,
        domainKey: domKey,
        progress: state.solveProgress,
        showInlineLegend: false
      });
    }
    if (legendEl) {
      VISUALS.renderTrajectoryLegend(legendEl, 'ct', {
        lang: state.lang,
        domainKey: domKey
      });
    }
    if (canvasEl) {
      VISUALS.renderPhantomCanvas(canvasEl, 'ct', state.solveProgress, state.lang, {
        ctMethod: state.ctMethod
      });
    }
  }

  function setContextUsage(pct) {
    state.contextPct = Math.max(0, Math.min(100, pct));
    var tipEl = $('wb-ctx-tooltip');
    var ringEl = $('wb-ctx-ring-fill');
    if (tipEl) {
      var prefix = DATA.t(state.lang, 'wb.composerContextTooltip') || 'Context window';
      tipEl.textContent = prefix + ' · ' + state.contextPct + '%';
    }
    if (ringEl) {
      var circ = 47.124;
      var offset = circ * (1 - state.contextPct / 100);
      ringEl.setAttribute('stroke-dashoffset', offset.toFixed(2));
    }
  }

  function renderComposerToolbar() {
    var models = DATA.t(state.lang, 'wb.composerModels') || ['Claude Sonnet 4.6 · High'];
    var policies = DATA.t(state.lang, 'wb.composerPolicies') || ['Ask-me'];
    var modelEl = $('wb-model-label');
    var policyEl = $('wb-policy-label');
    if (modelEl) modelEl.textContent = models[state.modelIdx % models.length];
    if (policyEl) policyEl.textContent = policies[state.policyIdx % policies.length];
    setContextUsage(state.contextPct);
  }

  function setComposerText(text, typing) {
    var comp = $('wb-composer');
    var textEl = $('wb-composer-text');
    var phEl = $('wb-composer-placeholder');
    var sendBtn = $('wb-send-btn');
    var hasText = !!(text && text.length > 0);
    if (textEl) textEl.textContent = text || '';
    if (phEl) phEl.classList.toggle('is-hidden', hasText || !!typing);
    if (comp) comp.classList.toggle('is-typing', !!typing);
    if (sendBtn) sendBtn.classList.toggle('is-ready', hasText && !state.wbPlaying);
  }

  function resetWorkbenchBlank(caseId) {
    wbPool.clear();
    state.caseId = DATA.cases[caseId] ? caseId : 'ct';
    var c = getCase();
    state.domainKey = c.trajectories ? c.trajectories.defaultDomain : 'line_integral';
    state.act = 0;
    state.stageIndex = -1;
    state.solveProgress = c.kind === 'experiment' ? 0.04 : 1;
    state.ctMethod = null;
    state.traceOpen = false;
    state.traceHasFetches = false;
    state.traceDone = false;
    state.wbPlaying = false;
    state.wbCompleted = false;
    state.archiveSaved = false;
    setActiveCitation(null);

    setRailTab(c.defaultRailTab || 'experiments');
    renderCaseStaticShell();
    renderComposerToolbar();
    setContextUsage(14);
    setComposerText('', false);

    var promptBubble = $('wb-prompt-bubble');
    var promptText = $('wb-prompt-text');
    if (promptBubble) {
      promptBubble.classList.add('is-collapsed');
      promptBubble.style.transition = '';
      promptBubble.style.transform = '';
      promptBubble.style.opacity = '';
    }
    if (promptText) promptText.textContent = '';

    var thinking = $('wb-thinking');
    if (thinking) {
      thinking.classList.add('is-collapsed');
      thinking.classList.remove('is-visible');
    }

    var traceGroup = $('wb-trace-group');
    if (traceGroup) {
      traceGroup.classList.add('is-collapsed');
      traceGroup.classList.remove('is-visible', 'is-open');
    }
    setTraceOpen(false);

    var expCard = $('wb-exp-card');
    var expTableWrap = $('wb-exp-table-wrap');
    if (expCard) {
      expCard.classList.add('is-collapsed');
      expCard.classList.remove('is-visible', 'is-running');
    }
    if (expTableWrap) expTableWrap.classList.add('is-collapsed');

    var replyBlock = $('wb-reply-block');
    if (replyBlock) {
      replyBlock.classList.add('is-collapsed');
      replyBlock.classList.remove('is-visible');
    }

    var navLibs = $('wb-nav-libraries');
    if (navLibs) navLibs.classList.remove('is-highlighted');
    setArchivePulse(false, false);

    setActProgress(1, 0);
    setActProgress(2, 0);
    setActProgress(3, 0);
    setWorkbenchFocus('idle');
    updateActPills();
    renderVisuals();
  }

  function animateSolveVisuals(durationMs, token, onDone) {
    var startTs = null;
    var fbpLit = false;
    var cglsLit = false;
    var tvLit = false;

    function tick(ts) {
      if (token !== state.wbRunToken || !state.wbPlaying) return;
      if (startTs === null) startTs = ts;
      var elapsed = ts - startTs;
      var raw = Math.min(1, elapsed / durationMs);
      var eased = 1 - Math.pow(1 - raw, 1.85);
      state.solveProgress = Math.max(0.04, eased);
      setActProgress(2, 0.12 + 0.74 * raw);

      var justDone = null;
      if (!fbpLit && state.solveProgress >= 0.14) { fbpLit = true; justDone = 'fbp'; }
      else if (!cglsLit && state.solveProgress >= 0.84) { cglsLit = true; justDone = 'cgls'; }
      else if (!tvLit && state.solveProgress >= 0.99) { tvLit = true; justDone = 'tvfista'; }

      renderCtMetricsTables(state.solveProgress, justDone);
      renderVisuals();

      if (raw < 1) {
        wbPool.raf(tick);
      } else {
        state.solveProgress = 1;
        setActProgress(2, 0.86);
        renderCtMetricsTables(1, 'tvfista');
        renderVisuals();
        if (onDone) onDone();
      }
    }
    wbPool.raf(tick);
  }

  function typeDelay(prev) {
    if (/[,，、;；]/.test(prev)) return 95;
    if (/[.。]/.test(prev)) return 130;
    if (prev === ' ') return 18 + Math.random() * 14;
    return 14 + Math.random() * 10;
  }

  function launchMessageFromComposerToTop(text, token, onLanded) {
    var compText = $('wb-composer-text');
    var sendBtn = $('wb-send-btn');
    var promptBubble = $('wb-prompt-bubble');
    var promptText = $('wb-prompt-text');
    if (!promptBubble || !promptText) {
      if (onLanded) onLanded();
      return;
    }

    var fromRect = compText ? compText.getBoundingClientRect() : null;

    if (sendBtn) {
      sendBtn.classList.add('is-pressed');
      wbPool.after(function () {
        sendBtn.classList.remove('is-pressed');
      }, 140);
    }

    if (compText) compText.classList.add('is-fading');

    wbPool.after(function () {
      if (token !== state.wbRunToken || !state.wbPlaying) return;
      if (compText) compText.classList.remove('is-fading');
      setComposerText('', false);
      promptText.textContent = text;
      promptBubble.classList.remove('is-collapsed');
      setContextUsage(19);

      if (fromRect && !prefersReducedMotion()) {
        var toRect = promptBubble.getBoundingClientRect();
        var dx = (fromRect.right - toRect.right);
        var dy = (fromRect.bottom - toRect.bottom);
        var sx = toRect.width > 20 ? Math.max(0.75, Math.min(1.18, fromRect.width / toRect.width)) : 1;
        if (Math.abs(dy) > 8 || Math.abs(dx) > 4) {
          promptBubble.style.transition = 'none';
          promptBubble.style.transformOrigin = 'right bottom';
          promptBubble.style.transform = 'translate3d(' + dx.toFixed(1) + 'px, ' + dy.toFixed(1) + 'px, 0) scaleX(' + sx.toFixed(3) + ') scaleY(0.96)';
          promptBubble.style.opacity = '0';
          void promptBubble.offsetWidth;
          promptBubble.style.transition = 'transform 520ms cubic-bezier(0.2, 0.8, 0.2, 1), opacity 140ms ease-out';
          promptBubble.style.transform = 'translate3d(0, 0, 0) scaleX(1) scaleY(1)';
          promptBubble.style.opacity = '1';
        }
      }

      wbPool.after(function () {
        if (token !== state.wbRunToken || !state.wbPlaying) return;
        if (onLanded) onLanded();
      }, 520);
    }, 120);
  }

  function startCaseReplay(caseId) {
    state.wbRunToken++;
    var token = state.wbRunToken;
    resetWorkbenchBlank(caseId);

    if (prefersReducedMotion()) {
      jumpToAct(3, { autoplay: false, immediate: true });
      return;
    }

    state.wbPlaying = true;
    state.wbCompleted = false;
    updateActPills();

    var fullPrompt = pickText(getCase().prompt, state.lang);
    var stepChars = fullPrompt.length > 110 ? 2 : 1;
    setComposerText('', true);

    var idx = 0;
    function typeNext() {
      if (token !== state.wbRunToken || !state.wbPlaying) return;
      idx = Math.min(fullPrompt.length, idx + stepChars);
      setComposerText(fullPrompt.slice(0, idx), true);
      if (idx < fullPrompt.length) {
        wbPool.after(typeNext, typeDelay(fullPrompt.charAt(idx - 1)));
      } else {
        wbPool.after(function () {
          if (token !== state.wbRunToken || !state.wbPlaying) return;
          launchMessageFromComposerToTop(fullPrompt, token, function () {
            wbPool.after(function () {
              if (token !== state.wbRunToken || !state.wbPlaying) return;
              var thinking = $('wb-thinking');
              if (thinking) {
                thinking.classList.remove('is-collapsed');
                void thinking.offsetWidth;
                thinking.classList.add('is-visible');
              }
              wbPool.after(function () {
                if (token !== state.wbRunToken || !state.wbPlaying) return;
                if (thinking) {
                  thinking.classList.remove('is-visible');
                  thinking.classList.add('is-collapsed');
                }
                enterAct1(token, true);
              }, 620);
            }, 180);
          });
        }, 260);
      }
    }
    wbPool.after(typeNext, 160);
  }

  function enterAct1(token, continueFlow) {
    if (token !== state.wbRunToken) return;
    var c = getCase();
    state.act = 1;
    setContextUsage(24);
    setWorkbenchFocus('act1');
    updateActPills();

    var traceGroup = $('wb-trace-group');
    var navLibs = $('wb-nav-libraries');

    if (c.kind === 'experiment') {
      state.traceDone = true;
      state.traceHasFetches = false;
      if (navLibs) navLibs.classList.add('is-highlighted');
      renderTracePanel(c, { done: true, animateChips: continueFlow });

      if (traceGroup) {
        traceGroup.classList.remove('is-collapsed');
        void traceGroup.offsetWidth;
        traceGroup.classList.add('is-visible');
        setTraceOpen(true);
      }

      var chips = document.querySelectorAll('#wb-trace-body .wb-solver-chip');
      if (continueFlow && !prefersReducedMotion() && chips.length > 0) {
        void chips[0].offsetWidth;
        for (var k = 0; k < chips.length; k++) {
          (function (el, delay) {
            wbPool.after(function () {
              if (token !== state.wbRunToken) return;
              el.classList.remove('is-entering');
            }, delay);
          })(chips[k], 90 + k * 90);
        }
      }

      if (continueFlow && state.wbPlaying) {
        animateActProgress(1, 1850, token);
        wbPool.after(function () {
          if (token !== state.wbRunToken || !state.wbPlaying) return;
          setActProgress(1, 1);
          enterAct2(token, true);
        }, 1850);
      } else {
        setActProgress(1, 1);
      }
      return;
    }

    /* Case 2 Act 1: Web Search trace card opens cleanly */
    state.traceDone = false;
    state.traceHasFetches = false;
    setRailTab('code');
    renderTracePanel(c, { done: false, showFetches: false, animateSearch: continueFlow });
    if (traceGroup) {
      traceGroup.classList.remove('is-collapsed');
      void traceGroup.offsetWidth;
      traceGroup.classList.add('is-visible');
      setTraceOpen(true);
    }
    var sCard = document.querySelector('#wb-trace-body .wb-search-card');
    if (sCard && continueFlow && !prefersReducedMotion()) {
      void sCard.offsetWidth;
      wbPool.after(function () {
        if (token !== state.wbRunToken) return;
        sCard.classList.remove('is-entering');
      }, 90);
    }

    if (continueFlow && state.wbPlaying) {
      animateActProgress(1, 2000, token);
      wbPool.after(function () {
        if (token !== state.wbRunToken || !state.wbPlaying) return;
        setActProgress(1, 1);
        enterAct2(token, true);
      }, 2000);
    } else {
      setActProgress(1, 1);
    }
  }

  function enterAct2(token, continueFlow) {
    if (token !== state.wbRunToken) return;
    var c = getCase();
    state.act = 2;
    setContextUsage(33);
    setWorkbenchFocus('act2');
    updateActPills();

    var traceGroup = $('wb-trace-group');
    var navLibs = $('wb-nav-libraries');
    if (navLibs) navLibs.classList.remove('is-highlighted');

    if (c.kind === 'experiment') {
      /* Fold Case 1 catalog trace to compact 1-line receipt; launch CT experiment card + live Iter 1 -> 40 */
      state.traceDone = true;
      renderTracePanel(c, { done: true });
      if (traceGroup) {
        traceGroup.classList.remove('is-collapsed');
        traceGroup.classList.add('is-visible');
        setTraceOpen(false);
      }

      var expCard = $('wb-exp-card');
      var expTableWrap = $('wb-exp-table-wrap');
      if (expCard) {
        expCard.classList.remove('is-collapsed');
        void expCard.offsetWidth;
        expCard.classList.add('is-visible');
      }
      if (expTableWrap) expTableWrap.classList.remove('is-collapsed');

      if (!continueFlow) {
        state.stageIndex = 4;
        state.solveProgress = 1;
        state.ctMethod = null;
        setActProgress(2, 1);
        updateStageStrip(4);
        renderCtMetricsTables(1);
        renderCtCompareToggle();
        renderVisuals();
        return;
      }

      state.stageIndex = 0;
      state.solveProgress = 0.04;
      state.ctMethod = null;
      setActProgress(2, 0.12);
      updateStageStrip(0);
      renderCtMetricsTables(0.04);
      renderCtCompareToggle();
      renderVisuals();
      scrollStreamToBottom();

      wbPool.after(function () {
        if (token !== state.wbRunToken || !state.wbPlaying) return;
        state.stageIndex = 1;
        updateStageStrip(1);

        /* ~4.3s smooth accelerated live solve Iter 1 -> 40 */
        animateSolveVisuals(4300, token, function () {
          if (token !== state.wbRunToken || !state.wbPlaying) return;
          state.stageIndex = 2;
          setActProgress(2, 0.93);
          updateStageStrip(2);
          renderCtMetricsTables(1);

          wbPool.after(function () {
            if (token !== state.wbRunToken || !state.wbPlaying) return;
            state.stageIndex = 4;
            setActProgress(2, 1);
            updateStageStrip(4);

            wbPool.after(function () {
              if (token !== state.wbRunToken || !state.wbPlaying) return;
              enterAct3(token, true);
            }, 460);
          }, 480);
        });
      }, 420);
      return;
    }

    /* Case 2 Act 2: Reveal web_fetch public source cards + stagger right-rail source slices */
    state.traceDone = true;
    state.traceHasFetches = true;
    setRailTab('code');
    renderTracePanel(c, { done: true, showFetches: true, animateFetches: continueFlow });
    if (traceGroup) {
      traceGroup.classList.remove('is-collapsed');
      traceGroup.classList.add('is-visible');
      setTraceOpen(true);
    }
    renderRailCodePanel(c, { animate: continueFlow });

    var fetchCards = document.querySelectorAll('#wb-trace-body .wb-fetch-card');
    var railCards = document.querySelectorAll('#wb-rail-code-list .wb-source-card');
    if (continueFlow && !prefersReducedMotion()) {
      for (var fi = 0; fi < fetchCards.length; fi++) {
        (function (el, delay) {
          wbPool.after(function () {
            if (token !== state.wbRunToken) return;
            el.classList.remove('is-entering');
            scrollStreamToBottom();
          }, delay);
        })(fetchCards[fi], 140 + fi * 380);
      }
      for (var ri = 0; ri < railCards.length; ri++) {
        (function (el, delay) {
          wbPool.after(function () {
            if (token !== state.wbRunToken) return;
            el.classList.remove('is-entering');
          }, delay);
        })(railCards[ri], 180 + ri * 340);
      }
    } else {
      for (var u = 0; u < fetchCards.length; u++) fetchCards[u].classList.remove('is-entering');
      for (var v = 0; v < railCards.length; v++) railCards[v].classList.remove('is-entering');
    }

    if (continueFlow && state.wbPlaying) {
      animateActProgress(2, 2400, token);
      wbPool.after(function () {
        if (token !== state.wbRunToken || !state.wbPlaying) return;
        setActProgress(2, 1);
        enterAct3(token, true);
      }, 2400);
    } else {
      setActProgress(2, 1);
    }
  }

  function enterAct3(token, continueFlow) {
    if (token !== state.wbRunToken) return;
    var c = getCase();
    state.act = 3;
    setContextUsage(39);
    setWorkbenchFocus('idle');
    updateActPills();

    var traceGroup = $('wb-trace-group');
    var expCard = $('wb-exp-card');
    var expTableWrap = $('wb-exp-table-wrap');
    var replyBlock = $('wb-reply-block');

    /* Ensure trace sits neatly folded as clickable 1-line receipt */
    state.traceDone = true;
    state.traceHasFetches = c.kind === 'research';
    renderTracePanel(c, { done: true, showFetches: state.traceHasFetches });
    if (traceGroup) {
      traceGroup.classList.remove('is-collapsed');
      traceGroup.classList.add('is-visible');
      setTraceOpen(false);
    }

    if (c.kind === 'experiment') {
      state.stageIndex = 4;
      state.solveProgress = 1;
      updateStageStrip(4);
      renderCtMetricsTables(1);
      renderCtCompareToggle();
      renderVisuals();
      if (expCard) {
        expCard.classList.remove('is-collapsed');
        expCard.classList.add('is-visible');
      }
      if (expTableWrap) expTableWrap.classList.remove('is-collapsed');
    } else {
      setRailTab('code');
      renderRailCodePanel(c, { animate: false });
      if (expCard) expCard.classList.add('is-collapsed');
    }

    renderReplyBlock(c);
    if (replyBlock) {
      replyBlock.classList.remove('is-collapsed');
      void replyBlock.offsetWidth;
      replyBlock.classList.add('is-visible');
    }
    scrollStreamToBottom();

    if (!continueFlow) {
      if (c.kind === 'experiment') setArchivePulse(true, false);
      state.wbPlaying = false;
      state.wbCompleted = true;
      setActProgress(3, 1);
      updateActPills();
      return;
    }

    animateActProgress(3, 1200, token);
    wbPool.after(function () {
      if (token !== state.wbRunToken || !state.wbPlaying) return;
      if (c.kind === 'experiment') setArchivePulse(true, true);
      scrollStreamToBottom();
      wbPool.after(function () {
        if (token !== state.wbRunToken) return;
        state.wbPlaying = false;
        state.wbCompleted = true;
        setActProgress(3, 1);
        setWorkbenchFocus('idle');
        updateActPills();
      }, 650);
    }, 550);
  }

  function jumpToAct(targetAct, opts) {
    var o = opts || {};
    state.wbRunToken++;
    var token = state.wbRunToken;
    wbPool.clear();

    var c = getCase();
    var promptBubble = $('wb-prompt-bubble');
    var promptText = $('wb-prompt-text');
    var thinking = $('wb-thinking');
    var expCard = $('wb-exp-card');
    var expTableWrap = $('wb-exp-table-wrap');
    var replyBlock = $('wb-reply-block');

    setComposerText('', false);
    setActiveCitation(null);
    setRailTab(c.defaultRailTab || 'experiments');

    if (promptBubble) {
      promptBubble.classList.remove('is-collapsed');
      promptBubble.style.transition = '';
      promptBubble.style.transform = '';
      promptBubble.style.opacity = '1';
    }
    if (promptText) promptText.textContent = pickText(c.prompt, state.lang);
    if (thinking) {
      thinking.classList.add('is-collapsed');
      thinking.classList.remove('is-visible');
    }

    if (targetAct === 1) {
      state.solveProgress = c.kind === 'experiment' ? 0.04 : 1;
      state.stageIndex = -1;
      state.ctMethod = null;
      setArchivePulse(false, false);
      if (expCard) { expCard.classList.add('is-collapsed'); expCard.classList.remove('is-visible', 'is-running'); }
      if (expTableWrap) expTableWrap.classList.add('is-collapsed');
      if (replyBlock) { replyBlock.classList.add('is-collapsed'); replyBlock.classList.remove('is-visible'); }
      renderCtMetricsTables(state.solveProgress);
      renderVisuals();
      state.wbPlaying = !!o.autoplay;
      state.wbCompleted = false;
      enterAct1(token, !!o.autoplay);
      return;
    }

    if (targetAct === 2) {
      setArchivePulse(false, false);
      if (replyBlock) { replyBlock.classList.add('is-collapsed'); replyBlock.classList.remove('is-visible'); }
      state.wbPlaying = !!o.autoplay;
      state.wbCompleted = false;
      enterAct2(token, !!o.autoplay);
      return;
    }

    state.wbPlaying = false;
    state.wbCompleted = true;
    enterAct3(token, false);
  }

  /* =========================================================================
   * 3. Hierarchical Agent Loop — Exact DOM-Measured Orthogonal SVG Wiring
   * ========================================================================= */
  function svgEl(tag, attrs, text) {
    var el = document.createElementNS(SVG_NS, tag);
    if (attrs) {
      for (var k in attrs) {
        if (Object.prototype.hasOwnProperty.call(attrs, k)) {
          el.setAttribute(k, String(attrs[k]));
        }
      }
    }
    if (text !== undefined) el.textContent = text;
    return el;
  }

  function relRect(el, rootRect) {
    var r = el.getBoundingClientRect();
    return {
      left: r.left - rootRect.left,
      right: r.right - rootRect.left,
      top: r.top - rootRect.top,
      bottom: r.bottom - rootRect.top,
      cx: (r.left + r.right) * 0.5 - rootRect.left,
      cy: (r.top + r.bottom) * 0.5 - rootRect.top,
      w: r.width,
      h: r.height
    };
  }

  function buildArchWires() {
    var stage = $('loop-stage');
    var svg = $('arch-wires');
    if (!stage || !svg) return;

    if (global.innerWidth <= 960) {
      svg.innerHTML = '';
      return;
    }

    var nCtx = $('node-context');
    var nMod = $('node-model');
    var nCtrl = $('node-control');
    var nResp = $('node-respond');
    var nMem = $('node-memory');
    var nState = $('node-state');
    var nSec = $('node-security');
    var nReg = $('node-registry');
    var nGen = $('node-general');
    var nSci = $('node-scientific');
    var nRes = $('node-results');
    if (!nCtx || !nMod || !nCtrl || !nResp || !nMem || !nState || !nSec || !nReg || !nGen || !nSci || !nRes) return;

    var rootR = stage.getBoundingClientRect();
    if (rootR.width < 100) return;

    var ctx = relRect(nCtx, rootR);
    var mod = relRect(nMod, rootR);
    var ctrl = relRect(nCtrl, rootR);
    var resp = relRect(nResp, rootR);
    var mem = relRect(nMem, rootR);
    var st = relRect(nState, rootR);
    var sec = relRect(nSec, rootR);
    var reg = relRect(nReg, rootR);
    var gen = relRect(nGen, rootR);
    var sci = relRect(nSci, rootR);
    var res = relRect(nRes, rootR);

    svg.setAttribute('viewBox', '0 0 ' + Math.round(rootR.width) + ' ' + Math.round(rootR.height));
    svg.innerHTML = '';

    /* Crisp arrowheads */
    var defs = svgEl('defs');
    function makeMarker(id, color) {
      var m = svgEl('marker', {
        id: id,
        viewBox: '0 0 8 8',
        refX: '6.5',
        refY: '4',
        markerWidth: '6',
        markerHeight: '6',
        orient: 'auto-start-reverse'
      });
      m.appendChild(svgEl('path', { d: 'M 1 1.5 L 6.5 4 L 1 6.5 Z', fill: color }));
      return m;
    }
    defs.appendChild(makeMarker('arrow-idle', '#9fb2a7'));
    defs.appendChild(makeMarker('arrow-recall', '#8ea699'));
    defs.appendChild(makeMarker('arrow-active', '#17694c'));
    svg.appendChild(defs);

    var r = 8; /* smooth corner radius */
    var maxCardRight = Math.max(resp.right, gen.right, sci.right, res.right);
    var availRight = Math.max(24, rootR.width - 12 - maxCardRight);
    var innerRightX = maxCardRight + Math.min(18, Math.max(14, Math.round(availRight * 0.36)));
    var outerRightX = Math.min(rootR.width - 12, maxCardRight + Math.min(36, Math.max(26, Math.round(availRight * 0.76))));
    var rInner = Math.min(r, Math.max(4, Math.floor((innerRightX - maxCardRight - 4) * 0.75)));
    var topLoopY = Math.max(18, ctx.top - 22);
    var row1Bottom = Math.max(mod.bottom, ctrl.bottom);
    var midRow12Y = row1Bottom + (sec.top - row1Bottom) * 0.66;
    var rMid = Math.min(r, Math.max(3, Math.floor((sec.top - 3.5) - midRow12Y)));

    var wires = [
      {
        id: 'memory-context',
        dashed: true,
        d: 'M ' + mem.cx + ' ' + (mem.top - 1) + ' L ' + ctx.cx + ' ' + (ctx.bottom + 3),
        label: 'Recall',
        lx: mem.cx + 9,
        ly: (mem.top + ctx.bottom) * 0.5 + 3.5,
        anchor: 'start'
      },
      {
        id: 'state-memory',
        dashed: true,
        d: 'M ' + st.cx + ' ' + (st.top - 1) + ' L ' + mem.cx + ' ' + (mem.bottom + 3),
        label: 'Verified evidence',
        lx: st.cx + 9,
        ly: (st.top + mem.bottom) * 0.5 + 3,
        anchor: 'start'
      },
      {
        id: 'context-model',
        d: 'M ' + (ctx.right + 1) + ' ' + ctx.cy + ' L ' + (mod.left - 3) + ' ' + mod.cy,
        label: 'Assemble',
        lx: (ctx.right + mod.left) * 0.5,
        ly: ctx.cy - 9,
        anchor: 'middle'
      },
      {
        id: 'model-control',
        d: 'M ' + (mod.right + 1) + ' ' + mod.cy + ' L ' + (ctrl.left - 3) + ' ' + ctrl.cy,
        label: 'Propose',
        lx: (mod.right + ctrl.left) * 0.5,
        ly: mod.cy - 9,
        anchor: 'middle'
      },
      {
        id: 'control-respond',
        d: 'M ' + (ctrl.right + 1) + ' ' + ctrl.cy + ' L ' + (resp.left - 3) + ' ' + resp.cy,
        label: 'Finish',
        lx: (ctrl.right + resp.left) * 0.5,
        ly: ctrl.cy - 9,
        anchor: 'middle'
      },
      {
        id: 'control-security',
        d: 'M ' + ctrl.cx + ' ' + (ctrl.bottom + 1) +
           ' L ' + ctrl.cx + ' ' + (midRow12Y - rMid) +
           ' Q ' + ctrl.cx + ' ' + midRow12Y + ' ' + (ctrl.cx - rMid) + ' ' + midRow12Y +
           ' L ' + (sec.cx + rMid) + ' ' + midRow12Y +
           ' Q ' + sec.cx + ' ' + midRow12Y + ' ' + sec.cx + ' ' + (midRow12Y + rMid) +
           ' L ' + sec.cx + ' ' + (sec.top - 3),
        label: 'Tool call',
        lx: (ctrl.cx + sec.cx) * 0.5,
        ly: midRow12Y - 4.5,
        anchor: 'middle'
      },
      {
        id: 'security-registry',
        d: 'M ' + (sec.right + 1) + ' ' + sec.cy + ' L ' + (reg.left - 3) + ' ' + reg.cy,
        label: 'Allowed',
        lx: (sec.right + reg.left) * 0.5,
        ly: sec.cy - 9,
        anchor: 'middle'
      },
      {
        id: 'registry-general',
        d: 'M ' + (reg.right + 1) + ' ' + reg.cy + ' L ' + (gen.left - 3) + ' ' + gen.cy
      },
      {
        id: 'registry-scientific',
        d: 'M ' + reg.cx + ' ' + (reg.bottom + 1) + ' L ' + reg.cx + ' ' + (sci.top - 3),
        label: 'Scientific workflow',
        lx: reg.cx + 8,
        ly: (reg.bottom + sci.top) * 0.5 + 3,
        anchor: 'start'
      },
      {
        id: 'general-results',
        d: 'M ' + (gen.right + 1) + ' ' + gen.cy +
           ' L ' + (innerRightX - rInner) + ' ' + gen.cy +
           ' Q ' + innerRightX + ' ' + gen.cy + ' ' + innerRightX + ' ' + (gen.cy + rInner) +
           ' L ' + innerRightX + ' ' + (res.cy - 10 - rInner) +
           ' Q ' + innerRightX + ' ' + (res.cy - 10) + ' ' + (innerRightX - rInner) + ' ' + (res.cy - 10) +
           ' L ' + (res.right + 3) + ' ' + (res.cy - 10)
      },
      {
        id: 'scientific-results',
        d: 'M ' + reg.cx + ' ' + (sci.bottom + 1) + ' L ' + reg.cx + ' ' + (res.top - 3),
        label: 'Run outcome',
        lx: reg.cx + 8,
        ly: (sci.bottom + res.top) * 0.5 + 3,
        anchor: 'start'
      },
      {
        id: 'results-state',
        d: 'M ' + (res.left - 1) + ' ' + res.cy + ' L ' + (st.right + 3) + ' ' + res.cy,
        label: 'Persist',
        lx: (res.left + st.right) * 0.5,
        ly: res.cy - 8,
        anchor: 'middle'
      },
      {
        id: 'results-loop',
        d: 'M ' + (res.right + 1) + ' ' + (res.cy + 6) +
           ' L ' + (outerRightX - r) + ' ' + (res.cy + 6) +
           ' Q ' + outerRightX + ' ' + (res.cy + 6) + ' ' + outerRightX + ' ' + (res.cy + 6 - r) +
           ' L ' + outerRightX + ' ' + (topLoopY + r) +
           ' Q ' + outerRightX + ' ' + topLoopY + ' ' + (outerRightX - r) + ' ' + topLoopY +
           ' L ' + (ctx.cx + r) + ' ' + topLoopY +
           ' Q ' + ctx.cx + ' ' + topLoopY + ' ' + ctx.cx + ' ' + (topLoopY + r) +
           ' L ' + ctx.cx + ' ' + (ctx.top - 3),
        label: 'Next-turn observations & receipts',
        lx: resp.cx,
        ly: topLoopY - 5,
        anchor: 'middle'
      }
    ];

    for (var i = 0; i < wires.length; i++) {
      var w = wires[i];
      svg.appendChild(svgEl('path', {
        'class': 'arch-wire-base' + (w.dashed ? ' is-dashed' : ''),
        d: w.d,
        'marker-end': w.dashed ? 'url(#arrow-recall)' : 'url(#arrow-idle)'
      }));

      svg.appendChild(svgEl('path', {
        'class': 'arch-wire-grow',
        'data-wire': w.id,
        d: w.d
      }));

      svg.appendChild(svgEl('polygon', {
        'class': 'arch-wire-head',
        'data-wire-head': w.id,
        points: '-7.5,-3.6 0.8,0 -7.5,3.6'
      }));

      if (w.label) {
        svg.appendChild(svgEl('text', {
          'class': 'arch-wire-label',
          'data-wire-label': w.id,
          x: w.lx.toFixed(1),
          y: w.ly.toFixed(1),
          'text-anchor': w.anchor || 'middle'
        }, w.label));
      }
    }

    applyLoopHighlights();
  }

  function cancelWireGrowth() {
    if (wireGrowRaf !== null) {
      global.cancelAnimationFrame(wireGrowRaf);
      wireGrowRaf = null;
    }
  }

  function animateWireGrowth(wireId, onDone) {
    cancelWireGrowth();
    var svg = $('arch-wires');
    if (!svg) {
      if (onDone) onDone();
      return;
    }

    var paths = svg.querySelectorAll('.arch-wire-grow');
    for (var i = 0; i < paths.length; i++) {
      paths[i].classList.remove('is-active');
    }
    var heads = svg.querySelectorAll('.arch-wire-head');
    for (var h = 0; h < heads.length; h++) {
      heads[h].classList.remove('is-active');
    }
    if (!wireId) return;

    var pathEl = svg.querySelector('.arch-wire-grow[data-wire="' + wireId + '"]');
    var headEl = svg.querySelector('.arch-wire-head[data-wire-head="' + wireId + '"]');
    if (!pathEl || !headEl || typeof pathEl.getTotalLength !== 'function') {
      if (onDone) onDone();
      return;
    }

    var totalLen = pathEl.getTotalLength();
    if (!totalLen || totalLen < 1) {
      if (onDone) onDone();
      return;
    }

    pathEl.style.strokeDasharray = totalLen.toFixed(2) + ' ' + totalLen.toFixed(2);

    function placeHeadAt(dist) {
      var clamped = Math.max(0.5, Math.min(totalLen, dist));
      var p2 = pathEl.getPointAtLength(clamped);
      var p1 = pathEl.getPointAtLength(Math.max(0, clamped - 2.5));
      var deg = Math.atan2(p2.y - p1.y, p2.x - p1.x) * (180 / Math.PI);
      headEl.setAttribute(
        'transform',
        'translate(' + p2.x.toFixed(2) + ',' + p2.y.toFixed(2) + ') rotate(' + deg.toFixed(2) + ')'
      );
    }

    if (prefersReducedMotion() || state.loopMode === 'paused') {
      pathEl.style.strokeDashoffset = '0';
      placeHeadAt(totalLen);
      pathEl.classList.add('is-active');
      headEl.classList.add('is-active');
      return;
    }

    /* Constant visual speed (0.42 px/ms, clamped 260..820ms) with smooth arrival */
    var SPEED = 0.42;
    var durationMs = Math.max(260, Math.min(820, totalLen / SPEED));

    pathEl.style.strokeDashoffset = totalLen.toFixed(2);
    placeHeadAt(0.5);
    pathEl.classList.add('is-active');
    headEl.classList.add('is-active');

    var startTs = null;
    function step(ts) {
      if (startTs === null) startTs = ts;
      var raw = Math.min(1, (ts - startTs) / durationMs);
      var t = easeInOutSine(raw);
      var dist = totalLen * t;
      pathEl.style.strokeDashoffset = (totalLen - dist).toFixed(2);
      placeHeadAt(dist);
      if (raw < 1) {
        wireGrowRaf = global.requestAnimationFrame(step);
      } else {
        wireGrowRaf = null;
        pathEl.style.strokeDashoffset = '0';
        placeHeadAt(totalLen);
        if (onDone) onDone();
      }
    }
    wireGrowRaf = global.requestAnimationFrame(step);
  }

  function updateLoopButtonLabel() {
    var pauseBtn = $('loop-pause-btn');
    if (!pauseBtn) return;
    if (state.loopMode === 'playing') {
      pauseBtn.textContent = DATA.t(state.lang, 'loop.pause');
    } else if (state.loopMode === 'paused') {
      pauseBtn.textContent = DATA.t(state.lang, 'loop.resume');
    } else {
      pauseBtn.textContent = DATA.t(state.lang, 'loop.replay');
    }
  }

  function renderLoopInspector(nodeId, mode) {
    var kindEl = $('loop-inspector-kind');
    var titleEl = $('loop-inspector-title');
    var detailEl = $('loop-inspector-detail');
    var modeEl = $('loop-inspector-mode');

    if (mode === 'overview') {
      if (kindEl) kindEl.textContent = DATA.t(state.lang, 'loop.overviewKind');
      if (titleEl) setBrandText(titleEl, DATA.t(state.lang, 'loop.overviewTitle'));
      if (detailEl) setBrandText(detailEl, DATA.t(state.lang, 'loop.overviewDetail'));
      if (modeEl) modeEl.textContent = DATA.t(state.lang, 'loop.inspectorOverview');
      return;
    }

    var info = DATA.loopNodes[nodeId] || DATA.loopNodes.context;
    if (kindEl) kindEl.textContent = pickText(info.kind, state.lang);
    if (titleEl) titleEl.textContent = info.title;
    /* P0-5: During auto-play show kind + title only; reserve full prose for pinned inspection */
    if (detailEl) {
      if (mode === 'pinned') {
        setBrandText(detailEl, pickText(info.detail, state.lang));
      } else {
        detailEl.textContent = '';
      }
    }
    if (modeEl) {
      modeEl.textContent = mode === 'pinned'
        ? DATA.t(state.lang, 'loop.inspectorPinned')
        : DATA.t(state.lang, 'loop.inspectorAuto');
    }
  }

  function animateInnerWorkflowChips(active) {
    wfPool.clear();
    var chips = document.querySelectorAll('#arch-wf-steps .wf-chip');
    for (var i = 0; i < chips.length; i++) chips[i].classList.remove('is-lit');
    if (!active || prefersReducedMotion()) return;

    for (var k = 0; k < chips.length; k++) {
      (function (idx) {
        wfPool.after(function () {
          for (var m = 0; m < chips.length; m++) {
            chips[m].classList.toggle('is-lit', m <= idx);
          }
        }, idx * 170);
      })(k);
    }
  }

  function resolveLoopVisualEl(nodeId) {
    if (nodeId === 'scientific') return $('node-scientific');
    return document.querySelector('[data-loop-node="' + nodeId + '"]');
  }

  function clearLoopRevealDelays() {
    if (state.loopRevealTimer) {
      global.clearTimeout(state.loopRevealTimer);
      state.loopRevealTimer = null;
    }
    var stage = $('loop-stage');
    if (stage) stage.classList.remove('is-revealing');
    var allBoxes = document.querySelectorAll('#arch-canvas .arch-card, #node-scientific');
    for (var i = 0; i < allBoxes.length; i++) {
      allBoxes[i].style.transitionDelay = '';
    }
  }

  function applyLoopHighlights(opts) {
    var o = opts || {};
    var stage = $('loop-stage');
    var sciBox = $('node-scientific');
    var nodes = document.querySelectorAll('[data-loop-node]');
    var labels = document.querySelectorAll('.arch-wire-label');

    /* 100% Full-Bright Panorama when idle or after completing the 1-round loop */
    if (state.loopMode === 'idle' || state.loopMode === 'complete') {
      if (o.cascade && stage && !prefersReducedMotion()) {
        clearLoopRevealDelays();
        stage.classList.add('is-revealing');
        for (var ci = 0; ci < DATA.loopSequence.length; ci++) {
          var seqEl = resolveLoopVisualEl(DATA.loopSequence[ci].node);
          if (seqEl) seqEl.style.transitionDelay = (ci * 40) + 'ms';
        }
        state.loopRevealTimer = global.setTimeout(clearLoopRevealDelays, 950);
      } else {
        clearLoopRevealDelays();
      }

      if (stage) stage.classList.remove('has-spotlight');
      if (sciBox) {
        sciBox.classList.remove('has-pinned-domain', 'is-active', 'is-pinned');
      }
      for (var n = 0; n < nodes.length; n++) {
        nodes[n].classList.remove('is-active', 'is-pinned');
      }
      for (var lb = 0; lb < labels.length; lb++) {
        labels[lb].classList.remove('is-active');
      }
      animateWireGrowth(null);
      animateInnerWorkflowChips(false);
      renderLoopInspector(null, 'overview');
      return;
    }

    clearLoopRevealDelays();

    var seq = DATA.loopSequence;
    var cur = seq[state.loopIndex % seq.length];
    var isPinned = state.loopMode === 'pinned' && !!state.loopPinnedNode;
    var activeNodeId = isPinned ? state.loopPinnedNode : cur.node;
    var activeWireId = isPinned ? null : (o.showWire ? cur.wire : null);

    if (stage) stage.classList.add('has-spotlight');

    if (sciBox) {
      sciBox.classList.toggle('has-pinned-domain', isPinned && activeNodeId.indexOf('domain-') === 0);
      sciBox.classList.toggle('is-active', !isPinned && activeNodeId === 'scientific');
      sciBox.classList.toggle('is-pinned', isPinned && activeNodeId === 'scientific');
    }

    for (var i = 0; i < nodes.length; i++) {
      var id = nodes[i].getAttribute('data-loop-node');
      if (id === 'scientific') continue;
      nodes[i].classList.toggle('is-active', !isPinned && id === activeNodeId);
      nodes[i].classList.toggle('is-pinned', isPinned && id === activeNodeId);
    }

    for (var l = 0; l < labels.length; l++) {
      var lid = labels[l].getAttribute('data-wire-label');
      labels[l].classList.toggle('is-active', !!activeWireId && lid === activeWireId);
    }

    if (activeWireId) {
      animateWireGrowth(activeWireId, o.onWireDone);
    } else {
      animateWireGrowth(null);
    }
    animateInnerWorkflowChips(activeNodeId === 'scientific');
    renderLoopInspector(activeNodeId, isPinned ? 'pinned' : 'playing');
  }

  function stopLoopTimer() {
    cancelWireGrowth();
    if (state.loopTimer) {
      global.clearTimeout(state.loopTimer);
      state.loopTimer = null;
    }
  }

  function startLoopOneRound() {
    stopLoopTimer();
    state.loopPinnedNode = null;
    state.loopIndex = 0;
    state.loopMode = prefersReducedMotion() ? 'complete' : 'playing';
    syncLoopRunner();
  }

  function runCurrentLoopStep() {
    stopLoopTimer();
    if (state.loopMode !== 'playing' || !state.loopInView || document.hidden || prefersReducedMotion()) {
      return;
    }
    /* Step A: Light node and pause 720ms to read title */
    applyLoopHighlights({ showWire: false });

    state.loopTimer = global.setTimeout(function () {
      state.loopTimer = null;
      if (state.loopMode !== 'playing' || !state.loopInView || document.hidden) return;
      /* Step B: Grow wire at constant speed (0.42 px/ms); advance instantly on arrival */
      applyLoopHighlights({
        showWire: true,
        onWireDone: function () {
          if (state.loopMode !== 'playing') return;
          if (state.loopIndex + 1 < DATA.loopSequence.length) {
            state.loopIndex += 1;
            runCurrentLoopStep();
          } else {
            /* 1 complete closed loop finished -> gentle staggered cascade into 100% panorama */
            state.loopMode = 'complete';
            state.loopPinnedNode = null;
            updateLoopButtonLabel();
            applyLoopHighlights({ cascade: true });
          }
        }
      });
    }, 720);
  }

  function syncLoopRunner() {
    stopLoopTimer();
    updateLoopButtonLabel();
    if (state.loopMode === 'playing' && state.loopInView && !document.hidden && !prefersReducedMotion()) {
      runCurrentLoopStep();
    } else {
      applyLoopHighlights({ showWire: state.loopMode === 'paused' });
    }
  }

  /* =========================================================================
   * 4. Four Algorithm Libraries Floating Console & Interactive LaTeX Stage
   * ========================================================================= */
  function buildExternalArrowSvg() {
    var svg = svgEl('svg', {
      viewBox: '0 0 16 16',
      width: '12',
      height: '12',
      fill: 'none',
      stroke: 'currentColor',
      'stroke-width': '1.65',
      'stroke-linecap': 'round',
      'stroke-linejoin': 'round',
      'aria-hidden': 'true'
    });
    svg.appendChild(svgEl('path', { d: 'M5.5 3.5h7v7' }));
    svg.appendChild(svgEl('path', { d: 'M12.5 3.5 4 12' }));
    return svg;
  }

  function buildFamilyChevronSvg() {
    var svg = svgEl('svg', {
      viewBox: '0 0 12 12',
      width: '11',
      height: '11',
      fill: 'none',
      stroke: 'currentColor',
      'stroke-width': '1.7',
      'stroke-linecap': 'round',
      'stroke-linejoin': 'round',
      'aria-hidden': 'true'
    });
    svg.appendChild(svgEl('polyline', { points: '4 2.5 8 6 4 9.5' }));
    return svg;
  }

  function getActiveLibraryView() {
    var active = DATA.libraries[state.activeLib] || DATA.libraries['imaging-lab'];
    var viewData = active.subtabs
      ? (active.subtabs[state.activeSublib] || active.subtabs.ct)
      : active;
    var families = viewData.families || [];
    var fam = null;
    for (var i = 0; i < families.length; i++) {
      if (families[i].key === state.activeFamilyKey) {
        fam = families[i];
        break;
      }
    }
    if (!fam && families.length) {
      fam = families[0];
      state.activeFamilyKey = fam.key;
    }
    var methods = fam ? (fam.methods || []) : [];
    var meth = null;
    for (var m = 0; m < methods.length; m++) {
      if (methods[m].name === state.activeMethodName) {
        meth = methods[m];
        break;
      }
    }
    if (!meth && methods.length) {
      meth = methods[0];
      state.activeMethodName = meth.name;
    }
    return { active: active, viewData: viewData, fam: fam, meth: meth };
  }

  function updateLibTabIndicator(immediate) {
    var bar = $('lib-tabs-bar');
    var ind = $('lib-tab-indicator');
    if (!bar || !ind) return;
    if (global.innerWidth <= 960) return;

    var activeCell = bar.querySelector('.lib-tab-cell[data-lib-cell="' + state.activeLib + '"]');
    if (!activeCell) return;
    var barWidth = bar.clientWidth;
    if (!barWidth) return;

    var x = activeCell.offsetLeft;
    var ratio = activeCell.offsetWidth / barWidth;

    if (immediate || prefersReducedMotion()) {
      ind.classList.add('is-instant');
    } else {
      ind.classList.remove('is-instant');
    }
    ind.style.transform = 'translate3d(' + x.toFixed(1) + 'px, 0, 0) scaleX(' + ratio.toFixed(5) + ')';
    if (immediate) {
      /* Force style flush so subsequent transitions animate cleanly */
      void ind.offsetWidth;
      ind.classList.remove('is-instant');
    }
  }

  function triggerEnterAnimation(el) {
    if (!el || prefersReducedMotion()) return;
    el.classList.remove('is-entering');
    void el.offsetWidth;
    el.classList.add('is-entering');
  }

  /* Render clean typographic subscripts/superscripts (e.g. u_sc, G_{θ_k}, A^H) safely via DOM nodes */
  function setMathSubText(el, text) {
    if (!el) return;
    var str = String(text === null || text === undefined ? '' : text);
    if (str.indexOf('_') === -1 && str.indexOf('^') === -1) {
      el.textContent = str;
      return;
    }
    el.textContent = '';
    var re = /(_\{[^}]+\}|_[A-Za-z0-9\u0370-\u03FF\u2113]+|\^\{[^}]+\}|\^[A-Za-z0-9*⊤]+)/g;
    var last = 0;
    var match;
    while ((match = re.exec(str)) !== null) {
      if (match.index > last) {
        el.appendChild(document.createTextNode(str.slice(last, match.index)));
      }
      var token = match[0];
      var isSup = token.charAt(0) === '^';
      var inner = token.charAt(1) === '{' ? token.slice(2, -1) : token.slice(1);
      var tag = document.createElement(isSup ? 'sup' : 'sub');
      /* Handle single nested subscript like θ_k inside G_{θ_k} */
      if (inner.indexOf('_') !== -1) {
        setMathSubText(tag, inner);
      } else {
        tag.textContent = inner;
      }
      el.appendChild(tag);
      last = match.index + token.length;
    }
    if (last < str.length) {
      el.appendChild(document.createTextNode(str.slice(last)));
    }
  }

  function renderMathStage(animMode) {
    var lang = state.lang;
    var ctx = getActiveLibraryView();
    var fam = ctx.fam;
    var meth = ctx.meth;
    if (!fam) return;

    var famMath = (MATH.families && MATH.families[fam.key]) || null;

    var paradigmEl = $('lib-math-paradigm');
    if (paradigmEl) paradigmEl.textContent = famMath ? pickText(famMath.paradigm, lang) : '';

    var titleEl = $('lib-math-title');
    if (titleEl) titleEl.textContent = pickText(fam.label, lang);

    var countEl = $('lib-math-count');
    if (countEl) countEl.textContent = String((fam.methods || []).length);

    var formulaEl = $('lib-math-formula');
    if (formulaEl) formulaEl.innerHTML = famMath ? (famMath.equationHtml || '') : '';

    var legendEl = $('lib-math-legend');
    if (legendEl) {
      legendEl.innerHTML = '';
      var pairs = famMath && famMath.legend ? (famMath.legend[lang] || famMath.legend.en || []) : [];
      for (var i = 0; i < pairs.length; i++) {
        var wrap = document.createElement('div');
        wrap.className = 'lib-legend-pair';
        var dt = document.createElement('dt');
        setMathSubText(dt, pairs[i].sym);
        var dd = document.createElement('dd');
        setMathSubText(dd, pairs[i].desc);
        wrap.appendChild(dt);
        wrap.appendChild(dd);
        legendEl.appendChild(wrap);
      }
    }

    var intuitionEl = $('lib-math-intuition');
    if (intuitionEl) setMathSubText(intuitionEl, famMath ? pickText(famMath.intuition, lang) : '');

    var spotName = $('lib-spotlight-name');
    var spotNote = $('lib-spotlight-note');
    var spotDesc = $('lib-spotlight-desc');
    if (meth) {
      if (spotName) spotName.textContent = meth.name;
      if (spotNote) {
        if (meth.note) {
          spotNote.textContent = meth.note;
          spotNote.hidden = false;
        } else {
          spotNote.textContent = '';
          spotNote.hidden = true;
        }
      }
      var mEntry = famMath && famMath.methods ? famMath.methods[meth.name] : null;
      if (spotDesc) setMathSubText(spotDesc, mEntry ? pickText(mEntry, lang) : '');
    }

    if (animMode === 'full') {
      triggerEnterAnimation($('lib-math-main'));
      triggerEnterAnimation($('lib-spotlight-box'));
    } else if (animMode === 'spotlight') {
      triggerEnterAnimation($('lib-spotlight-box'));
    }
  }

  function syncDirectoryActiveState() {
    var dir = $('lib-directory');
    if (!dir) return;
    var rows = dir.querySelectorAll('.lib-family-row');
    for (var r = 0; r < rows.length; r++) {
      var rk = rows[r].getAttribute('data-fam-key');
      rows[r].classList.toggle('is-active', rk === state.activeFamilyKey);
    }
    var chips = dir.querySelectorAll('.lib-method-chip');
    for (var c = 0; c < chips.length; c++) {
      var fk = chips[c].getAttribute('data-fam-key');
      var mn = chips[c].getAttribute('data-method-name');
      var active = fk === state.activeFamilyKey && mn === state.activeMethodName;
      chips[c].classList.toggle('is-active', active);
      chips[c].setAttribute('aria-pressed', active ? 'true' : 'false');
    }
  }

  function maybeScrollMathStageOnMobile() {
    if (global.innerWidth > 960) return;
    var stage = $('lib-math-stage');
    if (!stage) return;
    var rect = stage.getBoundingClientRect();
    if (rect.top > global.innerHeight * 0.72 || rect.bottom < 0) {
      stage.scrollIntoView({
        behavior: prefersReducedMotion() ? 'auto' : 'smooth',
        block: 'nearest'
      });
    }
  }

  function selectLibraryMethod(famKey, methodName, userTriggered) {
    var sameFamily = famKey === state.activeFamilyKey;
    var sameMethod = sameFamily && methodName === state.activeMethodName;
    state.activeFamilyKey = famKey;
    state.activeMethodName = methodName;
    syncDirectoryActiveState();
    if (!sameMethod) {
      renderMathStage(sameFamily ? 'spotlight' : 'full');
    }
    if (userTriggered) {
      maybeScrollMathStageOnMobile();
    }
  }

  function renderLibraries(opts) {
    var o = opts || {};
    var lang = state.lang;
    var openRepoAria = DATA.t(lang, 'libraries.openRepoAria') || 'Open repository on GitHub';

    for (var i = 0; i < DATA.libraryOrder.length; i++) {
      var id = DATA.libraryOrder[i];
      var libObj = DATA.libraries[id];
      var isAct = id === state.activeLib;
      var cell = document.querySelector('.lib-tab-cell[data-lib-cell="' + id + '"]');
      if (cell) cell.classList.toggle('is-active', isAct);
      var tabBtn = document.querySelector('.lib-tab[data-lib="' + id + '"]');
      if (tabBtn) {
        tabBtn.classList.toggle('is-active', isAct);
        tabBtn.setAttribute('aria-selected', isAct ? 'true' : 'false');
      }
      var repoA = document.querySelector('.lib-tab-repo-link[data-lib-repo="' + id + '"]');
      if (repoA) {
        repoA.setAttribute('aria-label', openRepoAria + ': ' + libObj.repoShort);
        repoA.title = libObj.repoShort;
      }
      var cEl = document.querySelector('[data-lib-count="' + id + '"]');
      if (cEl) cEl.textContent = pickText(libObj.countShort, lang);
      var dEl = document.querySelector('[data-lib-domains="' + id + '"]');
      if (dEl) dEl.textContent = pickText(libObj.domainsShort, lang);
    }

    var ctx = getActiveLibraryView();
    var active = ctx.active;
    var viewData = ctx.viewData;

    /* Band 2: Subtabs vs Domain Badge */
    var subtabsEl = $('lib-subtabs');
    var badgeEl = $('lib-domain-badge');
    if (active.subtabs) {
      if (subtabsEl) subtabsEl.hidden = false;
      if (badgeEl) badgeEl.hidden = true;
      var subBtns = document.querySelectorAll('#lib-subtabs .seg-btn');
      for (var s = 0; s < subBtns.length; s++) {
        var sk = subBtns[s].getAttribute('data-sublib');
        var isS = sk === state.activeSublib;
        subBtns[s].classList.toggle('is-active', isS);
        subBtns[s].setAttribute('aria-selected', isS ? 'true' : 'false');
        if (active.subtabs[sk]) {
          subBtns[s].textContent = pickText(active.subtabs[sk].label, lang);
        }
      }
    } else {
      if (subtabsEl) subtabsEl.hidden = true;
      if (badgeEl) {
        badgeEl.hidden = false;
        badgeEl.textContent = pickText(active.domainBadge, lang);
      }
    }

    /* Band 2: Forward Equation & Benchmarks & Compact Single-Line Repo Chips */
    var eqEl = $('lib-equation');
    if (eqEl) eqEl.innerHTML = viewData.equationHtml || '';
    var noteEl = $('lib-equation-note');
    if (noteEl) noteEl.textContent = pickText(viewData.equationNote, lang);
    var benchEl = $('lib-benchmarks-text');
    if (benchEl) benchEl.textContent = pickText(viewData.benchmarks, lang);

    var paneRepos = $('lib-pane-repos');
    if (paneRepos) {
      paneRepos.innerHTML = '';
      var mainA = document.createElement('a');
      mainA.className = 'lib-repo-chip';
      mainA.href = active.repoUrl;
      mainA.target = '_blank';
      mainA.rel = 'noopener noreferrer';
      var mainLbl = document.createElement('span');
      mainLbl.textContent = active.companionRepo ? active.name : (active.repoShort || active.name);
      mainA.appendChild(mainLbl);
      mainA.appendChild(buildExternalArrowSvg());
      paneRepos.appendChild(mainA);

      if (active.companionRepo) {
        var compA = document.createElement('a');
        compA.className = 'lib-repo-chip';
        compA.href = active.companionRepo.url;
        compA.target = '_blank';
        compA.rel = 'noopener noreferrer';
        var compLbl = document.createElement('span');
        compLbl.textContent = active.companionRepo.shortLabel || active.companionRepo.label;
        compA.appendChild(compLbl);
        compA.appendChild(buildExternalArrowSvg());
        paneRepos.appendChild(compA);
      }
    }

    /* Band 3 Left: Structured Algorithm Directory */
    var dirEl = $('lib-directory');
    if (dirEl) {
      dirEl.innerHTML = '';
      var families = viewData.families || [];
      var totalMethods = 0;
      for (var tc = 0; tc < families.length; tc++) {
        totalMethods += (families[tc].methods || []).length;
      }
      var isSpacious = totalMethods <= 10;
      dirEl.classList.toggle('is-spacious', isSpacious);

      for (var f = 0; f < families.length; f++) {
        (function (fam) {
          var methods = fam.methods || [];
          var famMath = (MATH.families && MATH.families[fam.key]) || null;

          var row = document.createElement('div');
          row.className = 'lib-family-row';
          row.setAttribute('data-fam-key', fam.key);

          var headBtn = document.createElement('button');
          headBtn.type = 'button';
          headBtn.className = 'lib-fam-header-btn';

          var titleWrap = document.createElement('span');
          titleWrap.className = 'lib-fam-title-wrap';
          var chev = document.createElement('span');
          chev.className = 'lib-fam-chevron';
          chev.appendChild(buildFamilyChevronSvg());
          var lbl = document.createElement('span');
          lbl.className = 'lib-fam-label';
          lbl.textContent = pickText(fam.label, lang);
          titleWrap.appendChild(chev);
          titleWrap.appendChild(lbl);

          var cnt = document.createElement('span');
          cnt.className = 'lib-fam-count';
          cnt.textContent = String(methods.length);

          headBtn.appendChild(titleWrap);
          headBtn.appendChild(cnt);
          headBtn.addEventListener('click', function () {
            var firstMeth = methods.length ? methods[0].name : null;
            selectLibraryMethod(fam.key, firstMeth, true);
          });
          row.appendChild(headBtn);

          if (isSpacious && famMath && famMath.shortNote) {
            var subnote = document.createElement('p');
            subnote.className = 'lib-fam-subnote';
            subnote.textContent = pickText(famMath.shortNote, lang);
            row.appendChild(subnote);
          }

          var chipsWrap = document.createElement('div');
          chipsWrap.className = 'lib-method-chips';

          for (var m = 0; m < methods.length; m++) {
            (function (meth) {
              var chip = document.createElement('button');
              chip.type = 'button';
              chip.className = 'lib-method-chip';
              chip.setAttribute('data-fam-key', fam.key);
              chip.setAttribute('data-method-name', meth.name);
              chip.setAttribute('aria-pressed', 'false');

              var nameSpan = document.createElement('span');
              nameSpan.textContent = meth.name;
              chip.appendChild(nameSpan);

              if (meth.note) {
                var noteSpan = document.createElement('span');
                noteSpan.className = 'lib-chip-note';
                noteSpan.textContent = meth.note;
                chip.appendChild(noteSpan);
              }

              chip.addEventListener('click', function () {
                selectLibraryMethod(fam.key, meth.name, true);
              });
              chipsWrap.appendChild(chip);
            })(methods[m]);
          }

          row.appendChild(chipsWrap);
          dirEl.appendChild(row);
        })(families[f]);
      }
    }

    syncDirectoryActiveState();
    renderMathStage(o.animate ? 'full' : 'silent');
    updateLibTabIndicator(!!o.immediateIndicator);
  }

  /* =========================================================================
   * 5. CIRA Guarantees Visual Ledger, 3-Column Download Grid & Footer
   * ========================================================================= */
  function buildGuaranteeSvg(kind) {
    var svg = svgEl('svg', {
      viewBox: '0 0 24 24',
      width: '20',
      height: '20',
      fill: 'none',
      stroke: 'currentColor',
      'stroke-width': '1.7',
      'stroke-linecap': 'round',
      'stroke-linejoin': 'round',
      'aria-hidden': 'true'
    });

    if (kind === 'conventions') {
      /* Calibrated physical coordinate axes & centered origin crosshair */
      svg.appendChild(svgEl('path', { d: 'M4 20V5M4 20h15' }));
      svg.appendChild(svgEl('path', { d: 'M4 15h2.5M4 10h2.5M9 20v-2.5M14 20v-2.5' }));
      svg.appendChild(svgEl('circle', { cx: '13.5', cy: '10.5', r: '3.2' }));
      svg.appendChild(svgEl('path', { d: 'M13.5 5.5v2M13.5 13.5v2M8.5 10.5h2M16.5 10.5h2' }));
    } else if (kind === 'isolation') {
      /* Ground-truth isolation shield with split evaluation partition */
      svg.appendChild(svgEl('path', { d: 'M12 21.5s7.5-3.8 7.5-9.5V5.2L12 2.5 4.5 5.2V12c0 5.7 7.5 9.5 7.5 9.5z' }));
      svg.appendChild(svgEl('path', { d: 'M12 2.8v18.4', 'stroke-dasharray': '2.2 2.2', opacity: '0.65' }));
      svg.appendChild(svgEl('path', { d: 'M8.5 11.8l2 2 4.8-4.8' }));
    } else if (kind === 'trajectory') {
      /* Log-scale descending residual curve vs horizontal budget line */
      svg.appendChild(svgEl('path', { d: 'M3.5 19.5V4.5M3.5 19.5h17' }));
      svg.appendChild(svgEl('path', { d: 'M5.5 9.5h13', 'stroke-dasharray': '2.5 2.5', opacity: '0.55' }));
      svg.appendChild(svgEl('path', { d: 'M5.5 6.5c2.4 5.2 6.2 8.8 13.2 10.2' }));
      svg.appendChild(svgEl('circle', { cx: '18.7', cy: '16.7', r: '1.6', fill: 'currentColor', stroke: 'none' }));
    } else {
      /* Scoped Experiment Memory card with pinned provenance link */
      svg.appendChild(svgEl('rect', { x: '4', y: '3.5', width: '16', height: '17', rx: '2.2' }));
      svg.appendChild(svgEl('path', { d: 'M8 8.5h8M8 12.2h5.5' }));
      svg.appendChild(svgEl('circle', { cx: '9', cy: '16.2', r: '1.4' }));
      svg.appendChild(svgEl('path', { d: 'M10.4 16.2h5.6' }));
    }
    return svg;
  }

  function buildOsSvg(pid) {
    var svg = svgEl('svg', {
      viewBox: '0 0 24 24',
      width: '18',
      height: '18',
      fill: 'none',
      stroke: 'currentColor',
      'stroke-width': '1.5',
      'stroke-linecap': 'round',
      'stroke-linejoin': 'round',
      'aria-hidden': 'true'
    });
    if (pid === 'macos') {
      /* Clean balanced thin-stroke laptop silhouette matching Windows & Linux ink weight */
      svg.appendChild(svgEl('rect', { x: '4', y: '5', width: '16', height: '11', rx: '1.8' }));
      svg.appendChild(svgEl('path', { d: 'M2 19h20' }));
    } else if (pid === 'windows') {
      /* Clean 4-pane window grid */
      svg.appendChild(svgEl('rect', { x: '3.5', y: '3.5', width: '7.5', height: '7.5', rx: '1' }));
      svg.appendChild(svgEl('rect', { x: '13', y: '3.5', width: '7.5', height: '7.5', rx: '1' }));
      svg.appendChild(svgEl('rect', { x: '3.5', y: '13', width: '7.5', height: '7.5', rx: '1' }));
      svg.appendChild(svgEl('rect', { x: '13', y: '13', width: '7.5', height: '7.5', rx: '1' }));
    } else {
      /* Clean terminal prompt frame */
      svg.appendChild(svgEl('rect', { x: '3', y: '4', width: '18', height: '16', rx: '2.2' }));
      svg.appendChild(svgEl('polyline', { points: '7.5 9.5 10.5 12 7.5 14.5' }));
      svg.appendChild(svgEl('line', { x1: '12.5', y1: '14.5', x2: '16.5', y2: '14.5' }));
    }
    return svg;
  }

  function buildDownloadArrowSvg() {
    var svg = svgEl('svg', {
      viewBox: '0 0 24 24',
      width: '15',
      height: '15',
      fill: 'none',
      stroke: 'currentColor',
      'stroke-width': '1.9',
      'stroke-linecap': 'round',
      'stroke-linejoin': 'round',
      'aria-hidden': 'true'
    });
    svg.appendChild(svgEl('path', { d: 'M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4' }));
    svg.appendChild(svgEl('polyline', { points: '7 10 12 15 17 10' }));
    svg.appendChild(svgEl('line', { x1: '12', y1: '15', x2: '12', y2: '3' }));
    return svg;
  }

  function buildMarkSvg(kind) {
    var svg = svgEl('svg', {
      viewBox: '0 0 14 14',
      width: '14',
      height: '14',
      fill: 'none',
      stroke: 'currentColor',
      'stroke-width': '1.6',
      'stroke-linecap': 'round',
      'stroke-linejoin': 'round',
      'aria-hidden': 'true'
    });
    if (kind === 'check') {
      svg.appendChild(svgEl('polyline', { points: '2.6 7.3 5.6 10.3 11.4 4.1' }));
    } else {
      svg.appendChild(svgEl('path', { d: 'M3.8 3.8l6.4 6.4M10.2 3.8l-6.4 6.4' }));
    }
    return svg;
  }

  function buildSetupChevronSvg() {
    var svg = svgEl('svg', {
      viewBox: '0 0 14 14',
      width: '14',
      height: '14',
      fill: 'none',
      stroke: 'currentColor',
      'stroke-width': '1.6',
      'stroke-linecap': 'round',
      'stroke-linejoin': 'round',
      'aria-hidden': 'true'
    });
    svg.appendChild(svgEl('polyline', { points: '3.5 5.25 7 8.75 10.5 5.25' }));
    return svg;
  }

  function buildSmallCheckSvg(size) {
    var sz = String(size || 12);
    var svg = svgEl('svg', {
      viewBox: '0 0 12 12',
      width: sz,
      height: sz,
      fill: 'none',
      stroke: 'currentColor',
      'stroke-width': '1.8',
      'stroke-linecap': 'round',
      'stroke-linejoin': 'round',
      'aria-hidden': 'true'
    });
    svg.appendChild(svgEl('polyline', { points: '2.4 6.2 4.9 8.7 9.6 3.5' }));
    return svg;
  }

  function buildPersonaSvg(personaId) {
    var svg = svgEl('svg', {
      viewBox: '0 0 24 24',
      width: '17',
      height: '17',
      fill: 'none',
      stroke: 'currentColor',
      'stroke-width': '1.7',
      'stroke-linecap': 'round',
      'stroke-linejoin': 'round',
      'aria-hidden': 'true'
    });
    if (personaId === 'guided') {
      svg.appendChild(svgEl('circle', { cx: '12', cy: '12', r: '9' }));
      svg.appendChild(svgEl('polygon', { points: '16.24 7.76 14.12 14.12 7.76 16.24 9.88 9.88 16.24 7.76' }));
    } else if (personaId === 'evaluator') {
      svg.appendChild(svgEl('path', { d: 'M18 20V10' }));
      svg.appendChild(svgEl('path', { d: 'M12 20V4' }));
      svg.appendChild(svgEl('path', { d: 'M6 20v-6' }));
    } else {
      svg.appendChild(svgEl('path', { d: 'M9 3h6' }));
      svg.appendChild(svgEl('path', { d: 'M10 3v6.5L5.5 17A2.5 2.5 0 0 0 7.7 21h8.6a2.5 2.5 0 0 0 2.2-4L14 9.5V3' }));
    }
    return svg;
  }

  function buildEnvTabSvg(tabId) {
    var svg = svgEl('svg', {
      viewBox: '0 0 24 24',
      width: '14',
      height: '14',
      fill: 'none',
      stroke: 'currentColor',
      'stroke-width': '1.8',
      'stroke-linecap': 'round',
      'stroke-linejoin': 'round',
      'aria-hidden': 'true'
    });
    if (tabId === 'ssh') {
      svg.appendChild(svgEl('rect', { x: '2', y: '3', width: '20', height: '8', rx: '2' }));
      svg.appendChild(svgEl('rect', { x: '2', y: '13', width: '20', height: '8', rx: '2' }));
      svg.appendChild(svgEl('line', { x1: '6', y1: '7', x2: '6.01', y2: '7' }));
      svg.appendChild(svgEl('line', { x1: '6', y1: '17', x2: '6.01', y2: '17' }));
    } else {
      svg.appendChild(svgEl('rect', { x: '3', y: '4', width: '18', height: '12', rx: '2' }));
      svg.appendChild(svgEl('path', { d: 'M2 20h20' }));
    }
    return svg;
  }

  function buildProbeSvg() {
    var svg = svgEl('svg', {
      viewBox: '0 0 24 24',
      width: '13',
      height: '13',
      fill: 'none',
      stroke: 'currentColor',
      'stroke-width': '1.9',
      'stroke-linecap': 'round',
      'stroke-linejoin': 'round',
      'aria-hidden': 'true'
    });
    svg.appendChild(svgEl('path', { d: 'M21 12a9 9 0 0 0-9-9 9.75 9.75 0 0 0-6.74 2.74L3 8' }));
    svg.appendChild(svgEl('path', { d: 'M3 3v5h5' }));
    svg.appendChild(svgEl('path', { d: 'M3 12a9 9 0 0 0 9 9 9.75 9.75 0 0 0 6.74-2.74L21 16' }));
    svg.appendChild(svgEl('path', { d: 'M16 16h5v5' }));
    return svg;
  }

  function renderWhyLedger() {
    var wrap = $('why-grid');
    if (!wrap) return;
    var rows = DATA.t(state.lang, 'why.rows') || [];
    var colGeneric = DATA.t(state.lang, 'why.colGeneric') || '';
    var colCira = DATA.t(state.lang, 'why.colCira') || '';
    var alreadyRevealed = state.revealsInitialized && (
      prefersReducedMotion()
      || !revealObserver
      || !!wrap.querySelector('.why-card.is-revealed')
    );
    wrap.innerHTML = '';

    for (var i = 0; i < rows.length; i++) {
      var item = rows[i];
      var card = document.createElement('article');
      card.className = 'why-card' + (alreadyRevealed ? ' is-revealed is-revealed-static' : '');
      card.setAttribute('data-reveal', '');
      card.setAttribute('data-reveal-delay', String(i));

      /* Header: Icon badge + 17px bold title + 01..04 index */
      var head = document.createElement('div');
      head.className = 'why-card-head';

      var badge = document.createElement('span');
      badge.className = 'why-icon-badge';
      badge.appendChild(buildGuaranteeSvg(item.icon));

      var featTitle = document.createElement('h3');
      featTitle.className = 'why-feat-title';
      setBrandText(featTitle, item.title);

      var idxEl = document.createElement('span');
      idxEl.className = 'why-card-index';
      idxEl.textContent = '0' + String(i + 1);

      head.appendChild(badge);
      head.appendChild(featTitle);
      head.appendChild(idxEl);

      /* Upper band: Generic agent */
      var gBand = document.createElement('div');
      gBand.className = 'why-band is-generic';
      var gLabel = document.createElement('span');
      gLabel.className = 'why-band-label';
      gLabel.textContent = colGeneric;
      var gList = document.createElement('ul');
      gList.className = 'why-points is-generic';
      var gPts = item.genericPoints || [];
      for (var g = 0; g < gPts.length; g++) {
        var gLi = document.createElement('li');
        gLi.className = 'why-point-item';
        var gMark = document.createElement('span');
        gMark.className = 'why-point-mark';
        gMark.appendChild(buildMarkSvg('cross'));
        var gText = document.createElement('span');
        gText.className = 'why-point-text';
        setBrandText(gText, gPts[g]);
        gLi.appendChild(gMark);
        gLi.appendChild(gText);
        gList.appendChild(gLi);
      }
      gBand.appendChild(gLabel);
      gBand.appendChild(gList);

      /* Lower band: CIRA */
      var cBand = document.createElement('div');
      cBand.className = 'why-band is-cira';
      var cLabel = document.createElement('span');
      cLabel.className = 'why-band-label';
      cLabel.textContent = colCira;
      var cList = document.createElement('ul');
      cList.className = 'why-points is-cira';
      var cPts = item.ciraPoints || [];
      for (var c = 0; c < cPts.length; c++) {
        var cLi = document.createElement('li');
        cLi.className = 'why-point-item';
        var cMark = document.createElement('span');
        cMark.className = 'why-point-mark';
        cMark.appendChild(buildMarkSvg('check'));
        var cText = document.createElement('span');
        cText.className = 'why-point-text';
        setBrandText(cText, cPts[c]);
        cLi.appendChild(cMark);
        cLi.appendChild(cText);
        cList.appendChild(cLi);
      }
      cBand.appendChild(cLabel);
      cBand.appendChild(cList);

      card.appendChild(head);
      card.appendChild(gBand);
      card.appendChild(cBand);
      wrap.appendChild(card);

      if (!alreadyRevealed && revealObserver) {
        revealObserver.observe(card);
      }
    }
  }

  function canHoverFine() {
    return !!(global.matchMedia && global.matchMedia('(hover: hover) and (pointer: fine)').matches);
  }

  function cancelSetupHoverClose() {
    if (state.setupHoverTimer) {
      global.clearTimeout(state.setupHoverTimer);
      state.setupHoverTimer = null;
    }
  }

  function closeSetupDrawer(returnFocus) {
    cancelSetupHoverClose();
    var wasOpen = state.setupOpen;
    state.setupLocked = false;
    state.setupOpen = false;
    syncSetupUi();
    if (returnFocus && wasOpen) {
      var activeCard = document.querySelector('#setup-steps .setup-step-card[data-setup-step="' + state.setupStep + '"]');
      if (activeCard) activeCard.focus();
    }
  }

  function triggerSetupProbe() {
    if (state.setupProbeTimer) {
      global.clearTimeout(state.setupProbeTimer);
      state.setupProbeTimer = null;
    }
    state.setupLocked = true;
    state.setupOpen = true;
    if (prefersReducedMotion()) {
      state.setupProbing = false;
      state.setupProbed = true;
      state.setupProbeFlash = true;
      syncSetupUi();
      state.setupProbeTimer = global.setTimeout(function () {
        state.setupProbeTimer = null;
        state.setupProbeFlash = false;
        syncSetupUi();
      }, 2000);
      return;
    }
    state.setupProbing = true;
    state.setupProbed = false;
    state.setupProbeFlash = false;
    syncSetupUi();
    state.setupProbeTimer = global.setTimeout(function () {
      state.setupProbing = false;
      state.setupProbed = true;
      state.setupProbeFlash = true;
      syncSetupUi();
      state.setupProbeTimer = global.setTimeout(function () {
        state.setupProbeTimer = null;
        state.setupProbeFlash = false;
        syncSetupUi();
      }, 2000);
    }, 360);
  }

  function renderSetupSteps() {
    var stepsEl = $('setup-steps');
    if (!stepsEl) return;
    var steps = DATA.t(state.lang, 'download.steps') || [];

    if (stepsEl.children.length !== steps.length) {
      stepsEl.innerHTML = '';
      for (var i = 0; i < steps.length; i++) {
        (function (idx) {
          var btn = document.createElement('button');
          btn.type = 'button';
          btn.className = 'setup-step-card';
          btn.setAttribute('data-setup-step', String(idx));
          btn.setAttribute('role', 'tab');
          btn.setAttribute('aria-controls', 'setup-preview-drawer');

          var top = document.createElement('span');
          top.className = 'setup-step-top';

          var num = document.createElement('span');
          num.className = 'setup-num';

          var chev = document.createElement('span');
          chev.className = 'setup-step-chevron';
          chev.setAttribute('aria-hidden', 'true');
          chev.appendChild(buildSetupChevronSvg());

          top.appendChild(num);
          top.appendChild(chev);

          var title = document.createElement('strong');
          var desc = document.createElement('p');

          btn.appendChild(top);
          btn.appendChild(title);
          btn.appendChild(desc);

          btn.addEventListener('mouseenter', function () {
            if (!canHoverFine()) return;
            cancelSetupHoverClose();
            if (!state.setupLocked) {
              if (!state.setupOpen || state.setupStep !== idx) {
                state.setupStep = idx;
                state.setupOpen = true;
                syncSetupUi();
              }
            }
          });

          btn.addEventListener('click', function () {
            cancelSetupHoverClose();
            if (state.setupLocked && state.setupOpen && state.setupStep === idx) {
              state.setupLocked = false;
              state.setupOpen = false;
            } else {
              state.setupLocked = true;
              state.setupOpen = true;
              state.setupStep = idx;
            }
            syncSetupUi();
          });

          btn.addEventListener('keydown', function (e) {
            if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') {
              e.preventDefault();
              var cards = stepsEl.querySelectorAll('.setup-step-card');
              if (!cards.length) return;
              var nextIdx = e.key === 'ArrowRight'
                ? (idx + 1) % cards.length
                : (idx - 1 + cards.length) % cards.length;
              cards[nextIdx].focus();
              cancelSetupHoverClose();
              state.setupLocked = true;
              state.setupOpen = true;
              state.setupStep = nextIdx;
              syncSetupUi();
            }
          });

          stepsEl.appendChild(btn);
        })(i);
      }
    }

    var cards = stepsEl.querySelectorAll('.setup-step-card');
    for (var k = 0; k < cards.length && k < steps.length; k++) {
      var card = cards[k];
      var isAct = state.setupOpen && state.setupStep === k;
      var isLock = isAct && state.setupLocked;
      card.classList.toggle('is-active', isAct);
      card.classList.toggle('is-locked', isLock);
      card.setAttribute('aria-selected', isAct ? 'true' : 'false');
      card.setAttribute('aria-expanded', isAct ? 'true' : 'false');

      var numEl = card.querySelector('.setup-num');
      var titleEl = card.querySelector('strong');
      var descEl = card.querySelector('p');
      if (numEl) numEl.textContent = steps[k].num;
      if (titleEl) titleEl.textContent = steps[k].title;
      if (descEl) setBrandText(descEl, steps[k].desc);
    }
  }

  function renderSetupPreview() {
    var drawer = $('setup-preview-drawer');
    var navEl = $('setup-mock-nav');
    var badgeEl = $('setup-mock-badge');
    var closeBtn = $('setup-preview-close');
    var stageEl = $('setup-mock-stage');
    var prevBtn = $('setup-mock-prev');
    var dotsEl = $('setup-mock-dots');
    var skipBtn = $('setup-mock-skip');
    var nextBtn = $('setup-mock-next');
    if (!drawer || !stageEl) return;

    var lang = state.lang;
    var steps = DATA.t(lang, 'download.steps') || [];
    var ui = DATA.t(lang, 'download.setupUi');
    if (!ui) return;

    drawer.classList.toggle('is-open', !!state.setupOpen);
    drawer.setAttribute('aria-hidden', state.setupOpen ? 'false' : 'true');
    if ('inert' in drawer) {
      drawer.inert = !state.setupOpen;
    }

    if (badgeEl) {
      badgeEl.textContent = state.setupLocked ? ui.lockedHint : ui.hoverHint;
      badgeEl.classList.toggle('is-locked', !!state.setupLocked);
    }
    if (closeBtn && ui.closeAria) {
      closeBtn.setAttribute('aria-label', ui.closeAria);
    }

    /* Top step nav pills */
    if (navEl) {
      navEl.innerHTML = '';
      for (var i = 0; i < steps.length; i++) {
        (function (idx) {
          var pill = document.createElement('button');
          pill.type = 'button';
          var isCur = idx === state.setupStep;
          var isDone = idx < state.setupStep;
          pill.className = 'mock-step-pill' + (isCur ? ' is-current' : (isDone ? ' is-complete' : ''));
          pill.setAttribute('data-mock-step', String(idx));
          if (isCur) pill.setAttribute('aria-current', 'step');
          if (isDone) {
            pill.appendChild(buildSmallCheckSvg(12));
          }
          var lbl = document.createElement('span');
          lbl.textContent = steps[idx].num + '. ' + steps[idx].short;
          pill.appendChild(lbl);
          pill.addEventListener('click', function () {
            cancelSetupHoverClose();
            state.setupStep = idx;
            state.setupLocked = true;
            state.setupOpen = true;
            syncSetupUi();
          });
          navEl.appendChild(pill);
        })(i);
      }
    }

    /* Stage body for active step (0..3) */
    stageEl.innerHTML = '';

    function makeStageHead(heading, sub, centered) {
      var head = document.createElement('div');
      head.className = 'mock-stage-head' + (centered ? ' is-centered' : '');
      var title = document.createElement('div');
      title.className = 'mock-stage-title';
      title.setAttribute('role', 'heading');
      title.setAttribute('aria-level', '4');
      title.textContent = heading;
      var subP = document.createElement('p');
      subP.className = 'mock-stage-sub';
      subP.textContent = sub;
      head.appendChild(title);
      head.appendChild(subP);
      return head;
    }

    if (state.setupStep === 0 && ui.step0) {
      stageEl.appendChild(makeStageHead(ui.step0.heading, ui.step0.sub, true));
      var pGrid = document.createElement('div');
      pGrid.className = 'mock-personas-grid';
      var personas = ui.step0.personas || [];
      for (var pi = 0; pi < personas.length; pi++) {
        (function (p) {
          var isSel = p.id === state.setupPersona;
          var card = document.createElement('button');
          card.type = 'button';
          card.className = 'mock-persona-card' + (isSel ? ' is-selected' : '');
          card.setAttribute('data-persona', p.id);
          card.setAttribute('aria-pressed', isSel ? 'true' : 'false');

          var pTop = document.createElement('span');
          pTop.className = 'mock-persona-top';
          var pIcon = document.createElement('span');
          pIcon.className = 'mock-persona-icon';
          pIcon.appendChild(buildPersonaSvg(p.id));
          var pCheck = document.createElement('span');
          pCheck.className = 'mock-persona-check';
          pCheck.setAttribute('aria-hidden', 'true');
          pCheck.appendChild(buildSmallCheckSvg(11));
          pTop.appendChild(pIcon);
          pTop.appendChild(pCheck);

          var pName = document.createElement('strong');
          pName.className = 'mock-persona-name';
          pName.textContent = p.name;

          var pDesc = document.createElement('p');
          pDesc.className = 'mock-persona-desc';
          pDesc.textContent = p.desc;

          var pOut = document.createElement('span');
          pOut.className = 'mock-persona-outcome';
          pOut.textContent = p.outcome;

          card.appendChild(pTop);
          card.appendChild(pName);
          card.appendChild(pDesc);
          card.appendChild(pOut);

          card.addEventListener('click', function () {
            state.setupPersona = p.id;
            state.setupLocked = true;
            state.setupOpen = true;
            syncSetupUi();
          });
          pGrid.appendChild(card);
        })(personas[pi]);
      }
      stageEl.appendChild(pGrid);
    } else if (state.setupStep === 1 && ui.step1) {
      var s1 = ui.step1;
      stageEl.appendChild(makeStageHead(s1.heading, s1.sub, false));

      var envWrap = document.createElement('div');
      envWrap.className = 'mock-env-wrap';

      var envBar = document.createElement('div');
      envBar.className = 'mock-env-bar';

      var envTabs = document.createElement('div');
      envTabs.className = 'mock-env-tabs';
      envTabs.setAttribute('role', 'tablist');

      var tabDefs = [
        { id: 'local', label: s1.localTab },
        { id: 'ssh', label: s1.sshTab }
      ];
      for (var ti = 0; ti < tabDefs.length; ti++) {
        (function (td) {
          var isAct = state.setupEnvTab === td.id;
          var tBtn = document.createElement('button');
          tBtn.type = 'button';
          tBtn.className = 'mock-env-tab' + (isAct ? ' is-active' : '');
          tBtn.setAttribute('data-env-tab', td.id);
          tBtn.setAttribute('role', 'tab');
          tBtn.setAttribute('aria-selected', isAct ? 'true' : 'false');
          tBtn.appendChild(buildEnvTabSvg(td.id));
          var tSpan = document.createElement('span');
          tSpan.textContent = td.label;
          tBtn.appendChild(tSpan);
          tBtn.addEventListener('click', function () {
            state.setupEnvTab = td.id;
            state.setupLocked = true;
            state.setupOpen = true;
            syncSetupUi();
          });
          envTabs.appendChild(tBtn);
        })(tabDefs[ti]);
      }

      var wsPill = document.createElement('span');
      wsPill.className = 'mock-ws-pill';
      wsPill.appendChild(buildSmallCheckSvg(11));
      var wsText = document.createElement('span');
      wsText.textContent = s1.workspaceBadge;
      wsPill.appendChild(wsText);

      envBar.appendChild(envTabs);
      envBar.appendChild(wsPill);
      envWrap.appendChild(envBar);

      if (state.setupEnvTab === 'local') {
        var hwCard = document.createElement('div');
        hwCard.className = 'mock-hw-card';

        var hwMetrics = document.createElement('div');
        hwMetrics.className = 'mock-hw-metrics';
        var metrics = s1.metrics || [];
        for (var mi = 0; mi < metrics.length; mi++) {
          var mBox = document.createElement('div');
          mBox.className = 'mock-hw-metric';
          var mLbl = document.createElement('span');
          mLbl.className = 'mock-hw-label';
          mLbl.textContent = metrics[mi].label;
          var mVal = document.createElement('strong');
          mVal.className = 'mock-hw-value';
          mVal.textContent = metrics[mi].value;
          mBox.appendChild(mLbl);
          mBox.appendChild(mVal);
          hwMetrics.appendChild(mBox);
        }

        var hwFoot = document.createElement('div');
        hwFoot.className = 'mock-hw-foot';

        var pathCell = document.createElement('div');
        pathCell.className = 'mock-path-cell';
        var pathLbl = document.createElement('span');
        pathLbl.className = 'mock-path-label';
        pathLbl.textContent = s1.workspacePathLabel;
        var pathCode = document.createElement('code');
        pathCode.className = 'mock-path-code';
        pathCode.textContent = s1.workspacePath;
        pathCell.appendChild(pathLbl);
        pathCell.appendChild(pathCode);

        var probeBtn = document.createElement('button');
        probeBtn.type = 'button';
        probeBtn.className = 'mock-probe-btn' + (state.setupProbeFlash ? ' is-probed' : '');
        if (state.setupProbing) {
          probeBtn.setAttribute('aria-busy', 'true');
          probeBtn.textContent = lang === 'zh' ? '探测中…' : 'Probing…';
        } else if (state.setupProbeFlash) {
          probeBtn.appendChild(buildSmallCheckSvg(12));
          var prOk = document.createElement('span');
          prOk.textContent = s1.probedBadge;
          probeBtn.appendChild(prOk);
        } else {
          probeBtn.appendChild(buildProbeSvg());
          var prTxt = document.createElement('span');
          prTxt.textContent = s1.probeBtn;
          probeBtn.appendChild(prTxt);
        }
        probeBtn.addEventListener('click', triggerSetupProbe);

        hwFoot.appendChild(pathCell);
        hwFoot.appendChild(probeBtn);

        hwCard.appendChild(hwMetrics);
        hwCard.appendChild(hwFoot);
        envWrap.appendChild(hwCard);
      } else {
        var sf = s1.sshFields || {};
        var sshGrid = document.createElement('div');
        sshGrid.className = 'mock-ssh-grid';

        var fieldDefs = [
          { span: 'span-8', label: sf.hostLabel, val: sf.hostVal },
          { span: 'span-4', label: sf.portLabel, val: sf.portVal },
          { span: 'span-6', label: sf.pathLabel, val: sf.pathVal },
          { span: 'span-6', label: sf.modeLabel, val: sf.modeVal }
        ];
        for (var fi = 0; fi < fieldDefs.length; fi++) {
          var fBox = document.createElement('div');
          fBox.className = 'mock-field ' + fieldDefs[fi].span;
          var fLbl = document.createElement('span');
          fLbl.className = 'mock-field-label';
          fLbl.textContent = fieldDefs[fi].label || '';
          var fIn = document.createElement('span');
          fIn.className = 'mock-field-input';
          fIn.textContent = fieldDefs[fi].val || '';
          fBox.appendChild(fLbl);
          fBox.appendChild(fIn);
          sshGrid.appendChild(fBox);
        }

        var sshFoot = document.createElement('div');
        sshFoot.className = 'mock-ssh-foot';

        var sshSummary = document.createElement('div');
        sshSummary.className = 'mock-path-cell';
        var sshCode = document.createElement('code');
        sshCode.className = 'mock-path-code';
        sshCode.textContent = (sf.hostVal || 'lab-compute.local') + ':' + (sf.portVal || '22');
        sshSummary.appendChild(sshCode);

        var sshBtn = document.createElement('button');
        sshBtn.type = 'button';
        sshBtn.className = 'mock-probe-btn' + (state.setupSshVerified ? ' is-probed' : '');
        if (state.setupSshVerified) {
          sshBtn.appendChild(buildSmallCheckSvg(12));
          var sshOk = document.createElement('span');
          sshOk.textContent = s1.probedBadge;
          sshBtn.appendChild(sshOk);
        } else {
          sshBtn.textContent = sf.connectBtn || '';
        }
        sshBtn.addEventListener('click', function () {
          state.setupSshVerified = !state.setupSshVerified;
          state.setupLocked = true;
          state.setupOpen = true;
          syncSetupUi();
        });

        sshFoot.appendChild(sshSummary);
        sshFoot.appendChild(sshBtn);
        sshGrid.appendChild(sshFoot);
        envWrap.appendChild(sshGrid);
      }

      stageEl.appendChild(envWrap);
    } else if (state.setupStep === 2 && ui.step2) {
      var s2 = ui.step2;
      stageEl.appendChild(makeStageHead(s2.heading, s2.sub, false));

      var libsGrid = document.createElement('div');
      libsGrid.className = 'mock-libs-grid';
      var libs = s2.libs || [];
      for (var li = 0; li < libs.length; li++) {
        (function (lib) {
          var isReady = Object.prototype.hasOwnProperty.call(state.setupLibReady, lib.id)
            ? !!state.setupLibReady[lib.id]
            : !!lib.ready;
          var card = document.createElement('button');
          card.type = 'button';
          card.className = 'mock-lib-card' + (isReady ? ' is-ready' : '');
          card.setAttribute('data-mock-lib', lib.id);
          card.setAttribute('aria-pressed', isReady ? 'true' : 'false');

          var lHead = document.createElement('span');
          lHead.className = 'mock-lib-head';
          var lName = document.createElement('strong');
          lName.className = 'mock-lib-name';
          lName.textContent = lib.name;

          var lBadge = document.createElement('span');
          lBadge.className = 'mock-lib-badge';
          if (isReady) {
            lBadge.appendChild(buildSmallCheckSvg(11));
          }
          var lBadgeTxt = document.createElement('span');
          lBadgeTxt.textContent = isReady ? s2.readyBadge : s2.pendingBadge;
          lBadge.appendChild(lBadgeTxt);

          lHead.appendChild(lName);
          lHead.appendChild(lBadge);

          var lDom = document.createElement('span');
          lDom.className = 'mock-lib-domains';
          lDom.textContent = lib.domains;

          var lFoot = document.createElement('span');
          lFoot.className = 'mock-lib-foot';
          var lRun = document.createElement('span');
          lRun.className = 'mock-runtime-pill';
          lRun.textContent = (lib.id === 'eit-banchlab' && isReady)
            ? 'Python 3.12 · P1 FEM'
            : lib.runtimeLabel;
          lFoot.appendChild(lRun);

          card.appendChild(lHead);
          card.appendChild(lDom);
          card.appendChild(lFoot);

          card.addEventListener('click', function () {
            state.setupLibReady[lib.id] = !isReady;
            state.setupLocked = true;
            state.setupOpen = true;
            syncSetupUi();
          });

          libsGrid.appendChild(card);
        })(libs[li]);
      }

      var libNote = document.createElement('p');
      libNote.className = 'mock-lib-note';
      libNote.textContent = s2.runtimeNote;

      stageEl.appendChild(libsGrid);
      stageEl.appendChild(libNote);
    } else if (ui.step3) {
      var s3 = ui.step3;
      stageEl.appendChild(makeStageHead(s3.heading, s3.sub, false));

      var apiWrap = document.createElement('div');
      apiWrap.className = 'mock-api-wrap';

      var credHost = document.createElement('div');
      credHost.className = 'mock-cred-host';
      var hostLbl = document.createElement('span');
      hostLbl.textContent = s3.hostLabel;
      var hostVal = document.createElement('strong');
      hostVal.textContent = s3.hostValue;
      credHost.appendChild(hostLbl);
      credHost.appendChild(hostVal);
      apiWrap.appendChild(credHost);

      var provRow = document.createElement('div');
      provRow.className = 'mock-provider-pills';
      provRow.setAttribute('role', 'group');
      var providers = s3.providers || [];
      for (var pv = 0; pv < providers.length; pv++) {
        (function (prov) {
          var isSel = prov === state.setupApiProvider;
          var pBtn = document.createElement('button');
          pBtn.type = 'button';
          pBtn.className = 'mock-provider-btn' + (isSel ? ' is-selected' : '');
          pBtn.setAttribute('data-api-provider', prov);
          pBtn.setAttribute('aria-pressed', isSel ? 'true' : 'false');
          pBtn.textContent = prov;
          pBtn.addEventListener('click', function () {
            state.setupApiProvider = prov;
            state.setupLocked = true;
            state.setupOpen = true;
            syncSetupUi();
          });
          provRow.appendChild(pBtn);
        })(providers[pv]);
      }
      apiWrap.appendChild(provRow);

      var fieldsRow = document.createElement('div');
      fieldsRow.className = 'mock-api-fields';

      var keyField = document.createElement('div');
      keyField.className = 'mock-field';
      var keyLbl = document.createElement('span');
      keyLbl.className = 'mock-field-label';
      keyLbl.textContent = s3.keyLabel;
      var keyVal = document.createElement('span');
      keyVal.className = 'mock-field-input';
      keyVal.textContent = s3.keyPlaceholder;
      keyField.appendChild(keyLbl);
      keyField.appendChild(keyVal);

      var modelField = document.createElement('div');
      modelField.className = 'mock-field';
      var modelLbl = document.createElement('span');
      modelLbl.className = 'mock-field-label';
      modelLbl.textContent = s3.modelLabel;
      var modelVal = document.createElement('span');
      modelVal.className = 'mock-field-input';
      modelVal.id = 'setup-mock-model-val';
      modelVal.textContent = (s3.providerModels && s3.providerModels[state.setupApiProvider]) || s3.modelValue;
      modelField.appendChild(modelLbl);
      modelField.appendChild(modelVal);

      fieldsRow.appendChild(keyField);
      fieldsRow.appendChild(modelField);
      apiWrap.appendChild(fieldsRow);

      var apiNote = document.createElement('p');
      apiNote.className = 'mock-api-note';
      apiNote.textContent = s3.note;
      apiWrap.appendChild(apiNote);

      stageEl.appendChild(apiWrap);
    }

    /* Footer controls */
    if (prevBtn) {
      prevBtn.textContent = ui.prev;
      prevBtn.disabled = state.setupStep <= 0;
    }
    if (dotsEl) {
      dotsEl.innerHTML = '';
      for (var d = 0; d < steps.length; d++) {
        var dot = document.createElement('span');
        if (d === state.setupStep) {
          dot.className = 'is-current';
        } else if (d < state.setupStep) {
          dot.className = 'is-past';
        }
        dotsEl.appendChild(dot);
      }
    }
    if (skipBtn) {
      skipBtn.textContent = ui.skip;
    }
    if (nextBtn) {
      nextBtn.textContent = state.setupStep >= steps.length - 1 ? ui.finish : ui.next;
    }
  }

  function syncSetupUi() {
    renderSetupSteps();
    renderSetupPreview();
  }

  function renderSourceLauncher() {
    var cfg = DATA.RELEASE_CONFIG;
    var srcTabs = document.querySelectorAll('#source-tabs .seg-btn');
    for (var s = 0; s < srcTabs.length; s++) {
      var osKey = srcTabs[s].getAttribute('data-source-os');
      var active = osKey === state.sourceOs;
      srcTabs[s].classList.toggle('is-active', active);
      srcTabs[s].setAttribute('aria-selected', active ? 'true' : 'false');
    }
    var srcCode = $('source-cmd-code');
    if (srcCode) {
      var pObj = cfg.platforms[state.sourceOs] || cfg.platforms.macos;
      var lines = pObj.sourceLines || [pObj.sourceCommand];
      srcCode.innerHTML = '';
      for (var li = 0; li < lines.length; li++) {
        var lineEl = document.createElement('span');
        lineEl.className = 'cmd-line';
        var prEl = document.createElement('span');
        prEl.className = 'cmd-prompt';
        prEl.setAttribute('aria-hidden', 'true');
        prEl.textContent = '$';
        var cmdEl = document.createElement('span');
        cmdEl.textContent = lines[li];
        lineEl.appendChild(prEl);
        lineEl.appendChild(cmdEl);
        srcCode.appendChild(lineEl);
      }
    }
  }

  function renderDownloadAndFooter() {
    var cfg = DATA.RELEASE_CONFIG;
    var lang = state.lang;

    /* 1-Row x 4-Column Desktop Installers (all 3 platforms neutral) */
    var listEl = $('download-platform-list');
    if (listEl) {
      listEl.innerHTML = '';
      for (var i = 0; i < cfg.platformOrder.length; i++) {
        var pid = cfg.platformOrder[i];
        var p = cfg.platforms[pid];

        var card = document.createElement('div');
        card.className = 'platform-card';
        card.setAttribute('data-platform', pid);

        var top = document.createElement('div');
        top.className = 'platform-card-top';

        var head = document.createElement('div');
        head.className = 'platform-head';
        var iconWrap = document.createElement('span');
        iconWrap.className = 'platform-os-icon';
        iconWrap.appendChild(buildOsSvg(pid));
        var titleEl = document.createElement('strong');
        titleEl.className = 'platform-title';
        titleEl.textContent = pickText(p.label, lang);
        head.appendChild(iconWrap);
        head.appendChild(titleEl);

        var archEl = document.createElement('span');
        archEl.className = 'platform-arch';
        archEl.textContent = p.arch;

        top.appendChild(head);
        top.appendChild(archEl);

        var foot = document.createElement('div');
        foot.className = 'platform-card-foot';

        var aEl = document.createElement('a');
        aEl.className = 'btn platform-dl-btn';
        aEl.href = p.url;
        aEl.setAttribute('download', p.filename);
        aEl.appendChild(buildDownloadArrowSvg());
        var btnLbl = document.createElement('span');
        btnLbl.textContent = pickText(p.downloadBtn, lang);
        aEl.appendChild(btnLbl);

        foot.appendChild(aEl);

        if (p.portableUrl && p.portableLabel) {
          var noteEl = document.createElement('span');
          noteEl.className = 'platform-note';
          var pLink = document.createElement('a');
          pLink.className = 'platform-portable-link';
          pLink.href = p.portableUrl;
          pLink.setAttribute('download', p.portableFilename || '');
          pLink.textContent = pickText(p.portableLabel, lang);
          noteEl.appendChild(pLink);
          foot.appendChild(noteEl);
        }

        card.appendChild(top);
        card.appendChild(foot);
        listEl.appendChild(card);
      }
    }

    /* Multiline $-prefixed source launcher command */
    renderSourceLauncher();

    /* Interactive 4-step first-run SetupShell preview */
    syncSetupUi();

    var allRel = $('all-releases-link');
    if (allRel && cfg.tagUrl) allRel.href = cfg.tagUrl;

    var footerVer = $('footer-ver');
    if (footerVer && cfg.version) footerVer.textContent = 'v' + cfg.version;

    /* Footer BibTeX, repos (description left, link slug right) & GitHub links */
    var bibEl = $('bibtex-code');
    if (bibEl) bibEl.textContent = cfg.bibtex;

    var repoList = $('footer-repo-list');
    if (repoList) {
      repoList.innerHTML = '';
      for (var r = 0; r < cfg.repositories.length; r++) {
        var repo = cfg.repositories[r];
        var rli = document.createElement('li');
        var a = document.createElement('a');
        a.href = repo.url;
        a.target = '_blank';
        a.rel = 'noopener noreferrer';
        var rr = document.createElement('span');
        rr.className = 'footer-repo-role';
        setBrandText(rr, pickText(repo.role, lang));
        var rn = document.createElement('span');
        rn.className = 'footer-repo-name';
        rn.textContent = repo.name;
        a.appendChild(rr);
        a.appendChild(rn);
        rli.appendChild(a);
        repoList.appendChild(rli);
      }
    }

    var bottomLinks = $('footer-bottom-links');
    if (bottomLinks && cfg.footerLinks) {
      bottomLinks.innerHTML = '';
      for (var fl = 0; fl < cfg.footerLinks.length; fl++) {
        var fItem = cfg.footerLinks[fl];
        var fa = document.createElement('a');
        fa.href = fItem.url;
        fa.target = '_blank';
        fa.rel = 'noopener noreferrer';
        fa.textContent = pickText(fItem.label, lang);
        bottomLinks.appendChild(fa);
      }
    }
  }

  /* =========================================================================
   * 6. Bilingual EN / Mixed-CN Application
   * ========================================================================= */
  function applyLanguage(lang) {
    state.lang = lang === 'zh' ? 'zh' : 'en';
    document.documentElement.lang = state.lang === 'zh' ? 'zh-CN' : 'en';

    var langBtns = document.querySelectorAll('#lang-toggle .seg-btn');
    for (var i = 0; i < langBtns.length; i++) {
      var isAct = langBtns[i].getAttribute('data-lang') === state.lang;
      langBtns[i].classList.toggle('is-active', isAct);
      langBtns[i].setAttribute('aria-pressed', isAct ? 'true' : 'false');
    }

    var els = document.querySelectorAll('[data-i18n]');
    for (var j = 0; j < els.length; j++) {
      var key = els[j].getAttribute('data-i18n');
      var val = DATA.t(state.lang, key);
      if (typeof val === 'string' && val) {
        setBrandText(els[j], val);
      }
    }

    var scrollCueEl = $('hero-scroll-cue');
    if (scrollCueEl) {
      var cueAria = DATA.t(state.lang, 'hero.scrollCue');
      if (cueAria) scrollCueEl.setAttribute('aria-label', cueAria);
    }

    /* Re-render dynamic blocks without losing current workbench act or progress */
    renderCaseStaticShell();
    renderComposerToolbar();
    var promptText = $('wb-prompt-text');
    var promptBubble = $('wb-prompt-bubble');
    if (promptText && promptBubble && !promptBubble.classList.contains('is-collapsed')) {
      promptText.textContent = pickText(getCase().prompt, state.lang);
    }
    updateActPills();
    renderVisuals();
    updateLoopButtonLabel();
    if (state.loopMode === 'idle' || state.loopMode === 'complete') {
      renderLoopInspector(null, 'overview');
    } else {
      var seqCur = DATA.loopSequence[state.loopIndex % DATA.loopSequence.length];
      var inspId = state.loopMode === 'pinned' ? state.loopPinnedNode : seqCur.node;
      renderLoopInspector(inspId, state.loopMode === 'pinned' ? 'pinned' : 'playing');
    }
    renderLibraries({ immediateIndicator: true });
    renderWhyLedger();
    renderDownloadAndFooter();
  }

  /* =========================================================================
   * 7. Clipboard Helper
   * ========================================================================= */
  function copyText(text, btn, idleKey, copiedKey) {
    function flash() {
      btn.textContent = DATA.t(state.lang, copiedKey);
      global.setTimeout(function () {
        btn.textContent = DATA.t(state.lang, idleKey);
      }, 1800);
    }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(flash, function () {
        fallbackCopy(text);
        flash();
      });
    } else {
      fallbackCopy(text);
      flash();
    }
  }

  function fallbackCopy(text) {
    var ta = document.createElement('textarea');
    ta.value = text;
    ta.setAttribute('readonly', '');
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    try { document.execCommand('copy'); } catch (e) { /* ignore */ }
    document.body.removeChild(ta);
  }

  /* =========================================================================
   * 8. Event Wiring & Observers
   * ========================================================================= */
  function bindEvents() {
    /* Language toggle */
    document.querySelectorAll('#lang-toggle .seg-btn').forEach(function (btn) {
      btn.addEventListener('click', function () {
        applyLanguage(btn.getAttribute('data-lang'));
        measureHeroDockMetrics();
        syncHeroScroll(true);
      });
    });

    /* Scale toggle (Log / Linear) */
    document.querySelectorAll('#wb-scale-toggle .seg-btn').forEach(function (btn) {
      btn.addEventListener('click', function () {
        state.scale = btn.getAttribute('data-scale') === 'linear' ? 'linear' : 'log';
        document.querySelectorAll('#wb-scale-toggle .seg-btn').forEach(function (b) {
          var active = b.getAttribute('data-scale') === state.scale;
          b.classList.toggle('is-active', active);
          b.setAttribute('aria-pressed', active ? 'true' : 'false');
        });
        renderVisuals();
      });
    });

    /* Mobile workbench tabs */
    document.querySelectorAll('.wb-mobile-tab').forEach(function (btn) {
      btn.addEventListener('click', function () {
        state.mobileTab = btn.getAttribute('data-wb-tab') || 'stream';
        var frame = $('workbench-frame');
        if (frame) frame.setAttribute('data-mobile-tab', state.mobileTab);
        document.querySelectorAll('.wb-mobile-tab').forEach(function (b) {
          var active = b.getAttribute('data-wb-tab') === state.mobileTab;
          b.classList.toggle('is-active', active);
          b.setAttribute('aria-selected', active ? 'true' : 'false');
        });
        if (state.mobileTab === 'diagnostics') {
          wbPool.raf(renderVisuals);
        }
      });
    });

    /* Hero explore button, scroll cue & nav Demo jump -> glide straight into Workbench */
    var exploreBtn = $('hero-explore-btn');
    if (exploreBtn) exploreBtn.addEventListener('click', scrollToWorkbench);

    var scrollCue = $('hero-scroll-cue');
    if (scrollCue) scrollCue.addEventListener('click', scrollToWorkbench);

    var navDemo = document.querySelector('.site-nav a[data-nav="demo"]');
    if (navDemo) {
      navDemo.addEventListener('click', function (e) {
        if (isStickyHeroEnabled() && state.scrollCurrentP < 0.7) {
          e.preventDefault();
          scrollToWorkbench();
        }
      });
    }

    /* Interactive Composer Toolbar: New Experiment, Model selector, Permission mode, Send / Stop */
    var newExpBtn = $('wb-new-exp-btn');
    if (newExpBtn) {
      newExpBtn.addEventListener('click', function () {
        state.wbAutoStarted = true;
        startCaseReplay('ct');
      });
    }

    var modelBtn = $('wb-model-btn');
    if (modelBtn) {
      modelBtn.addEventListener('click', function () {
        var models = DATA.t(state.lang, 'wb.composerModels') || ['Claude Sonnet 4.6 · High'];
        state.modelIdx = (state.modelIdx + 1) % models.length;
        renderComposerToolbar();
      });
    }

    var policyBtn = $('wb-policy-btn');
    if (policyBtn) {
      policyBtn.addEventListener('click', function () {
        var policies = DATA.t(state.lang, 'wb.composerPolicies') || ['Ask-me'];
        state.policyIdx = (state.policyIdx + 1) % policies.length;
        renderComposerToolbar();
      });
    }

    var sendBtn = $('wb-send-btn');
    if (sendBtn) {
      sendBtn.addEventListener('click', function () {
        state.wbAutoStarted = true;
        if (state.wbPlaying) {
          state.wbRunToken++;
          wbPool.clear();
          state.wbPlaying = false;
          setComposerText('', false);
          setWorkbenchFocus('idle');
          updateActPills();
        } else {
          startCaseReplay(state.caseId);
        }
      });
    }

    /* Case switches (left sidebar) */
    function handleCaseSelect(cid) {
      if (!DATA.cases[cid]) return;
      state.wbAutoStarted = true;
      startCaseReplay(cid);
    }

    document.querySelectorAll('.wb-session-btn').forEach(function (btn) {
      btn.addEventListener('click', function () {
        handleCaseSelect(btn.getAttribute('data-case-trigger'));
      });
    });

    /* Collapsible semantic trace disclosure (0fr <-> 1fr) */
    var traceToggle = $('wb-trace-toggle');
    if (traceToggle) {
      traceToggle.addEventListener('click', function () {
        setTraceOpen(!state.traceOpen);
      });
    }

    /* Right rail dual tabs (Experiments / Code & Commands) */
    document.querySelectorAll('.wb-rail-tab[data-rail-tab]').forEach(function (tab) {
      tab.addEventListener('click', function () {
        setRailTab(tab.getAttribute('data-rail-tab'));
      });
    });

    /* Case 1 FBP vs TV-FISTA thoracic slice comparison toggle */
    document.querySelectorAll('#wb-ct-compare-toggle .seg-btn').forEach(function (btn) {
      btn.addEventListener('click', function () {
        state.ctMethod = btn.getAttribute('data-ct-method') === 'fbp' ? 'fbp' : 'tvfista';
        renderCtCompareToggle();
        renderVisuals();
      });
    });

    /* Copy grounded reply button */
    var copyReplyBtn = $('wb-copy-reply');
    if (copyReplyBtn) {
      copyReplyBtn.addEventListener('click', function () {
        var c = getCase();
        var text = pickText(c.reply && c.reply.copyText, state.lang);
        var lblEl = $('wb-copy-reply-label') || copyReplyBtn;
        if (text) copyText(text, lblEl, 'wb.copyReply', 'wb.copiedReply');
      });
    }

    /* Act pills */
    document.querySelectorAll('.ctrl-pill[data-act]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        state.wbAutoStarted = true;
        var act = Number(btn.getAttribute('data-act'));
        jumpToAct(act, { autoplay: false });
      });
    });

    /* Play / Pause / Replay workbench */
    var playBtn = $('wb-play-pause');
    if (playBtn) {
      playBtn.addEventListener('click', function () {
        state.wbAutoStarted = true;
        if (prefersReducedMotion()) {
          jumpToAct(3, { autoplay: false, immediate: true });
          return;
        }
        if (state.wbPlaying) {
          state.wbRunToken++;
          wbPool.clear();
          state.wbPlaying = false;
          setComposerText('', false);
          setWorkbenchFocus('idle');
          updateActPills();
        } else {
          startCaseReplay(state.caseId);
        }
      });
    }

    /* Replay optical-scan intro showcase */
    var replayIntro = $('wb-replay-intro');
    if (replayIntro) {
      replayIntro.addEventListener('click', replayHeroIntro);
    }

    /* Passive scroll listener driving Apple sticky Hero choreography */
    global.addEventListener('scroll', function () {
      syncHeroScroll(false);
    }, { passive: true });

    /* Agent Loop interactive pinning, blank-area panorama reset & 1-round replay */
    function toggleLoopNodePin(id) {
      state.loopHasAutoPlayed = true;
      if (state.loopMode === 'pinned' && state.loopPinnedNode === id) {
        state.loopPinnedNode = null;
        state.loopMode = 'complete';
      } else {
        state.loopPinnedNode = id;
        state.loopMode = 'pinned';
      }
      syncLoopRunner();
    }

    document.querySelectorAll('[data-loop-node]').forEach(function (el) {
      var id = el.getAttribute('data-loop-node');
      el.addEventListener('click', function (e) {
        /* Prevent inner domain tile click from bubbling to parent scientific box */
        e.stopPropagation();
        toggleLoopNodePin(id);
      });
      el.addEventListener('keydown', function (e) {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          e.stopPropagation();
          toggleLoopNodePin(id);
        }
      });
    });

    var sciGroup = $('node-scientific');
    if (sciGroup) {
      sciGroup.addEventListener('click', function (e) {
        if (e.target.closest('.arch-domain-tile') || e.target.closest('[data-loop-node]')) return;
        e.stopPropagation();
        toggleLoopNodePin('scientific');
      });
    }

    var loopStage = $('loop-stage');
    if (loopStage) {
      loopStage.addEventListener('click', function (e) {
        if (state.loopMode !== 'pinned') return;
        if (e.target.closest('[data-loop-node]') || e.target.closest('#node-scientific') || e.target.closest('#loop-inspector')) return;
        state.loopPinnedNode = null;
        state.loopMode = 'complete';
        syncLoopRunner();
      });
    }

    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') {
        if (state.setupOpen) {
          var drawerEl = $('setup-preview-drawer');
          var focusInDrawer = !!(drawerEl && document.activeElement && drawerEl.contains(document.activeElement));
          closeSetupDrawer(focusInDrawer);
        }
        if (state.loopMode === 'pinned') {
          state.loopPinnedNode = null;
          state.loopMode = 'complete';
          syncLoopRunner();
        }
      }
    });

    var loopPause = $('loop-pause-btn');
    if (loopPause) {
      loopPause.addEventListener('click', function () {
        state.loopHasAutoPlayed = true;
        if (state.loopMode === 'playing') {
          state.loopMode = 'paused';
          syncLoopRunner();
        } else if (state.loopMode === 'paused') {
          state.loopMode = 'playing';
          syncLoopRunner();
        } else {
          startLoopOneRound();
        }
      });
    }

    /* Library tabs + keyboard arrow / Home / End navigation */
    var libTabs = Array.prototype.slice.call(document.querySelectorAll('.lib-tab'));
    libTabs.forEach(function (tab, idx) {
      tab.addEventListener('click', function () {
        var nextLib = tab.getAttribute('data-lib');
        if (nextLib === state.activeLib) return;
        state.activeLib = nextLib;
        state.activeFamilyKey = null;
        state.activeMethodName = null;
        renderLibraries({ animate: true });
      });
      tab.addEventListener('keydown', function (e) {
        var targetIdx = -1;
        if (e.key === 'ArrowDown' || e.key === 'ArrowRight') {
          targetIdx = (idx + 1) % libTabs.length;
        } else if (e.key === 'ArrowUp' || e.key === 'ArrowLeft') {
          targetIdx = (idx - 1 + libTabs.length) % libTabs.length;
        } else if (e.key === 'Home') {
          targetIdx = 0;
        } else if (e.key === 'End') {
          targetIdx = libTabs.length - 1;
        }
        if (targetIdx !== -1) {
          e.preventDefault();
          var targetTab = libTabs[targetIdx];
          targetTab.focus();
          targetTab.click();
        }
      });
    });

    document.querySelectorAll('#lib-subtabs .seg-btn').forEach(function (btn) {
      btn.addEventListener('click', function () {
        var nextSub = btn.getAttribute('data-sublib');
        if (nextSub === state.activeSublib) return;
        state.activeSublib = nextSub;
        state.activeFamilyKey = null;
        state.activeMethodName = null;
        renderLibraries({ animate: true });
      });
    });

    var libBackBtn = $('lib-back-to-list');
    if (libBackBtn) {
      libBackBtn.addEventListener('click', function () {
        var dir = $('lib-directory');
        if (dir) {
          dir.scrollIntoView({
            behavior: prefersReducedMotion() ? 'auto' : 'smooth',
            block: 'start'
          });
        }
      });
    }

    /* Source launcher tabs & copy buttons */
    document.querySelectorAll('#source-tabs .seg-btn').forEach(function (btn) {
      btn.addEventListener('click', function () {
        state.sourceOs = btn.getAttribute('data-source-os');
        renderSourceLauncher();
      });
    });

    /* Interactive First-Run SetupShell Preview Drawer */
    var setupBlock = document.querySelector('.setup-block');
    if (setupBlock) {
      setupBlock.addEventListener('mouseenter', function () {
        cancelSetupHoverClose();
      });
      setupBlock.addEventListener('mouseleave', function () {
        if (!canHoverFine()) return;
        if (state.setupLocked || !state.setupOpen) return;
        cancelSetupHoverClose();
        state.setupHoverTimer = global.setTimeout(function () {
          state.setupHoverTimer = null;
          if (!state.setupLocked) {
            state.setupOpen = false;
            syncSetupUi();
          }
        }, 240);
      });
    }

    var setupCloseBtn = $('setup-preview-close');
    if (setupCloseBtn) {
      setupCloseBtn.addEventListener('click', function () {
        closeSetupDrawer(false);
      });
    }

    var setupPrevBtn = $('setup-mock-prev');
    if (setupPrevBtn) {
      setupPrevBtn.addEventListener('click', function () {
        if (state.setupStep > 0) {
          cancelSetupHoverClose();
          state.setupStep -= 1;
          state.setupLocked = true;
          state.setupOpen = true;
          syncSetupUi();
        }
      });
    }

    var setupSkipBtn = $('setup-mock-skip');
    if (setupSkipBtn) {
      setupSkipBtn.addEventListener('click', function () {
        closeSetupDrawer(false);
      });
    }

    var setupNextBtn = $('setup-mock-next');
    if (setupNextBtn) {
      setupNextBtn.addEventListener('click', function () {
        var steps = DATA.t(state.lang, 'download.steps') || [];
        var maxIdx = Math.max(0, steps.length - 1);
        if (state.setupStep < maxIdx) {
          cancelSetupHoverClose();
          state.setupStep += 1;
          state.setupLocked = true;
          state.setupOpen = true;
          syncSetupUi();
        } else {
          closeSetupDrawer(false);
        }
      });
    }

    var copySrc = $('copy-source-btn');
    if (copySrc) {
      copySrc.addEventListener('click', function () {
        var pObj = DATA.RELEASE_CONFIG.platforms[state.sourceOs] || DATA.RELEASE_CONFIG.platforms.macos;
        copyText(pObj.sourceCommand, copySrc, 'download.copyCmd', 'download.copied');
      });
    }

    var copyBib = $('copy-bibtex-btn');
    if (copyBib) {
      copyBib.addEventListener('click', function () {
        copyText(DATA.RELEASE_CONFIG.bibtex, copyBib, 'footer.copyBibtex', 'footer.copied');
      });
    }

    /* Pause animations when browser tab goes hidden */
    document.addEventListener('visibilitychange', function () {
      if (document.hidden) {
        stopLoopTimer();
      } else {
        syncLoopRunner();
      }
      syncHeroBgLoop(false);
    });

    /* React immediately to live prefers-reduced-motion OS/browser toggles */
    if (REDUCED_MQ) {
      var handleReducedMotionChange = function () {
        if (prefersReducedMotion()) {
          revealAllImmediately();
        }
        if (prefersReducedMotion() && state.heroBgRaf) {
          global.cancelAnimationFrame(state.heroBgRaf);
          state.heroBgRaf = null;
          state.heroBgLastTs = 0;
        }
        global.requestAnimationFrame(function () {
          measureHeroDockMetrics();
          syncHeroScroll(true);
          syncHeroBgLoop(true);
          syncLoopRunner();
        });
      };
      if (REDUCED_MQ.addEventListener) {
        REDUCED_MQ.addEventListener('change', handleReducedMotionChange);
      } else if (REDUCED_MQ.addListener) {
        REDUCED_MQ.addListener(handleReducedMotionChange);
      }
    }

    /* Viewport observer: observe #loop-stage at threshold 0.6 + 300ms beat so user never misses step 1 */
    if ('IntersectionObserver' in global) {
      var loopStageObs = $('loop-stage');
      if (loopStageObs) {
        var loopStartDelayTimer = null;
        var io = new IntersectionObserver(function (entries) {
          var inView = state.loopInView;
          for (var i = 0; i < entries.length; i++) {
            inView = entries[i].isIntersecting;
          }
          state.loopInView = inView;
          if (inView && !state.loopHasAutoPlayed) {
            state.loopHasAutoPlayed = true;
            if (loopStartDelayTimer) global.clearTimeout(loopStartDelayTimer);
            loopStartDelayTimer = global.setTimeout(function () {
              loopStartDelayTimer = null;
              if (state.loopInView && state.loopMode === 'idle') {
                startLoopOneRound();
              }
            }, 300);
          } else if (state.loopMode === 'playing') {
            syncLoopRunner();
          }
        }, { threshold: 0.6 });
        io.observe(loopStageObs);
      }

      /* Active nav highlighting */
      var sections = ['demo', 'loop', 'libraries', 'why-cira', 'download'];
      var navIo = new IntersectionObserver(function (entries) {
        for (var i = 0; i < entries.length; i++) {
          if (entries[i].isIntersecting) {
            var sid = entries[i].target.id;
            document.querySelectorAll('.site-nav a').forEach(function (a) {
              a.classList.toggle('is-current', a.getAttribute('data-nav') === sid);
            });
          }
        }
      }, { rootMargin: '-35% 0px -55% 0px' });
      sections.forEach(function (id) {
        var s = $(id);
        if (s) navIo.observe(s);
      });
    }

    /* Keep orthogonal Agent Loop SVG wires, Hero dock metrics & HiDPI Canvas crisp on resize */
    var resizeTimer = null;
    function scheduleLayoutRefresh() {
      if (resizeTimer) global.clearTimeout(resizeTimer);
      resizeTimer = global.setTimeout(function () {
        measureHeroDockMetrics();
        syncHeroScroll(true);
        syncHeroBgLoop(true);
        buildArchWires();
        renderVisuals();
        updateLibTabIndicator(true);
      }, 90);
    }
    global.addEventListener('resize', scheduleLayoutRefresh, { passive: true });
    if ('ResizeObserver' in global) {
      var ro = new ResizeObserver(scheduleLayoutRefresh);
      if ($('loop-stage')) ro.observe($('loop-stage'));
      if ($('hero-sticky')) ro.observe($('hero-sticky'));
      if ($('lib-tabs-bar')) ro.observe($('lib-tabs-bar'));
    }
  }

  /* =========================================================================
   * 8b. One-Shot Subtle Viewport Scroll Reveals (Reduced-Motion Safe)
   * ========================================================================= */
  var revealObserver = null;

  function revealAllImmediately() {
    var nodes = document.querySelectorAll('[data-reveal]');
    for (var i = 0; i < nodes.length; i++) {
      nodes[i].classList.add('is-revealed');
    }
    if (revealObserver) {
      revealObserver.disconnect();
      revealObserver = null;
    }
  }

  function initScrollReveals() {
    state.revealsInitialized = true;
    var nodes = document.querySelectorAll('[data-reveal]');
    if (!nodes.length) return;
    if (prefersReducedMotion() || !('IntersectionObserver' in global)) {
      revealAllImmediately();
      return;
    }
    document.documentElement.classList.add('has-reveal-js');
    if (revealObserver) revealObserver.disconnect();
    revealObserver = new IntersectionObserver(function (entries) {
      for (var i = 0; i < entries.length; i++) {
        if (entries[i].isIntersecting) {
          entries[i].target.classList.add('is-revealed');
          revealObserver.unobserve(entries[i].target);
        }
      }
    }, { threshold: 0.1, rootMargin: '0px 0px -36px 0px' });

    for (var j = 0; j < nodes.length; j++) {
      if (!nodes[j].classList.contains('is-revealed')) {
        revealObserver.observe(nodes[j]);
      }
    }
  }

  /* =========================================================================
   * 9. Boot
   * ========================================================================= */
  function init() {
    applyLanguage('en');
    resetWorkbenchBlank('ct');
    bindEvents();
    initScrollReveals();
    measureHeroDockMetrics();
    syncHeroScroll(true);
    syncHeroBgLoop(true);
    buildArchWires();
    updateLibTabIndicator(true);

    /* Recompute metrics & wires once webfonts settle */
    if (document.fonts && document.fonts.ready) {
      document.fonts.ready.then(function () {
        measureHeroDockMetrics();
        syncHeroScroll(true);
        syncHeroBgLoop(true);
        buildArchWires();
        renderVisuals();
        updateLibTabIndicator(true);
      });
    }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})(typeof window !== 'undefined' ? window : globalThis);
