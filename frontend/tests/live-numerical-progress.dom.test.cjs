// DOM tests for Wave 6 live numerical progress panel, multi-run queue,
// sub-phase anti-freeze honesty, paused scheduling notice, and conversation anchor sync.
const test = require('node:test');
const assert = require('node:assert/strict');
const { mkdirSync, mkdtempSync, rmSync } = require('node:fs');
const path = require('node:path');
const { JSDOM } = require('jsdom');

const dom = new JSDOM('<!doctype html><html><body></body></html>', {
  url: 'http://localhost/',
  pretendToBeVisual: true,
});

for (const name of [
  'window',
  'document',
  'location',
  'history',
  'HTMLElement',
  'SVGElement',
  'Node',
  'localStorage',
  'sessionStorage',
  'Event',
  'MouseEvent',
  'KeyboardEvent',
  'CustomEvent',
  'getComputedStyle',
  'MutationObserver',
  'ResizeObserver',
]) {
  if (dom.window[name]) global[name] = dom.window[name];
}
if (!global.ResizeObserver) {
  global.ResizeObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
}
if (!global.matchMedia) {
  global.matchMedia = () => ({
    matches: false,
    media: '',
    onchange: null,
    addListener() {},
    removeListener() {},
    addEventListener() {},
    removeEventListener() {},
    dispatchEvent() {
      return false;
    },
  });
}
global.innerWidth = 1440;
dom.window.innerWidth = 1440;
global.requestAnimationFrame = (cb) => setTimeout(cb, 0);
global.cancelAnimationFrame = clearTimeout;
if (!global.HTMLElement.prototype.scrollIntoView) {
  global.HTMLElement.prototype.scrollIntoView = () => {};
}

const React = require('react');
const {
  act,
  render,
  screen,
  fireEvent,
  within,
  cleanup,
} = require('@testing-library/react');

const cache = path.join(__dirname, '../.cache/tests');
mkdirSync(cache, { recursive: true });
const temp = mkdtempSync(path.join(cache, 'live-progress-'));

test.after(() => {
  rmSync(temp, { recursive: true, force: true });
  dom.window.close();
});

try {
  require('esbuild').buildSync({
    entryPoints: {
      numerical: path.join(
        __dirname,
        '../src/features/workflows/NumericalProgress.tsx',
      ),
      runcard: path.join(__dirname, '../src/features/workflows/RunCard.tsx'),
      workflowpanel: path.join(__dirname, '../src/features/WorkflowPanel.tsx'),
    },
    outdir: temp,
    outExtension: { '.js': '.cjs' },
    bundle: true,
    platform: 'node',
    format: 'cjs',
    jsx: 'automatic',
    external: ['react', 'react-dom', 'react/jsx-runtime'],
    loader: { '.css': 'empty' },
  });
} catch (error) {
  rmSync(temp, { recursive: true, force: true });
  throw error;
}

const NumericalMod = require(path.join(temp, 'numerical.cjs'));
const NumericalProgress = NumericalMod.default;
const RunCard = require(path.join(temp, 'runcard.cjs')).default;
const WorkflowPanelMod = require(path.join(temp, 'workflowpanel.cjs'));
const WorkflowPanel = WorkflowPanelMod.default;

test('unconfirmed, failed and cancelled jobs do not advertise completed output or another run’s trajectory', () => {
  const row = { run_id: 'fbp', algorithm_id: 'fbp', reason_code: 'closed_form', records: [], alive: false };
  for (const status of ['unknown', 'failed', 'cancelled']) {
    const run = { ...row, status };
    const state = NumericalMod.normalizeRunState(run, true);
    assert.equal(state, status);
    assert.doesNotMatch(NumericalMod.localizeNumericalReason(run, state), /已生成/);
  }
  const {container} = render(React.createElement(NumericalProgress, {
    data: {runs: [{...row, status: 'completed'}]}, library: 'ct', selectedRunId: 'missing',
    embedded: true, flowTerminal: true,
  }));
  assert.equal(container.querySelector('[data-run-id]'), null);
  assert.ok(screen.getByText('该次运行没有数值轨迹记录。'));
});

function makeController(overrides = {}) {
  return {
    drafts: [],
    flows: [],
    numerics: {},
    assets: [],
    catalog: [],
    environment: { display_name: '本地 GPU 环境' },
    loading: false,
    stale: false,
    error: '',
    catalogError: '',
    refresh: async () => {},
    refreshCapabilities: async () => {},
    upsertDraft() {},
    upsertFlow() {},
    ...overrides,
  };
}

test.afterEach(() => {
  cleanup();
  localStorage.clear();
  sessionStorage.clear();
});

test('1) USCT active run renders deterministic step progress bar (第 12 / 20 步 · 60%), elapsed time, primary metric, and live SVG convergence curve', () => {
  const data = {
    workflow_id: 'flow-usct-live',
    runs: [
      {
        run_id: 'run-usct-cgls-1',
        status: 'running',
        algorithm_id: 'straight_cgls',
        variant: 'cgls',
        iteration_unit: 'outer_iteration',
        supported: true,
        availability: 'available',
        phase: 'numerical_solver',
        phase_label: '反演计算',
        phase_index: 2,
        phase_total: 4,
        current_iteration: 12,
        max_iterations: 20,
        is_closed_form: false,
        elapsed_s: 14,
        alive: true,
        reason_code: 'live_trace',
        records: [
          { iteration: 1, relative_residual: 0.82, residual_norm: 41.2 },
          { iteration: 6, relative_residual: 0.24, residual_norm: 12.1 },
          { iteration: 12, relative_residual: 0.048, residual_norm: 2.4 },
        ],
      },
    ],
  };

  const { container } = render(
    React.createElement(NumericalProgress, {
      data,
      library: 'usct',
      paused: false,
      flowTerminal: false,
    }),
  );

  // Header shows short algorithm name, phase badge, elapsed time.
  assert.ok(screen.getByText('CGLS'));
  assert.ok(screen.getByText('反演计算'));
  assert.ok(screen.getByText('14s'));

  // Deterministic step progress bar with exact 12 / 20 · 60% and ARIA attributes.
  assert.ok(screen.getByText('第 12 / 20 步 · 60%'));
  const progressbar = screen.getByRole('progressbar', { name: '迭代步数进度' });
  assert.equal(progressbar.getAttribute('aria-valuenow'), '12');
  assert.equal(progressbar.getAttribute('aria-valuemax'), '20');
  const fill = container.querySelector('.numerical-progress-fill');
  assert.equal(fill.style.width, '60%');

  // Primary metric readout shows relative residual.
  assert.ok(container.querySelector('.numerical-live-metric'));
  assert.match(
    container.querySelector('.numerical-live-metric').textContent,
    /相对残差.*0\.048/,
  );

  // Convergence SVG curve renders with localized iteration unit & keyboard inspection works.
  const svg = container.querySelector('svg.numerical-chart');
  assert.ok(svg);
  assert.ok(svg.querySelector('polyline'));
  assert.ok(screen.getByText('迭代 12'));
  assert.equal(svg.textContent.includes('outer_iteration'), false);
  assert.match(svg.textContent, /外层迭代/);

  fireEvent.keyDown(svg, { key: 'Home' });
  assert.ok(screen.getByText('查看点'));
  assert.ok(screen.getByText('迭代 1'));

  fireEvent.keyDown(svg, { key: 'Escape' });
  assert.ok(screen.getByText('最新'));
  assert.ok(screen.getByText('迭代 12'));
});

test('2) Multi-algorithm run queue displays completed / running / queued runs and switches curve on click', () => {
  const data = {
    workflow_id: 'flow-multi-1',
    runs: [
      {
        run_id: 'run-1-cgls',
        status: 'succeeded',
        algorithm_id: 'straight_cgls',
        variant: 'cgls',
        phase: 'finished',
        phase_label: '已完成',
        current_iteration: 20,
        max_iterations: 20,
        elapsed_s: 12,
        alive: false,
        records: [
          { iteration: 1, relative_residual: 0.6 },
          { iteration: 20, relative_residual: 0.05 },
        ],
      },
      {
        run_id: 'run-2-gn',
        status: 'running',
        algorithm_id: 'bent_ray_gn',
        variant: 'eikonal_gn',
        phase: 'numerical_solver',
        phase_label: '反演计算',
        current_iteration: 6,
        max_iterations: 20,
        elapsed_s: 9,
        alive: true,
        records: [
          { iteration: 1, relative_residual: 0.55 },
          { iteration: 6, relative_residual: 0.11 },
        ],
      },
      {
        run_id: 'run-3-born',
        status: 'queued',
        algorithm_id: 'born',
        variant: 'wkb_fixed',
        phase: 'queued',
        phase_label: '排队等待',
        reason_code: 'queued',
        alive: false,
        records: [],
      },
    ],
  };

  const { container } = render(
    React.createElement(NumericalProgress, {
      data,
      library: 'usct',
      paused: false,
      flowTerminal: false,
    }),
  );

  // Queue renders all 3 algorithms (replacing dropdown Select).
  const queue = screen.getByRole('group', { name: '算法运行队列' });
  const buttons = within(queue).getAllByRole('button');
  assert.equal(buttons.length, 3);

  // Defaults to the currently running algorithm (Eikonal-GN, 6/20 步).
  assert.equal(buttons[1].getAttribute('aria-pressed'), 'true');
  assert.equal(buttons[1].getAttribute('aria-current'), 'true');
  assert.match(buttons[0].textContent, /CGLS/);
  assert.match(buttons[0].textContent, /已完成/);
  assert.match(buttons[0].textContent, /12s/);
  assert.match(buttons[1].textContent, /Eikonal-GN/);
  assert.match(buttons[1].textContent, /6\/20 步/);
  assert.match(buttons[1].textContent, /9s/);
  assert.match(buttons[2].textContent, /Born/);
  assert.match(buttons[2].textContent, /排队中/);

  const section = container.querySelector('.numerical-progress');
  assert.equal(section.getAttribute('data-run-id'), 'run-2-gn');
  assert.ok(screen.getByText('迭代 6'));

  // Click completed CGLS row -> switches curve to run-1-cgls (iteration 20).
  fireEvent.click(buttons[0]);
  assert.equal(buttons[0].getAttribute('aria-pressed'), 'true');
  assert.equal(buttons[1].getAttribute('aria-pressed'), 'false');
  assert.equal(section.getAttribute('data-run-id'), 'run-1-cgls');
  assert.ok(screen.getByText('迭代 20'));

  // Click queued Born row -> shows honest Chinese queued notice with zero fake curve or progressbar.
  fireEvent.click(buttons[2]);
  assert.equal(buttons[2].getAttribute('aria-pressed'), 'true');
  assert.equal(section.getAttribute('data-run-id'), 'run-3-born');
  assert.ok(screen.getByText(/排队等待中，前序算法完成后将自动启动/));
  assert.equal(container.querySelector('svg.numerical-chart'), null);
  assert.equal(screen.queryByRole('progressbar'), null);
});

test('3) Closed-form (FBP), external kernel (FWI + stage_note), and legacy English backend strings render 4 sub-phases, honest Chinese copy, zero English leaks, and zero fake percentage progress', () => {
  // 3a: Closed-form FBP running
  const fbpData = {
    workflow_id: 'flow-ct-fbp',
    runs: [
      {
        run_id: 'run-fbp-1',
        status: 'running',
        algorithm_id: 'fbp',
        variant: 'parallel_2d',
        supported: false,
        availability: 'unavailable',
        phase: 'numerical_solver',
        phase_label: '反演计算',
        phase_index: 2,
        phase_total: 4,
        is_closed_form: true,
        elapsed_s: 3,
        alive: true,
        reason_code: 'closed_form',
        records: [],
      },
    ],
  };

  const { container: fbpContainer, unmount: unmountFbp } = render(
    React.createElement(NumericalProgress, {
      data: fbpData,
      library: 'ct',
      paused: false,
      flowTerminal: false,
    }),
  );

  // 4-step sub-phase bar rendered with step 1 complete, step 2 current.
  const subphaseList = within(fbpContainer).getByRole('list', {
    name: '反演执行子阶段',
  });
  const substeps = within(subphaseList).getAllByRole('listitem');
  assert.equal(substeps.length, 4);
  assert.ok(substeps[0].className.includes('is-complete'));
  assert.ok(substeps[1].className.includes('is-current'));
  assert.equal(substeps[1].getAttribute('aria-current'), 'step');
  assert.ok(within(subphaseList).getByText('准备输入'));
  assert.ok(within(subphaseList).getByText('反演计算'));
  assert.ok(within(subphaseList).getByText('独立评价'));
  assert.ok(within(subphaseList).getByText('诊断出图'));

  // Heartbeat bar present, ZERO fake progressbar or percentage!
  assert.ok(fbpContainer.querySelector('.numerical-heartbeat-bar'));
  assert.equal(screen.queryByRole('progressbar'), null);
  assert.equal(fbpContainer.textContent.includes('%'), false);
  assert.ok(
    screen.getByText(
      '单步解析重建方法，无多步迭代曲线；完成后自动输出图像与指标。',
    ),
  );
  assert.ok(screen.getByText('3s'));
  unmountFbp();

  // 3b: External kernel FWI running with stage_note
  const fwiData = {
    workflow_id: 'flow-usct-fwi',
    runs: [
      {
        run_id: 'run-fwi-1',
        status: 'running',
        algorithm_id: 'fwi_wust',
        variant: 'wust',
        supported: false,
        availability: 'waiting',
        phase: 'numerical_solver',
        phase_label: '反演计算',
        phase_index: 2,
        phase_total: 4,
        is_closed_form: false,
        elapsed_s: 27,
        alive: true,
        reason_code: 'external_kernel_running',
        stage_note: '3 个频段 · 150–250 kHz',
        records: [],
      },
    ],
  };

  const { container: fwiContainer, unmount: unmountFwi } = render(
    React.createElement(NumericalProgress, {
      data: fwiData,
      library: 'usct',
      paused: false,
      flowTerminal: false,
    }),
  );

  assert.ok(
    screen.getByText(
      '求解器内核计算中（暂不发布逐帧迭代），进程运行正常，完成后自动汇总轨迹与结果。',
    ),
  );
  assert.ok(screen.getByText('3 个频段 · 150–250 kHz'));
  assert.equal(screen.queryByRole('progressbar'), null);
  assert.equal(fwiContainer.textContent.includes('%'), false);
  unmountFwi();

  // 3c: Legacy un-upgraded remote backend returning raw English reasons -> zero English leaks!
  const legacyCases = [
    'No live numerical trace has been published by this backend.',
    'This backend does not publish live numerical iterates; stage progress and final results remain available.',
    'Waiting for the first complete numerical iterate.',
    'No complete numerical iterate was recorded.',
    'Numerical trace could not be read: PermissionError',
  ];

  for (const englishReason of legacyCases) {
    const legacyData = {
      workflow_id: 'flow-legacy',
      runs: [
        {
          run_id: 'run-legacy-1',
          status: 'running',
          algorithm_id: 'straight_sart',
          supported: false,
          availability: 'waiting',
          records: [],
          reason: englishReason,
        },
      ],
    };
    const { container: legacyContainer, unmount } = render(
      React.createElement(NumericalProgress, {
        data: legacyData,
        library: 'usct',
        paused: false,
        flowTerminal: false,
      }),
    );
    assert.equal(
      legacyContainer.textContent.includes('No live numerical'),
      false,
    );
    assert.equal(
      legacyContainer.textContent.includes('does not publish'),
      false,
    );
    assert.equal(
      legacyContainer.textContent.includes('Waiting for the first'),
      false,
    );
    assert.equal(
      legacyContainer.textContent.includes('No complete numerical'),
      false,
    );
    assert.equal(
      legacyContainer.textContent.includes('could not be read'),
      false,
    );
    assert.equal(screen.queryByRole('progressbar'), null);
    assert.ok(legacyContainer.querySelector('.numerical-honest-note'));
    assert.match(
      legacyContainer.querySelector('.numerical-honest-note').textContent,
      /[\u4e00-\u9fff]/,
    );
    unmount();
  }
});

test('4) RunCard paused scheduling state clearly distinguishes scheduling pause from in-flight solver steps and elapsed time', () => {
  const pausedFlow = {
    id: 'flow-paused-1',
    draft_id: 'draft-1',
    draft_revision: 1,
    status: 'running',
    paused: true,
    plan: {
      library_id: 'usct',
      metric: 'image.rmse',
    },
    nodes: {
      data: { state: 'succeeded' },
      acquisition: { state: 'succeeded' },
      observation: { state: 'succeeded' },
      validate: { state: 'succeeded' },
      reconstruct: { state: 'running' },
      evaluate: { state: 'pending' },
      report: { state: 'pending' },
    },
  };

  const controller = makeController({
    numerics: {
      'flow-paused-1': {
        runs: [
          {
            run_id: 'run-paused-cgls',
            status: 'running',
            algorithm_id: 'straight_cgls',
            variant: 'cgls',
            phase: 'numerical_solver',
            phase_label: '反演计算',
            current_iteration: 12,
            max_iterations: 20,
            elapsed_s: 14,
            alive: true,
            records: [
              { iteration: 1, relative_residual: 0.7 },
              { iteration: 12, relative_residual: 0.08 },
            ],
          },
        ],
      },
    },
  });

  const { container } = render(
    React.createElement(RunCard, {
      flow: pausedFlow,
      controller,
      onResult() {},
      onDraft() {},
    }),
  );

  // Header pill shows paused scheduling.
  const head = container.querySelector('.workflow-progress-head');
  assert.ok(within(head).getByText('已暂停调度'));

  // NumericalProgress renders clear paused distinction banner with exact step & elapsed time.
  const pausedBanner = container.querySelector('.numerical-paused-banner');
  assert.ok(pausedBanner);
  assert.equal(
    pausedBanner.textContent,
    '调度已暂停（不会派发后续任务）；当前在途计算已跑至第 12/20 步（耗时 14s）',
  );
  // Progress fill adopts paused styling.
  assert.ok(container.querySelector('.numerical-progress-fill.is-paused'));
});

test('5) WorkflowPanel main conversation anchor card syncs 1-line live step/elapsed progress across iterative, multi-method, closed-form, and no-iteration runs', () => {
  const baseDraft = {
    id: 'draft-live-sync',
    revision: 1,
    project_id: 'p1',
    library_id: 'usct',
    dataset: { kind: 'synthetic', shape: [32, 32], transducers: 16 },
    observation: { strategy: 'surrogate_tof', domain: 'features' },
    methods: [
      {
        algorithm_id: 'straight_cgls',
        variant: 'cgls',
        parameters: {},
        run_controls: { max_iterations: 20 },
      },
    ],
    seeds: [0],
    metric: 'image.rmse',
    data_range: 100,
    per_run_seconds: 60,
    preparation_seconds: 30,
    total_seconds: 120,
  };

  const activeFlow = {
    id: 'flow-sync-1',
    draft_id: 'draft-live-sync',
    draft_revision: 1,
    status: 'running',
    paused: false,
    plan: { library_id: 'usct', metric: 'image.rmse' },
    nodes: {
      data: { state: 'succeeded' },
      acquisition: { state: 'succeeded' },
      observation: { state: 'succeeded' },
      validate: { state: 'succeeded' },
      reconstruct: { state: 'running' },
      evaluate: { state: 'pending' },
      report: { state: 'pending' },
    },
  };

  // 5a: Single iterative method (CGLS 12/20 · 14s)
  const { unmount: unmountSingle } = render(
    React.createElement(WorkflowPanel, {
      draft: baseDraft,
      flows: [activeFlow],
      controller: makeController({
        numerics: {
          'flow-sync-1': {
            runs: [
              {
                run_id: 'run-1',
                status: 'running',
                algorithm_id: 'straight_cgls',
                variant: 'cgls',
                current_iteration: 12,
                max_iterations: 20,
                elapsed_s: 14,
                alive: true,
                records: [],
              },
            ],
          },
        },
      }),
      persona: 'researcher',
      onSetup() {},
      onResult() {},
      onDraft() {},
      onOpenRail() {},
    }),
  );
  assert.ok(
    screen.getByText('第 5 / 7 阶段 · 反演计算 · CGLS 第 12/20 步 · 14s'),
  );
  unmountSingle();

  // 5b: Multi-method (1/2 完成 · Eikonal-GN 第 6/20 步)
  const { unmount: unmountMulti } = render(
    React.createElement(WorkflowPanel, {
      draft: baseDraft,
      flows: [activeFlow],
      controller: makeController({
        numerics: {
          'flow-sync-1': {
            runs: [
              {
                run_id: 'run-1',
                status: 'completed',
                algorithm_id: 'straight_cgls',
                variant: 'cgls',
                elapsed_s: 10,
                alive: false,
                records: [],
              },
              {
                run_id: 'run-2',
                status: 'running',
                algorithm_id: 'bent_ray_gn',
                variant: 'eikonal_gn',
                current_iteration: 6,
                max_iterations: 20,
                alive: true,
                records: [],
              },
            ],
          },
        },
      }),
      persona: 'researcher',
      onSetup() {},
      onResult() {},
      onDraft() {},
      onOpenRail() {},
    }),
  );
  assert.ok(
    screen.getByText(
      '第 5 / 7 阶段 · 反演计算 · 1/2 完成 · Eikonal-GN 第 6/20 步',
    ),
  );
  unmountMulti();

  // 5c: Closed-form CT FBP (FBP 解析重建中 · 3s)
  const ctDraft = {
    ...baseDraft,
    id: 'draft-ct-fbp',
    library_id: 'ct',
    dataset: { kind: 'ct_case' },
    observation: { strategy: 'existing', domain: 'line_integral' },
    methods: [{ algorithm_id: 'fbp', variant: 'parallel_2d', parameters: {} }],
  };
  const ctFlow = {
    ...activeFlow,
    id: 'flow-ct-fbp',
    draft_id: 'draft-ct-fbp',
    plan: { library_id: 'ct', metric: 'image.rmse' },
  };
  const { unmount: unmountFbp } = render(
    React.createElement(WorkflowPanel, {
      draft: ctDraft,
      flows: [ctFlow],
      controller: makeController({
        numerics: {
          'flow-ct-fbp': {
            runs: [
              {
                run_id: 'run-fbp',
                status: 'running',
                algorithm_id: 'fbp',
                variant: 'parallel_2d',
                is_closed_form: true,
                elapsed_s: 3,
                alive: true,
                records: [],
              },
            ],
          },
        },
      }),
      persona: 'researcher',
      onSetup() {},
      onResult() {},
      onDraft() {},
      onOpenRail() {},
    }),
  );
  assert.ok(
    screen.getByText('第 5 / 7 阶段 · 反演计算 · FBP 解析重建中 · 3s'),
  );
  unmountFbp();

  // 5d: No-iteration active method (Born 计算中 · 9s)
  const { unmount: unmountBorn } = render(
    React.createElement(WorkflowPanel, {
      draft: baseDraft,
      flows: [activeFlow],
      controller: makeController({
        numerics: {
          'flow-sync-1': {
            runs: [
              {
                run_id: 'run-born',
                status: 'running',
                algorithm_id: 'born',
                variant: 'wkb_fixed',
                is_closed_form: false,
                elapsed_s: 9,
                alive: true,
                records: [],
              },
            ],
          },
        },
      }),
      persona: 'researcher',
      onSetup() {},
      onResult() {},
      onDraft() {},
      onOpenRail() {},
    }),
  );
  assert.ok(screen.getByText('第 5 / 7 阶段 · 反演计算 · Born 计算中 · 9s'));
  unmountBorn();
});

test('6) Live elapsed timer ticks per second when running, freezes when paused/terminal, cleans up on unmount, and embedded mode omits redundant headers', (t) => {
  // 6a: Active run with no max_iterations renders "已迭代 N 步" (no fake progressbar) and ticks every 1s.
  t.mock.timers.enable({ apis: ['setInterval', 'Date'], now: 1_700_000_000_000 });
  try {
    const baseData = {
      workflow_id: 'flow-timer-1',
      runs: [
        {
          run_id: 'run-open-ended',
          status: 'running',
          algorithm_id: 'straight_sirt',
          variant: 'sirt',
          phase: 'numerical_solver',
          phase_label: '反演计算',
          current_iteration: 7,
          max_iterations: null,
          elapsed_s: 14,
          alive: true,
          records: [
            { iteration: 1, residual_norm: 12.5 },
            { iteration: 7, residual_norm: 3.2 },
          ],
        },
      ],
    };

    const { rerender, unmount } = render(
      React.createElement(NumericalProgress, {
        data: baseData,
        library: 'usct',
        paused: false,
        flowTerminal: false,
      }),
    );

    assert.ok(screen.getByText('已迭代 7 步'));
    assert.equal(screen.queryByRole('progressbar'), null);
    assert.ok(screen.getByText('14s'));

    // Advance 2 seconds -> live timer ticks smoothly to 16s.
    act(() => {
      t.mock.timers.tick(2000);
    });
    assert.ok(screen.getByText('16s'));

    // Switching to paused freezes the elapsed time and stops ticking.
    rerender(
      React.createElement(NumericalProgress, {
        data: baseData,
        library: 'usct',
        paused: true,
        flowTerminal: false,
      }),
    );
    assert.ok(screen.getByText('14s'));
    act(() => {
      t.mock.timers.tick(3000);
    });
    assert.ok(screen.getByText('14s'));
    unmount();
  } finally {
    t.mock.timers.reset();
  }

  // 6b: Embedded terminal mode omits redundant heading/live-header and localizes closed-form / English fallbacks.
  const embeddedClosed = {
    workflow_id: 'flow-done-fbp',
    runs: [
      {
        run_id: 'run-done-fbp',
        status: 'completed',
        algorithm_id: 'fbp',
        variant: 'parallel_2d',
        supported: false,
        availability: 'unavailable',
        reason: 'No live numerical trace has been published by this backend.',
        records: [],
      },
    ],
  };

  const { container } = render(
    React.createElement(NumericalProgress, {
      data: embeddedClosed,
      library: 'ct',
      embedded: true,
      hideRunPicker: true,
      flowTerminal: true,
    }),
  );

  assert.equal(container.querySelector('.numerical-progress-heading'), null);
  assert.equal(container.querySelector('.numerical-live-header'), null);
  assert.equal(container.querySelector('.numerical-heartbeat-bar'), null);
  assert.equal(container.textContent.includes('No live numerical'), false);
  assert.ok(
    screen.getByText('单步解析重建方法，无多步迭代曲线；结果与指标已生成。'),
  );
});
